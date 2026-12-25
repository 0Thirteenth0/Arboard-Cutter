from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .concurrency import PDF_OPERATION_LOCK
from .crop import Crop, check_crop, crop_rect
from .cuts import Cuts, build_layout, panel_labels
from .errors import ExportCancelled, ExportError, error_message
from .layout import format_panel_label
from .logging_config import get_logger, log_event
from .lossless_tiff_pdf import export_lossless_image_pdf, inspect_lossless_tiff
from .output_io import OutputPlan, build_output_paths, protect_sources
from .overlap_marks import (
    DEFAULT_MARK_OPACITY,
    cut_ticks,
    mark_length_mm,
    parse_mark_opacity,
)
from .pdf_io import open_pdf_robust
from .plain_tiles import join_plain_tiles
from .profiles import validate_output_name
from .raster_export import export_artboards_streaming_from_src
from .source_state import check_source, source_revision
from .units import mm_to_pt, pt_to_mm
from .validation import validate_export_values
from .vector_export import export_artboards_vector_uniform


@dataclass(frozen=True)
class ExportOptions:
    bleed_mm: float
    widths_mm: list[float]
    height_mm: float
    overlap_mm: float
    dpi: int
    output_root: Path
    overlap_mode: str = "shared"
    export_fmt: str = "pdf"
    preserve_vectors: bool = False
    vector_fit_mode: str = "stretch"
    page_index: int = 0
    output_name: str | None = None
    overwrite: bool = False
    cleanup_stale: bool = False
    cancel_check: Callable[[], bool] | None = None
    color_mode: str = "RGB"
    icc_mode: str = "Off"
    icc_profile_path: str = ""
    rendering_intent: str = "Perceptual"
    verify_outputs: bool = True
    output_plan: OutputPlan | None = None
    overlap_marks: bool = False
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY
    cuts: Cuts | None = None
    crop: Crop | None = None


@dataclass(frozen=True)
class ExportResult:
    file_path: Path
    output_paths: tuple[Path, ...]
    panel_count: int


def process_file(file_path: Path, options: ExportOptions, log_cb=None) -> ExportResult:
    with PDF_OPERATION_LOCK:
        return _process_file_locked(file_path, options, log_cb=log_cb)


def _approved_source(path: Path, options: ExportOptions) -> tuple[Path, str]:
    """Bind direct calls and preflighted jobs to the file the writer opens."""
    if options.output_plan and options.output_plan.source:
        approved, revision = options.output_plan.source
        if approved.resolve() != path.resolve():
            raise ValueError("The source file differs from the approved output plan.")
        check_source(path, revision, check_content=False)
        if "|" in revision:
            return path, revision

    def check_cancelled():
        if options.cancel_check and options.cancel_check():
            raise ExportCancelled("Export cancelled.")

    return path, source_revision(path, check_cancelled=check_cancelled if options.cancel_check else None)


