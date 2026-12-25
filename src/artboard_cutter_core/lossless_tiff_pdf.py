from __future__ import annotations

import math
import tempfile
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO

import numpy as np
import tifffile

from .crop import WHOLE, Crop, span
from .cuts import Cuts, build_layout
from .errors import ExportCancelled
from .lossless_png import read_lossless_png
from .output_io import OutputPlan, StagedOutputSet, build_output_paths
from .overlap_marks import (
    DEFAULT_MARK_OPACITY,
    OverlapMarks,
    check_height_fit_marks,
    panel_marks,
    pdf_mark_commands,
)
from .pdf_io import (
    finished_trim_box,
    pdf_image_matrix,
    tiff_page_dpi,
    validate_cmyk_inks,
)
from .tiff_compression import FlateStream, straight_colors
from .tiff_strips import iter_tiff_blocks
from .units import mm_to_pt, pt_to_mm
from .verification import (
    EncodedStream,
    PdfImageSpec,
    validate_source_profile,
    verify_pdf_output,
)

_FLATE_FILTER = " /Filter /FlateDecode"
_SPOOL_BUDGET = 32 * 1024 * 1024
_PARALLEL_THRESHOLD = 32 * 1024


def _check_orientation(page) -> None:
    orientation = page.tags.get("Orientation")
    if orientation is not None and int(orientation.value) != 1:
        raise ValueError("Lossless PDF requires top-left TIFF orientation. Normalize the source or use Raster.")


def _photometric_name(page) -> str:
    name = getattr(page.photometric, "name", None)
    if not name:
        raise ValueError(f"Unsupported TIFF photometric code {page.photometric}. Convert to grayscale, RGB or CMYK.")
    return name


def inspect_lossless_tiff(source_path: Path, page_index: int = 0) -> tuple[int, PdfImageSpec | None]:
    """Inspect the selected page without decoding pixels or loading its ICC profile."""
    with tifffile.TiffFile(str(source_path)) as tiff:
        if page_index < 0 or page_index >= len(tiff.pages):
            raise ValueError(f"Source page index {page_index} is outside the TIFF's {len(tiff.pages)} page(s).")
        page = tiff.pages[page_index]
        _check_orientation(page)
        bits = page.bitspersample
        if isinstance(bits, tuple):
            bits = max(bits)
        # Going through a premultiplied pixmap discards hidden straight colors
        # and can apply associated alpha twice. Keep both tags in native depth.
        # An extra channel must go through layout validation even when its
        # interpretation is unknown. Generic conversion may silently drop it.
        photometric = _photometric_name(page)
        standard_8bit = bits == 8 and photometric in {
            "RGB", "SEPARATED", "MINISBLACK", "MINISWHITE"
        }
        native = bits > 8 or standard_8bit or bool(page.extrasamples)
        return int(bits), _page_layout(page) if native else None


def validate_lossless_tiff_depth(source_path: Path, page_index: int = 0) -> int:
    """Return the selected page's depth, checking high-depth pages before export."""
    depth, _ = inspect_lossless_tiff(source_path, page_index)
    return depth


def _pixel_edge(position: float) -> float:
    # A mathematically integral seam can land just above or below a pixel
    # boundary after conversion to points. Keep genuinely fractional crops.
    nearest = round(position)
    return nearest if math.isclose(position, nearest, rel_tol=0, abs_tol=1e-8) else position


