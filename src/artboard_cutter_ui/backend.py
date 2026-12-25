"""Print preview and proof helpers shared by the desktop and packaged checks."""
from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf as fitz
from PIL import Image

from src.artboard_cutter_core.artwork_colors import ArtworkColors, read_colors
from src.artboard_cutter_core.batch import export_options, freeze_job
from src.artboard_cutter_core.concurrency import PDF_OPERATION_LOCK
from src.artboard_cutter_core.crop import crop_pdf_page, crop_rect, span
from src.artboard_cutter_core.errors import ExportCancelled
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.lossless_png import inspect_lossless_png
from src.artboard_cutter_core.lossless_tiff_pdf import inspect_lossless_tiff
from src.artboard_cutter_core.output_io import OutputPlan, build_output_paths
from src.artboard_cutter_core.pdf_io import checked_png_page, open_pdf_robust
from src.artboard_cutter_core.picture_quality import Picture
from src.artboard_cutter_core.plain_tiles import join_plain_tiles
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.profiles import (
    ArtworkProfile,
    sanitize_output_name,
)
from src.artboard_cutter_core.raster_images import pixmap_to_pil
from src.artboard_cutter_core.settings import default_app_data_dir
from src.artboard_cutter_core.source_state import (
    SourcePage,
    check_source,
    source_revision,
    source_stamp,
)
from src.artboard_cutter_core.units import preview_render_scale
from src.artboard_cutter_core.vector_export import print_pixmap, printable_page

SAMPLE_PATH = Path(__file__).resolve().parents[2] / "docs" / "examples" / "Harbor.pdf"


def sample_source() -> Path:
    """Jobs must not refer to a one-file bundle's short-lived extraction folder."""
    if not getattr(sys, "frozen", False):
        return SAMPLE_PATH
    data = SAMPLE_PATH.read_bytes()
    edition = hashlib.sha256(data).hexdigest()[:16]
    path = default_app_data_dir() / "Examples" / edition / SAMPLE_PATH.name
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(data)
    except FileExistsError:
        if path.stat().st_size != len(data) or path.read_bytes() != data:
            raise ValueError(f"Move the modified copy of the sample before opening it again.\n{path}") from None
    return path


@dataclass(frozen=True)
class Document:
    profile: ArtworkProfile
    image: Image.Image
    lossless_error: str = ""
    colors: ArtworkColors | None = None
    pictures: tuple[Picture, ...] = ()


def _native_image(path: Path, page: int):
    """Do not offer a generic TIFF conversion as sample-preserving output."""
    if path.suffix.lower() in {".tif", ".tiff"}:
        _, spec = inspect_lossless_tiff(path, page)
        if spec is None:
            raise ValueError("This TIFF layout requires Raster mode for the native proof.")
        return spec
    if path.suffix.lower() == ".png":
        return inspect_lossless_png(path, page)
    return None


