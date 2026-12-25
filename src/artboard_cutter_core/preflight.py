from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from .cuts import Cuts, build_layout
from .overlap_marks import cut_ticks, panel_marks, raster_mark_ranges
from .pdf_io import check_pdf_sheet_size
from .raster_export import (
    MAX_JPEG_DIMENSION,
    check_cut_grid,
    choose_safe_raster_dpi,
    cut_boxes,
    lost_cut_joins,
    panel_pixel_grids,
)
from .units import mm_to_pt
from .verification import PdfImageSpec


class Notice(str):
    """A warning, with a short code that stays the same whatever numbers it names."""

    code: str

    def __new__(cls, code: str, text: str):
        notice = super().__new__(cls, text)
        notice.code = code
        return notice


@dataclass(frozen=True)
class ExportEstimate:
    panel_count: int
    requested_dpi: int | None
    effective_dpi: int | None
    largest_panel_pixels: int
    estimated_raw_bytes: int
    estimated_disk_bytes: int
    uses_streaming_tiff: bool
    uses_bigtiff: bool
    free_disk_bytes: int | None
    warnings: tuple[Notice, ...]
    typical_jpeg_bytes: int | None = None
    assembled_width_note: str = ""

    def summary_lines(self) -> list[str]:
        lines = [f"Panels: {self.panel_count}"]
        if self.assembled_width_note:
            lines.append(self.assembled_width_note)
        if self.requested_dpi:
            dpi_text = str(self.requested_dpi)
            if self.effective_dpi != self.requested_dpi:
                dpi_text += f" requested / {self.effective_dpi} effective"
            lines.append(f"DPI: {dpi_text}")
            lines.append(f"Largest panel: {self.largest_panel_pixels / 1e6:.1f} MP")
            lines.append(f"Raw image data: {format_bytes(self.estimated_raw_bytes)}")
            if self.typical_jpeg_bytes is not None:
                lines.append(f"Typical JPEG size: {format_bytes(self.typical_jpeg_bytes)}")
                lines.append(f"Space allowance for detailed JPEGs: {format_bytes(self.estimated_disk_bytes)}")
            else:
                lines.append(f"Estimated output space: {format_bytes(self.estimated_disk_bytes)}")
        elif self.estimated_disk_bytes:
            lines.append(f"Estimated output space: {format_bytes(self.estimated_disk_bytes)}")
        if self.uses_streaming_tiff:
            lines.append(f"TIFF writer: streamed {'BigTIFF' if self.uses_bigtiff else 'TIFF'}")
        if self.free_disk_bytes is not None:
            lines.append(f"Free disk space: {format_bytes(self.free_disk_bytes)}")
        lines.extend(f"Warning: {warning}" for warning in self.warnings)
        return lines


def format_bytes(value: int) -> str:
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def combined_disk_space_warning(estimates: list[ExportEstimate]) -> str | None:
    """Return a batch-level warning when individually safe jobs exceed free space together."""
    total_disk = sum(estimate.estimated_disk_bytes for estimate in estimates)
    free_values = [estimate.free_disk_bytes for estimate in estimates if estimate.free_disk_bytes is not None]
    if not free_values:
        return None
    free_disk = min(free_values)
    if total_disk * 1.2 <= free_disk:
        return None
    return (
        f"Combined batch may exceed available disk space ({format_bytes(total_disk)} estimated / "
        f"{format_bytes(free_disk)} free)."
    )