class _PdfImageWriter:
    """Stream one TIFF panel, retaining an original when the display image differs."""

    def __init__(
        self,
        file: BinaryIO,
        *,
        spool: Callable[[], BinaryIO],
        cache_bytes: int,
        image: PdfImageSpec,
        compressed_icc: bytes | None,
        pixel_x0: int,
        page_width_pt: float,
        page_height_pt: float,
        image_x_pt: float,
        image_width_pt: float,
        trim: tuple[float, float, float, float] | None,
        margin_pt: float = 0.0,
        marks: OverlapMarks | None = None,
        pixel_y0: int = 0,
        image_y_pt: float = 0,
        image_height_pt: float | None = None,
    ):
        self._file = file
        self._offsets: dict[int, int] = {}
        self.image = image
        self._compressed_icc = compressed_icc
        self.pixel_y0 = pixel_y0
        self.pixel_x0 = pixel_x0
        self.pixel_x1 = pixel_x0 + image.width

        def stream(target: BinaryIO, components: int, begin=None) -> FlateStream:
            return FlateStream(
                target, image.width, image.height, components, image.bits,
                compare=image.needs_straight_copy, cache_bytes=cache_bytes, begin=begin,
            )

        self._mask_id = 8 if image.icc_profile else 7
        self._mask = stream(spool(), 1) if image.alpha else None
        self._original_id = self._mask_id + 1
        self._original = stream(spool(), image.components) if image.needs_straight_copy else None

        # Use physical points for both boxes and placement. Readers which
        # ignore /UserUnit would otherwise shrink the entire panel. Use PDF
        # 2.0 for oversized boxes and retain 1.7 for conventional sheet sizes.
        oversized = round(max(page_width_pt, page_height_pt), 8) > 14_400
        self._file.write(b"%PDF-2.0\n" if oversized else b"%PDF-1.7\n")
        self._file.write(b"%\xe2\xe3\xcf\xd3\n")
        self._write_object(1, b"<< /Type /Catalog /Pages 2 0 R >>")
        self._write_object(2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
        # Round inward by one unit of the PDF writer's decimal precision.
        # Rounding up by even a few billionths of a point can give Poppler
        # an extra output column when the source is printed at native DPI.
        page_width_pt = max(1.0, page_width_pt - 1e-8)
        page_height_pt = max(1.0, page_height_pt - 1e-8)
        box = f"[0 0 {page_width_pt:.8f} {page_height_pt:.8f}]"
        self.trim = trim
        if trim:
            trim = (*trim[:2], min(trim[2], page_width_pt), min(trim[3], page_height_pt))
        trim_box = "[" + " ".join(f"{v:.8f}" for v in trim) + "]" if trim else box
        states, commands = pdf_mark_commands(marks, page_height_pt)
        resources = f" /ExtGState {states}" if states else ""
        self.mark_opacity = marks.opacity_percent if marks and commands else None
        self._write_object(
            3,
            (
                "<< /Type /Page /Parent 2 0 R "
                f"/MediaBox {box} /CropBox {box} /BleedBox {box} /TrimBox {trim_box} /ArtBox {box} "
                f"/Resources << /XObject << /Im0 4 0 R >>{resources} >> /Contents 5 0 R >>"
            ).encode("ascii"),
        )
        # Poppler can misread /Matte masks and apply CMYK color transforms
        # before unpremultiplying. Paint straight colors, keeping the exact
        # image in /Alternates for extraction, never selected for printing.
        entries = f" /SMask {self._mask_id} 0 R" if self._mask else ""
        if self._original:
            entries += f" /Alternates [<< /Image {self._original_id} 0 R /DefaultForPrinting false >>]"
        # Stream the display image directly into the staged PDF. If plain
        # Flate wins the comparison, restart only this unfinished object.
        self._color = stream(file, image.components, lambda params: self._begin_image(4, "6 0 R", entries + params))
        # Keep the original boundary pixel even at a fractional seam, but
        # clip its unused part so it cannot spill into a fitted white margin.
        clip = ""
        if margin_pt > 1e-8:
            clip = f"{margin_pt:.8f} 0 {page_width_pt - 2 * margin_pt:.8f} {page_height_pt:.8f} re W n\n"
        height = page_height_pt if image_height_pt is None else image_height_pt - 1e-8
        matrix = pdf_image_matrix(image_width_pt - 1e-8, height, image_x_pt, y_pt=image_y_pt)
        self._content = f"q\n{clip}{matrix}\n/Im0 Do\nQ\n".encode("ascii") + commands
        self.image = replace(image, placement=self._content)

    def _begin_image(self, number: int, length: int | str, entries: str, *, mask: bool = False) -> None:
        image = self.image
        if mask:
            color_space = "/DeviceGray"
        else:
            color_space = "[/ICCBased 7 0 R]" if image.icc_profile else image.device_space
            if image.inverted:
                entries += " /Decode [1 0]"
        self._offsets[number] = self._file.tell()
        self._file.write(
            (
                f"{number} 0 obj\n<< /Type /XObject /Subtype /Image "
                f"/Width {image.width} /Height {image.height} /ColorSpace {color_space} "
                f"/BitsPerComponent {image.bits} /Filter /FlateDecode /Length {length}"
                f"{entries} >>\nstream\n"
            ).encode("ascii")
        )

    def _write_object(self, number: int, body: bytes) -> None:
        self._offsets[number] = self._file.tell()
        self._file.write(f"{number} 0 obj\n".encode("ascii"))
        self._file.write(body)
        self._file.write(b"\nendobj\n")

    def write(self, rows: np.ndarray, pool: ThreadPoolExecutor | None, replay: bool, row0: int) -> None:
        start = max(0, self.pixel_y0 - row0)
        stop = min(len(rows), self.pixel_y0 + self.image.height - row0)
        if start >= stop:
            return
        panel = rows[start:stop, self.pixel_x0 : self.pixel_x1, :]
        if not self._mask:
            self._color.write(panel)
            return
        alpha, colors = panel[:, :, -1], panel[:, :, :-1]
        if not self._original:
            self._mask.write(alpha)
            self._color.write(colors)
            return

        # The streams have independent zlib state. Each worker owns one
        # stream for this block and joins before the next block is accepted.
        pending = []
        for stream, samples in ((self._original, colors), (self._mask, alpha)):
            if replay and not stream.needs_replay:
                continue
            if pool is None or panel.nbytes < _PARALLEL_THRESHOLD:
                stream.write(samples)
            else:
                pending.append(pool.submit(stream.write, samples))
        if not replay or self._color.needs_replay:
            self._color.write(straight_colors(colors, alpha))
        for task in pending:
            task.result()

    def finish_streams(self, replay: bool) -> bool:
        """Return whether a large plain encoding needs a second TIFF pass."""
        repeat = False
        for stream in (self._color, self._original, self._mask):
            if stream and (not replay or stream.needs_replay):
                stream.finish()
                repeat |= stream.needs_replay
        return repeat

    def _copy_stream(self, xref: int, stream: FlateStream, check_cancelled) -> None:
        self._streams.append(EncodedStream(xref, self._file.tell(), stream.length, stream.checksum))
        stream.copy_to(self._file, check_cancelled)

    def _write_transparency(self, check_cancelled) -> None:
        mask = self._mask
        if mask is None:
            return
        mask_length = mask.length
        matte = f" /Matte {self.image.matte}" if self.image.matte else ""
        self._begin_image(self._mask_id, mask_length, mask.params + ("" if self._original else matte), mask=True)
        self._copy_stream(self._mask_id, mask, check_cancelled)
        self._file.write(b"\nendstream\nendobj\n")
        if self._original:
            original_length = self._original.length
            original_mask = self._original_id + 1
            self._begin_image(self._original_id, original_length, f" /SMask {original_mask} 0 R{self._original.params}")
            self._copy_stream(self._original_id, self._original, check_cancelled)
            self._original.file.close()
            self._file.write(b"\nendstream\nendobj\n")
            # The same compressed alpha bytes serve both images. Only the
            # original mask carries /Matte, which describes premultiplication.
            self._begin_image(original_mask, mask_length, mask.params + matte, mask=True)
            self._copy_stream(original_mask, mask, check_cancelled)
            self._file.write(b"\nendstream\nendobj\n")
        mask.file.close()

    def finish(self, check_cancelled) -> None:
        # A missing DecodeParms dictionary looks exactly like a legitimate
        # plain encoding. Verify against the independent per-stream choices.
        self.image = replace(
            self.image,
            predicted=bool(self._color.params),
            mask_predicted=bool(self._mask and self._mask.params),
            original_predicted=bool(self._original and self._original.params),
        )
        length = self._color.length
        self._streams = [EncodedStream(4, self._file.tell() - length, length, self._color.checksum)]
        self._file.write(b"\nendstream\nendobj\n")
        self._write_object(5, f"<< /Length {len(self._content)} >>\nstream\n".encode("ascii") + self._content + b"endstream")
        self._write_object(6, str(length).encode("ascii"))
        if self.image.icc_profile:
            profile = self._compressed_icc or self.image.icc_profile
            icc_filter = _FLATE_FILTER if self._compressed_icc else ""
            self._offsets[7] = self._file.tell()
            self._file.write(
                f"7 0 obj\n<< /N {self.image.components} /Alternate {self.image.device_space}"
                f"{icc_filter} /Length {len(profile)} >>\nstream\n".encode("ascii")
            )
            self._file.write(profile)
            self._file.write(b"\nendstream\nendobj\n")
        self._write_transparency(check_cancelled)
        self.image = replace(self.image, streams=tuple(self._streams))

        xref = self._file.tell()
        max_object = max(self._offsets)
        self._file.write(f"xref\n0 {max_object + 1}\n".encode("ascii"))
        self._file.write(b"0000000000 65535 f \n")
        for number in range(1, max_object + 1):
            self._file.write(f"{self._offsets.get(number, 0):010d} 00000 {'n' if number in self._offsets else 'f'} \n".encode("ascii"))
        self._file.write(
            f"trailer\n<< /Size {max_object + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
        )
        self._file.close()


def _page_layout(page) -> PdfImageSpec:
    bits = page.bitspersample
    if bits not in (8, 16) or page.dtype != np.dtype(f"uint{bits}"):
        raise ValueError(
            f"Lossless PDF cannot preserve {bits}-bit TIFF samples of type {page.dtype}. "
            "Use unsigned 8-bit or 16-bit TIFF samples."
        )
    if page.imagedepth != 1 or page.tiledepth != 1 or page.planarconfig not in (1, 2):
        raise ValueError("Lossless PDF requires a two-dimensional TIFF image.")
    _check_orientation(page)

    width, height = int(page.imagewidth), int(page.imagelength)
    samples = int(page.samplesperpixel or 1)
    photometric = _photometric_name(page)
    if photometric == "SEPARATED":
        validate_cmyk_inks(page, "Lossless PDF")
    components = {"SEPARATED": 4, "RGB": 3, "MINISBLACK": 1, "MINISWHITE": 1}.get(photometric)
    extras = tuple(int(value) for value in page.extrasamples)
    if not components or samples != components + len(extras) or extras not in ((), (1,), (2,)):
        raise ValueError(
            f"Unsupported lossless TIFF color layout: {photometric}, {samples} samples. "
            "Use grayscale, RGB or CMYK with at most one tagged alpha channel. "
            "Remove other extra channels."
        )
    alpha = None
    if extras:
        alpha = "associated" if extras == (1,) else "straight"
    profile = page.tags.get(34675)
    return PdfImageSpec(
        width, height, components, int(bits), None, alpha, photometric == "MINISWHITE",
        icc_size_bytes=profile.count if profile is not None else 0,
    )


@contextmanager
def _native_image(source_path: Path, page_index: int):
    if source_path.suffix.lower() == ".png":
        yield read_lossless_png(source_path, page_index)
        return
    with tifffile.TiffFile(str(source_path)) as tiff:
        page = tiff.pages[page_index]
        layout = _page_layout(page)
        profile_tag = page.tags.get(34675)
        if profile_tag is not None:
            profile = bytes(profile_tag.value)
            validate_source_profile(profile, layout.components)
            layout = replace(layout, icc_profile=profile)
        aspect = (layout.width / tiff_page_dpi(page, "XResolution")) / (
            layout.height / tiff_page_dpi(page, "YResolution")
        )
        yield layout, aspect, lambda: iter_tiff_blocks(tiff.filehandle, page)


def export_lossless_image_pdf(
    source_path: Path,
    *,
    page_index: int,
    widths_mm: list[float],
    height_mm: float,
    bleed_mm: float,
    overlap_mm: float,
    overlap_mode: str,
    base_name: str,
    outdir: Path,
    fit_mode: str = "stretch",
    overwrite: bool = False,
    cleanup_stale: bool = False,
    cancel_check=None,
    verify_outputs: bool = True,
    log_cb=None,
    output_plan: OutputPlan | None = None,
    overlap_marks: bool = False,
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY,
    cuts: Cuts | None = None,
    crop: Crop | None = None,
) -> list[Path]:
    """Split TIFF or PNG pixels into PDF panels without resampling or color conversion."""

    def check_cancelled():
        if cancel_check and cancel_check():
            raise ExportCancelled("Export cancelled.")

    check_cancelled()
    fit_mode = str(fit_mode or "stretch").strip().lower()
    if fit_mode not in {"stretch", "width", "height"}:
        raise ValueError(f"Unsupported PDF Preserve fit mode: {fit_mode}")
    panel_layout, target_width_mm, _ = build_layout(widths_mm, height_mm, bleed_mm, overlap_mm, overlap_mode, cuts)
    target_width_pt = mm_to_pt(target_width_mm)
    target_height_pt = mm_to_pt(height_mm + 2 * bleed_mm)
    final_paths = list(output_plan.final_paths) if output_plan else build_output_paths(outdir, base_name, len(panel_layout), "pdf", preserve_vectors=True)

    source_type = "PNG" if source_path.suffix.lower() == ".png" else "TIFF"
    with _native_image(source_path, page_index) as (layout, aspect, blocks):
        bits = layout.bits
        # The kept part in source pixels. A side may lie between two of them.
        left, top, right, bottom = crop or WHOLE
        left, right = left * layout.width, right * layout.width
        top, bottom = top * layout.height, bottom * layout.height
        width, height = right - left, bottom - top
        across, down = span(crop)
        aspect *= across / down
        artwork_width_pt = target_width_pt
        if fit_mode != "stretch":
            # Fit the physical page, including the pixel aspect ratio, without
            # resampling the source or altering the requested panel widths.
            if fit_mode == "width":
                target_height_pt = target_width_pt / aspect
            else:
                artwork_width_pt = target_height_pt * aspect
                if overlap_marks and overlap_mark_opacity:
                    check_height_fit_marks(panel_layout, bleed_mm, artwork_width_pt)
        if log_cb:
            log_cb(f"Target full size: {target_width_mm:.1f} x {pt_to_mm(target_height_pt):.1f} mm")
        icc_profile = layout.icc_profile
        compressed_icc = None
        if layout.needs_straight_copy and icc_profile:
            # Compress once per TIFF page. Verification compares the decoded
            # ICC bytes directly with the original tag, for every panel.
            candidate = zlib.compress(icc_profile, level=6)
            if len(candidate) + len(_FLATE_FILTER) < len(icc_profile):
                compressed_icc = candidate
        writers: list[_PdfImageWriter] = []
        with StagedOutputSet(
            final_paths, overwrite=overwrite, cleanup_stale=cleanup_stale, plan=output_plan
        ) as outputs:
            with ExitStack() as files:
                # Reserve one eighth of a fixed job budget for the three
                # small plain alternatives. Only mask and original use spools.
                share = _SPOOL_BUDGET // len(panel_layout)
                cache_bytes = share // 24
                spool_bytes = max(1, (share - 3 * cache_bytes) // 2)

                def spool() -> BinaryIO:
                    return files.enter_context(
                        tempfile.SpooledTemporaryFile(max_size=spool_bytes, dir=outdir)
                    )

                x_scale = artwork_width_pt / width
                y_scale = target_height_pt / height
                for panel, stage_path in zip(panel_layout, outputs.stage_paths, strict=True):
                    check_cancelled()
                    panel_x0_pt = mm_to_pt(panel.outer_left)
                    panel_x1_pt = mm_to_pt(panel.outer_right)
                    pixel_x0 = max(0, math.floor(_pixel_edge(left + panel_x0_pt / artwork_width_pt * width)))
                    pixel_x1 = min(math.ceil(_pixel_edge(right)),
                                   math.ceil(_pixel_edge(left + panel_x1_pt / artwork_width_pt * width)))
                    y0 = mm_to_pt(panel.outer_top) if cuts else 0
                    y1 = mm_to_pt(panel.outer_bottom) if cuts else target_height_pt
                    pixel_y0 = max(0, math.floor(_pixel_edge(top + y0 / y_scale)))
                    pixel_y1 = min(math.ceil(_pixel_edge(bottom)), math.ceil(_pixel_edge(top + y1 / y_scale)))
                    if pixel_x0 >= pixel_x1 or pixel_y0 >= pixel_y1:
                        raise ValueError(f"Panel {panel.index} lies outside the fitted {source_type} artwork.")
                    # As in vector placement, center a partial height-fit crop
                    # when the right edge extends past the source.
                    margin = max(0.0, panel_x1_pt - artwork_width_pt) / 2
                    marks = panel_marks(
                        panel_layout, panel.index - 1, bleed_mm, enabled=overlap_marks,
                        opacity_percent=overlap_mark_opacity,
                    )
                    writers.append(
                        _PdfImageWriter(
                            files.enter_context(stage_path.open("wb")),
                            spool=spool,
                            cache_bytes=cache_bytes,
                            image=replace(layout, width=pixel_x1 - pixel_x0, height=pixel_y1 - pixel_y0),
                            compressed_icc=compressed_icc,
                            pixel_x0=pixel_x0,
                            page_width_pt=panel_x1_pt - panel_x0_pt,
                            page_height_pt=y1 - y0,
                            pixel_y0=pixel_y0,
                            image_y_pt=y1 - (pixel_y1 - top) * y_scale if cuts or crop else 0,
                            image_height_pt=(pixel_y1 - pixel_y0) * y_scale if cuts or crop else None,
                            trim=panel.trim if cuts else finished_trim_box(
                                panel_x1_pt - panel_x0_pt, target_height_pt, bleed_mm,
                                first=panel.index == 1, last=panel.index == len(panel_layout),
                            ),
                            image_x_pt=(pixel_x0 - left) * x_scale - panel_x0_pt + margin,
                            image_width_pt=(pixel_x1 - pixel_x0) * x_scale,
                            margin_pt=margin,
                            marks=marks,
                        )
                    )
                # Enter the pool last so an error drains all in-flight writes
                # before ExitStack releases any file or compression resources.
                pool = None
                if layout.needs_straight_copy:
                    pool = files.enter_context(ThreadPoolExecutor(max_workers=2, thread_name_prefix="tiff-pdf"))
                active = writers
                for replay in (False, True):
                    for row0, rows in blocks():
                        check_cancelled()
                        if bits == 16:
                            rows = rows.astype(">u2", casting="equiv", copy=False)
                        for writer in active:
                            writer.write(rows, pool, replay, row0)
                        del rows
                    check_cancelled()
                    active = [writer for writer in active if writer.finish_streams(replay)]
                    if not active:
                        break

                for writer in writers:
                    check_cancelled()
                    writer.finish(check_cancelled)
            if verify_outputs:
                for path, panel, writer in zip(outputs.stage_paths, panel_layout, writers, strict=True):
                    check_cancelled()
                    outputs.snapshot_for_verification(path, cancel_check=cancel_check)
                    verify_pdf_output(
                        path,
                        expected_size_pt=(mm_to_pt(panel.outer_width),
                                          mm_to_pt(panel.outer_height) if cuts else target_height_pt),
                        expected_image=writer.image,
                        expected_trim_pt=writer.trim,
                        expected_mark_opacity=writer.mark_opacity,
                        check_cancelled=check_cancelled,
                    )
            check_cancelled()
            outputs.commit(cancel_check=cancel_check)

    if log_cb:
        alpha_note = f" with {layout.alpha} alpha" if layout.alpha else ""
        log_cb(f"[LOSSLESS] Embedded original {bits}-bit {source_type} pixels{alpha_note} into {len(final_paths)} PDF panel(s) without resampling.")
        if layout.needs_straight_copy:
            log_cb("[LOSSLESS] Display and print use straight alpha. The PDF alternate retains the premultiplied source.")
    return final_paths


# Existing direct callers use the TIFF-specific name.
export_lossless_tiff_pdf = export_lossless_image_pdf