def load_document(path: Path, page: int = 0, *, preview_only=False, cancelled=None,
                  sample_layout=False, max_pixels=1600, crop=None, with_colors=False) -> Document:
    """Load only the requested zero-based page, using the production print appearance.

    A crop limits the image. The profile always describes the whole page.
    """
    path = path.expanduser().resolve(strict=True)
    if path.suffix.lower() not in {".pdf", ".ai", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
        raise ValueError("Choose PDF, PDF-compatible AI, JPEG, PNG or TIFF artwork.")
    revision = source_stamp(path) if preview_only else source_revision(path)
    with PDF_OPERATION_LOCK, open_pdf_robust(path) as doc:
        if cancelled and cancelled():
            raise ExportCancelled("Preview superseded.")
        if not 0 <= page < doc.page_count:
            raise ValueError(f"Choose a page between 1 and {doc.page_count}.")
        info = SourcePage.from_page(revision, doc.load_page(page), doc.page_count)
        if doc.is_pdf:
            join_plain_tiles(doc)
            crop_pdf_page(doc, page, crop)
        with (
            printable_page(doc, page) as (prepared, index),
            checked_png_page(prepared.load_page(index), path, cancelled) as (source, _),
        ):
            area = source.rect if doc.is_pdf else crop_rect(source.rect, crop)
            # A small part needs more detail than the whole page.
            scale = preview_render_scale(max(area.width, area.height), max_pixels=max_pixels,
                                         max_scale=2.0 / max(span(crop)))
            clip = {"clip": area} if crop and not doc.is_pdf else {}
            pixmap = print_pixmap(source, matrix=fitz.Matrix(scale, scale), alpha=False, **clip)
            image = pixmap_to_pil(pixmap)
            colors = read_colors(path, source, page, cancelled) if with_colors else None
    lossless_error = ""
    try:
        if not preview_only:
            _native_image(path, page)
    except ValueError as exc:
        lossless_error = str(exc)
    check_source(path, revision, check_content=False)
    name = path.stem if info.page_count == 1 else f"{path.stem}{page + 1}"
    profile = ArtworkProfile(
        file_path=str(path), output_name=sanitize_output_name(name, "Artwork"),
        source_page_index=page, source_page_count=info.page_count, selected=True,
        export_mode="Raster" if lossless_error else "PDF Preserve",
    )
    profile.refresh_source(info)
    profile.reset_size_to_original()
    if sample_layout or path == SAMPLE_PATH:
        profile.panel_widths = "1000 1000 1000"
        profile.height_mm = "1500"
        profile.bleed_mm = "10"
        profile.overlap_mm = "40"
        profile.overlap_marks = True
    profile.apply_export_mode_rules()
    return Document(profile, image, lossless_error, colors, info.pictures)


def validate(profile: ArtworkProfile) -> ExportOptions:
    """Use the same interpretation of the profile as the batch worker."""
    return export_options(freeze_job("proof", profile), Path("."))


def export_document(profile: ArtworkProfile, directory: Path, cancelled: Callable[[], bool]) -> tuple[Path, ...]:
    """Make a single, non-interactive proof in a fresh directory for diagnostics."""
    def check_cancelled():
        if cancelled():
            raise ExportCancelled("Export cancelled.")

    check_cancelled()
    options = validate(profile)
    path = Path(profile.file_path)
    if profile.source_changed or not profile.source_revision:
        raise ValueError("Reopen the artwork before exporting.")
    check_source(path, profile.source_revision, check_cancelled=check_cancelled)
    native = _native_image(path, options.page_index) if options.preserve_vectors else None
    directory = directory.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    paths = build_output_paths(directory, options.output_name, options.cuts.count if options.cuts else len(options.widths_mm), options.export_fmt)
    plan = OutputPlan.capture(paths, cleanup_stale=False, check_cancelled=check_cancelled)
    if plan.existing:
        raise FileExistsError(f"{plan.existing[0].path.name} already exists. Choose another folder or output name.")
    plan = replace(plan, source=(path, profile.source_revision))
    estimate = estimate_export_job(
        cuts=options.cuts,
        widths_mm=options.widths_mm, height_mm=options.height_mm, bleed_mm=options.bleed_mm,
        overlap_mm=options.overlap_mm, overlap_mode=options.overlap_mode, dpi=options.dpi,
        color_mode=options.color_mode, export_format=options.export_fmt, preserve_vectors=options.preserve_vectors,
        output_root=directory, source_size_bytes=path.stat().st_size, tiff_image=native,
        overlap_marks=options.overlap_marks and options.overlap_mark_opacity > 0,
    )
    if estimate.free_disk_bytes is not None and estimate.estimated_disk_bytes > estimate.free_disk_bytes:
        raise ValueError("Estimated output exceeds available disk space. Choose another drive.")
    if estimate.effective_dpi is not None and estimate.effective_dpi != options.dpi:
        raise ValueError(f"Choose {estimate.effective_dpi} DPI or less, or export a streamed TIFF.")
    check_cancelled()
    options = replace(options, output_root=directory, output_plan=plan, cancel_check=cancelled)
    return process_file(path, options).output_paths