def _process_file_locked(file_path: Path, options: ExportOptions, log_cb=None) -> ExportResult:
    app_logger = get_logger("export", filename="export.log")
    vector_logger = get_logger("vector_export", filename="vector_mode.log")

    try:
        approved_source = _approved_source(file_path, options)
        # A display pixmap loses high-depth and transparent sample values.
        suffix = file_path.suffix.lower()
        native_image = options.preserve_vectors and (
            suffix == ".png" or (
                suffix in {".tif", ".tiff"} and inspect_lossless_tiff(file_path, options.page_index)[1] is not None
            )
        )
        src = None if native_image else open_pdf_robust(file_path)
    except ExportCancelled:
        raise
    except Exception as e:
        reason = error_message(e)
        log_event(app_logger, 40, "source_open_failed", file=str(file_path), error=reason)
        if log_cb:
            log_cb(f"[ERROR] {file_path}: {reason}")
            if isinstance(e, OSError):
                log_cb("Tip: If this is a OneDrive file, right-click -> 'Always keep on this device'.")
        if isinstance(e, ValueError):
            raise ExportError(f"Export failed for {file_path.name}: {reason}") from e
        raise ExportError(f"Could not open source file: {file_path}. {reason}") from e

    try:
        base_name = validate_output_name(options.output_name or file_path.stem)
        values = validate_export_values(
            output_name=base_name,
            bleed_mm=options.bleed_mm,
            widths_mm=options.widths_mm,
            height_mm=options.height_mm,
            overlap_mm=options.overlap_mm,
            overlap_mode=options.overlap_mode,
            dpi=options.dpi,
            export_format=options.export_fmt,
            preserve_vectors=options.preserve_vectors,
            color_mode=options.color_mode,
            vertical=options.cuts is None,
        )
        if src is not None and (options.page_index < 0 or options.page_index >= src.page_count):
            raise ValueError(
                f"Source page index {options.page_index} is outside the document's {src.page_count} page(s)."
            )
        if options.cancel_check and options.cancel_check():
            raise ExportCancelled("Export cancelled.")
        if src is not None and not values.preserve_vectors:
            join_plain_tiles(src)
        native_image = native_image or (
            values.preserve_vectors and getattr(src, "supports_lossless_raster_pdf", False)
        )

        crop = check_crop(options.crop)
        bleed_eff = values.bleed_mm
        opacity = parse_mark_opacity(options.overlap_mark_opacity) if options.overlap_marks else 0
        if options.cuts and options.vector_fit_mode != "stretch":
            raise ValueError("Use the full artwork dimensions with two-dimensional layouts.")
        panel_layout, target_w_mm, overlap_mm = build_layout(
            values.widths_mm, values.height_mm,
            bleed_eff,
            values.overlap_mm,
            values.overlap_mode, options.cuts,
        )
        target_h_mm = values.height_mm + 2 * bleed_eff
        target_w_pt = mm_to_pt(target_w_mm)
        target_h_pt = mm_to_pt(target_h_mm)

        export_fmt = values.export_format
        preserve_vectors = native_image or (values.preserve_vectors and getattr(src, "supports_pdf_preserve", True))

        if values.preserve_vectors and not preserve_vectors and log_cb:
            log_cb(
                "[FALLBACK] This source cannot use Lossless PDF; "
                "exporting it as a raster PDF at the safest available DPI."
            )

        if log_cb:
            log_cb("")
            log_cb("=" * 60)
            log_cb(f"Input: {file_path}")
            log_cb(
                f"Bleed: {values.bleed_mm:.1f} mm   Overlap: {overlap_mm:.1f} mm   "
                f"Mode: {values.overlap_mode}   Height: {values.height_mm:.1f} mm   Artboards: {len(panel_layout)}"
            )
            if options.cuts:
                labels = panel_labels(options.cuts.leaves(sum(values.widths_mm), values.height_mm))
                for sheet, label in zip(panel_layout, labels, strict=True):
                    log_cb(f"Output {sheet.index} · Panel {label}: "
                           f"{sheet.width:g} × {sheet.content_bottom-sheet.content_top:g} mm"
                           f" at ({sheet.content_left-bleed_eff:g}, {sheet.content_top-bleed_eff:g})")
            else:
                log_cb(f"Widths: {', '.join(map(format_panel_label, values.widths_mm))} mm")
            if crop:
                left, top, right, bottom = crop
                log_cb(f"Cropped: {left:.2%} to {right:.2%} of the width, {top:.2%} to {bottom:.2%} of the height")
            if options.overlap_marks:
                if not opacity:
                    log_cb("Overlap marks off at 0% opacity.")
                elif bleed_eff > 0 and overlap_mm > 0 and len(panel_layout) > 1:
                    if options.cuts and not any(next(cut_ticks(p, bleed_eff), None) for p in panel_layout):
                        log_cb("Overlap marks skipped. No joins reach the outside bleed.")
                    else:
                        log_cb(f"Overlap marks: {mark_length_mm(bleed_eff):g} mm in outside bleed at {opacity}% opacity.")
                else:
                    log_cb("Overlap marks skipped. They require bleed, overlap and at least two panels.")
            if preserve_vectors and not native_image and options.vector_fit_mode == "width":
                page = src.load_page(options.page_index)
                shown = crop_rect(page.rect, crop)
                scale = (target_w_pt / float(shown.width)) if shown.width else 1.0
                calc_h_mm = pt_to_mm(scale * float(shown.height))
                log_cb(f"Target full size (vector/fit WIDTH): {pt_to_mm(target_w_pt):.1f} x {calc_h_mm:.1f} mm")
            elif not native_image:
                log_cb(f"Target full size: {pt_to_mm(target_w_pt):.1f} x {pt_to_mm(target_h_pt):.1f} mm")
            preserve_mode = "LOSSLESS RASTER PDF" if native_image else (
                "PDF PRESERVE (stretch)" if options.vector_fit_mode == "stretch" else f"PDF PRESERVE (fit {options.vector_fit_mode})"
            )
            mode = preserve_mode if preserve_vectors else "RASTER (non-uniform)"
            color_note = "" if preserve_vectors else f"  Color: {values.color_mode}"
            log_cb(f"Mode: {mode}  Export as: {export_fmt.upper()}{color_note}  Output dir: {options.output_root}")

        log_event(
            app_logger,
            20,
            "export_file_start",
            file=str(file_path),
            page_index=options.page_index,
            panels=len(panel_layout),
            target_size_mm=[target_w_mm, target_h_mm],
            preserve_vectors=preserve_vectors,
            preserve_vectors_requested=values.preserve_vectors,
        )

        outdir = options.output_root
        outdir.mkdir(parents=True, exist_ok=True)
        plan = options.output_plan or OutputPlan.capture(
            build_output_paths(outdir, base_name, len(panel_layout), export_fmt, preserve_vectors=preserve_vectors),
            cleanup_stale=options.cleanup_stale,
        )
        plan = replace(plan, source=approved_source)
        protect_sources([plan], [file_path])

        if native_image:
            output_paths = export_lossless_image_pdf(
                file_path, cuts=options.cuts, crop=crop,
                page_index=options.page_index,
                widths_mm=values.widths_mm,
                height_mm=values.height_mm,
                bleed_mm=values.bleed_mm,
                overlap_mm=values.overlap_mm,
                overlap_mode=values.overlap_mode,
                overlap_marks=options.overlap_marks,
                overlap_mark_opacity=opacity,
                base_name=base_name,
                outdir=outdir,
                fit_mode=options.vector_fit_mode,
                output_plan=plan,
                overwrite=options.overwrite,
                cleanup_stale=options.cleanup_stale,
                cancel_check=options.cancel_check,
                verify_outputs=options.verify_outputs,
                log_cb=log_cb,
            )
        elif preserve_vectors:
            output_paths = export_artboards_vector_uniform(
                src,
                values.widths_mm,
                values.height_mm,
                values.bleed_mm,
                values.overlap_mm,
                values.overlap_mode,
                base_name,
                outdir,
                fit_mode=options.vector_fit_mode, cuts=options.cuts, crop=crop,
                page_index=options.page_index,
                overlap_marks=options.overlap_marks,
                overlap_mark_opacity=opacity,
                log_cb=log_cb,
                structured_logger=vector_logger,
                output_plan=plan,
                overwrite=options.overwrite,
                cleanup_stale=options.cleanup_stale,
                cancel_check=options.cancel_check,
                verify_outputs=options.verify_outputs,
            )
        else:
            output_paths = export_artboards_streaming_from_src(
                src,
                values.widths_mm,
                values.height_mm,
                values.bleed_mm,
                values.overlap_mm,
                values.overlap_mode,
                base_name,
                outdir,
                values.dpi,
                export_fmt,
                log_cb,
                page_index=options.page_index,
                structured_logger=app_logger,
                output_plan=plan,
                overwrite=options.overwrite,
                cleanup_stale=options.cleanup_stale,
                cancel_check=options.cancel_check,
                color_mode=values.color_mode,
                source_path=file_path, cuts=options.cuts, crop=crop,
                overlap_marks=options.overlap_marks,
                overlap_mark_opacity=opacity,
                icc_mode=options.icc_mode,
                icc_profile_path=options.icc_profile_path,
                rendering_intent=options.rendering_intent,
                verify_outputs=options.verify_outputs,
            )

        log_event(app_logger, 20, "export_file_done", file=str(file_path))
        if log_cb:
            log_cb(f"Done: {file_path.name}")
        return ExportResult(Path(file_path), tuple(output_paths), len(output_paths))
    except ExportCancelled:
        log_event(app_logger, 30, "export_file_cancelled", file=str(file_path))
        raise
    except Exception as exc:
        reason = error_message(exc)
        app_logger.exception(
            "export_file_failed",
            extra={"extra_data": {"action": "export_file_failed", "file": str(file_path), "error": reason}},
        )
        raise ExportError(f"Export failed for {Path(file_path).name}: {reason}") from exc
    finally:
        if src is not None:
            try:
                src.close()
            except Exception:
                # Preserve both the original failure and any already committed result.
                app_logger.exception("Could not close source artwork %s", file_path)


def write_cropped(path: Path, page_index: int, crop: Crop, name: str, folder: Path) -> Path:
    """A one-page Lossless PDF of the kept part, as large as in the source file, for other programs."""
    with PDF_OPERATION_LOCK, open_pdf_robust(path) as doc:
        rect = crop_rect(doc.load_page(page_index).rect, crop)
    options = ExportOptions(
        bleed_mm=0, widths_mm=[pt_to_mm(rect.width)], height_mm=pt_to_mm(rect.height), overlap_mm=0, dpi=150,
        output_root=Path(folder), preserve_vectors=True, page_index=page_index, output_name=name, crop=crop,
    )
    made, = process_file(path, options).output_paths
    return made