def estimate_export_job(
    *,
    widths_mm: list[float],
    height_mm: float,
    bleed_mm: float,
    overlap_mm: float,
    overlap_mode: str,
    dpi: int | None,
    color_mode: str,
    export_format: str,
    preserve_vectors: bool,
    output_root: Path | None = None,
    source_size_bytes: int | None = None,
    icc_size_bytes: int = 0,
    tiff_image: PdfImageSpec | None = None,
    overlap_marks: bool = False,
    cuts: Cuts | None = None,
) -> ExportEstimate:
    layout, full_width, _ = build_layout(widths_mm, height_mm, bleed_mm, overlap_mm, overlap_mode, cuts)
    full_height = height_mm + 2 * bleed_mm
    heights = [p.outer_height if cuts else full_height for p in layout]
    if preserve_vectors:
        for panel, height in zip(layout, heights):
            check_pdf_sheet_size(mm_to_pt(panel.outer_width), mm_to_pt(height))
    free = None
    warnings = []
    marks_active = overlap_marks and len(layout) > 1 and bleed_mm > 0 and overlap_mm > 0
    if marks_active and cuts and not any(next(cut_ticks(p, bleed_mm), None) for p in layout):
        warnings.append(Notice("marks", "Overlap marks skipped. No joins reach the outside bleed."))
    if output_root is not None:
        try:
            free = shutil.disk_usage(output_root).free
        except OSError as exc:
            warnings.append(Notice("disk", f"Could not check available disk space for {output_root}: {exc}"))
    if preserve_vectors:
        if layout and round(max(*heights, *(p.outer_width for p in layout)), 8) > 5080:
            warnings.append(Notice(
                "sheet",
                "A panel exceeds 5,080 mm including bleed or overlap. Some printers limit PDF page size. "
                "Split wide artwork into more panels or confirm the full size with your printer."
            ))
        if source_size_bytes is None and not tiff_image:
            disk = 0
            warnings.append(Notice("disk", "Lossless PDF output size could not be estimated from the source file."))
        else:
            # Each single-panel PDF may import the source page resources. This
            # intentionally favors a conservative estimate for disk safety.
            disk = int(max(0, source_size_bytes or 0) * max(1, len(layout)) * 1.1)
        if tiff_image and layout:
            # A highly compressed original may expand greatly under Flate.
            # Include duplicated seam pixels and an ICC stream per panel.
            sample_bytes = tiff_image.bits // 8
            channels = tiff_image.components + int(tiff_image.alpha is not None)
            panel_pixels = [
                (math.ceil(p.outer_right / full_width * tiff_image.width)
                 - math.floor(p.outer_left / full_width * tiff_image.width))
                * (math.ceil(p.outer_bottom / full_height * tiff_image.height)
                   - math.floor(p.outer_top / full_height * tiff_image.height) if cuts else tiff_image.height)
                for p in layout
            ]
            copies = 2 if tiff_image.needs_straight_copy else 1
            output = sum(panel_pixels) * channels * sample_bytes * copies
            # Original colors and one mask can spill while the current
            # panel is being finalized. Straight alpha spools only its mask.
            spill_channels = channels if copies == 2 else int(tiff_image.alpha is not None)
            spill = max(panel_pixels) * sample_bytes * spill_channels
            icc = max(tiff_image.icc_size_bytes, len(tiff_image.icc_profile or b""))
            overhead = len(layout) * (8192 + icc + (3 * tiff_image.height if copies == 2 else 0))
            disk = math.ceil((output + spill + overhead) * 1.1)
        if free is not None and disk * 1.2 > free:
            warnings.append(Notice("disk", "Estimated output may exceed available disk space."))
        return ExportEstimate(len(layout), None, None, 0, 0, disk, False, False, free, tuple(warnings))

    requested = int(dpi or 0)
    sizes = [(mm_to_pt(panel.outer_width), mm_to_pt(height)) for panel, height in zip(layout, heights)]
    fmt = export_format.lower()
    streaming = fmt in {"tif", "tiff"}
    pixel_layout = layout if fmt != "pdf" else None
    effective = requested if streaming else choose_safe_raster_dpi(
        sizes, requested, color_mode, fmt, layout=pixel_layout,
    )[0]
    if fmt == "pdf":
        for size in sizes:
            check_pdf_sheet_size(*size)
    components = 4 if str(color_mode).upper() == "CMYK" else 3
    grids = panel_pixel_grids(sizes, effective, pixel_layout)
    width_note = ""
    if cuts and pixel_layout:
        check_cut_grid(layout, grids, effective)
        if overlap_mm > 0 and any(next(lost_cut_joins(p, effective), None) for p in layout):
            warnings.append(Notice("joins", "Some joins have no overlap after pixel rounding. Increase the overlap or DPI."))
        for i, (panel, grid) in enumerate(zip(layout, grids)):
            marks = panel_marks(layout, i, bleed_mm, enabled=marks_active)
            if marks:
                boxes = cut_boxes(panel, grid, effective, marks, jpeg=fmt in ("jpg", "jpeg"))
                if len(boxes) < len(marks.segments)*2:
                    warnings.append(Notice("marks", "Some overlap marks will be skipped. Increase bleed or DPI to protect the trim."))
                    break
    if pixel_layout and len(grids) > 1 and effective > 0 and not cuts:
        extra = sum(grid.left == grid.right for grid in grids)
        actual = (grids[-1].right + extra) * 25.4 / effective
        error = actual - full_width
        difference = f"{error:+.3f} mm" if abs(error) >= 0.0005 else "within 0.001 mm"
        width_note = f"Assembled width including bleed: {actual:,.3f} mm ({difference} after pixel rounding)"
        if extra:
            warnings.append(Notice("narrow", "Some panels are narrower than one pixel. Increase DPI to preserve their size."))
        if overlap_mm > 0 and any(a.right <= b.left for a, b in pairwise(grids)):
            warnings.append(Notice("joins", "Some joins have no overlap after pixel rounding. Increase the overlap or DPI."))
    if marks_active and not cuts and fmt != "pdf" and not raster_mark_ranges(
        bleed_mm, height_mm + 2 * bleed_mm, grids[0].height, jpeg=fmt in ("jpg", "jpeg"),
    ):
        warnings.append(Notice("marks", "Overlap marks will be skipped. Increase bleed or DPI to keep marks clear of the trim."))
    pixel_counts = [g.width * g.height for g in grids]
    largest = max(pixel_counts, default=0)
    raw = sum(pixel_counts) * components
    typical_jpeg = None
    if fmt == "pdf":
        # The PDF writer inserts an uncompressed pixmap, plus page objects
        # and the renderer's built-in RGB or CMYK profile.
        disk = raw + len(layout) * (256 * 1024 if components == 4 else 16 * 1024)
    elif streaming:
        disk = int(raw * 1.05)
    else:
        # Quality 95 with 4:4:4 sampling can approach or exceed raw size on
        # detailed inputs, especially if the optimized encoder has to retry.
        # Allow 25% over the padded 8x8 blocks plus a header per panel.
        padded = sum(((g.width + 7) // 8) * ((g.height + 7) // 8) * 64 for g in grids)
        disk = padded * components * 5 // 4 + len(layout) * 4096
        typical_jpeg = int(raw * 0.35) + len(layout) * (icc_size_bytes + 1024)
    disk += len(layout) * icc_size_bytes
    bigtiff = streaming and any(pixels * components >= 3_800_000_000 for pixels in pixel_counts)
    if effective != requested:
        reason = "memory safety"
        if fmt in {"jpg", "jpeg"}:
            reason += f" and the JPEG limit of {MAX_JPEG_DIMENSION:,} pixels per axis"
        warnings.append(Notice("dpi", f"DPI will be reduced to {effective} for {reason}."))
    if free is not None and disk * 1.2 > free:
        warnings.append(Notice("disk", "Estimated output may exceed available disk space."))
    if raw > 2_000_000_000:
        warnings.append(Notice("slow", "This is a very large raster job and may take substantial time."))
    return ExportEstimate(
        len(layout), requested, effective, largest, raw, disk, streaming, bigtiff, free, tuple(warnings), typical_jpeg,
        width_note,
    )
