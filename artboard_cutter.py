#!/usr/bin/env python3
"""Legacy raster-only crop CLI, with transactional panel replacement.

Example:
    python artboard_cutter.py input.pdf --b 20 --h 1200 --widths 1000 400 -o ./out --dpi 300

All dimensions are in millimetres. AI files must be PDF-compatible.
"""

import argparse
import sys
from dataclasses import replace
from pathlib import Path

import pymupdf as fitz

from src.artboard_cutter_core.color_management import PreparedColorManagement
from src.artboard_cutter_core.layout import format_panel_label
from src.artboard_cutter_core.output_io import (
    OutputConflictError,
    OutputPlan,
    StagedOutputSet,
    build_output_paths,
    protect_sources,
)
from src.artboard_cutter_core.pdf_io import finished_trim_box
from src.artboard_cutter_core.profiles import validate_output_name
from src.artboard_cutter_core.raster_export import (
    _raise_if_silent_blank_render,
    _render_crop,
    add_raster_pdf_page,
    choose_safe_raster_dpi,
    render_dimensions,
)
from src.artboard_cutter_core.source_state import source_revision
from src.artboard_cutter_core.units import compute_scale_matrix, mm_to_pt, pt_to_mm
from src.artboard_cutter_core.validation import validate_export_values
from src.artboard_cutter_core.vector_export import printable_page
from src.artboard_cutter_core.verification import (
    RasterPdfSpec,
    pixmap_is_unicolor,
    verify_pdf_output,
)


def _draw_hairline_border(page: fitz.Page) -> None:
    """Draw a 0.1 pt rectangle exactly on the page edges for visual verification."""
    shape = page.new_shape()
    shape.draw_rect(page.rect)
    shape.finish(color=(0, 0, 0), width=0.1, fill=None)
    shape.commit()


def export_artboard_crops_from_scaled_pdf_bytes(
    scaled_pdf_bytes: bytes,
    widths_mm: list[float],
    height_mm: float,
    bleed_mm: float,
    base_name: str,
    outdir: Path,
    log: bool,
    draw_edges: bool,
    dpi: int = 300,
    *,
    overwrite: bool = False,
    plan: OutputPlan | None = None,
) -> None:
    """Compatibility entry point for callers with a PDF already in memory."""
    with fitz.open("pdf", scaled_pdf_bytes) as source:
        _export_panels(
            source, widths_mm, height_mm, bleed_mm, base_name, outdir,
            log=log, draw_edges=draw_edges, dpi=dpi, overwrite=overwrite, plan=plan,
        )


def _export_panels(source, widths_mm, height_mm, bleed_mm, base_name, outdir, *, log, draw_edges, dpi, overwrite, plan):
    """Map each panel directly from the original. CLI bleed applies on every side."""
    paths = build_output_paths(outdir, validate_output_name(base_name), len(widths_mm), "pdf")
    full_width_pt = mm_to_pt(sum(widths_mm) + 2 * bleed_mm)
    height_pt = mm_to_pt(height_mm + 2 * bleed_mm)
    sizes = [(mm_to_pt(w + 2 * bleed_mm), height_pt) for w in widths_mm]
    effective, _ = choose_safe_raster_dpi(sizes, dpi, "RGB")
    if effective != dpi:
        print(f"Reducing all panels from {dpi} to {effective} DPI to fit the raster memory budget.", file=sys.stderr)
    color = PreparedColorManagement("Off", "RGB")
    with (
        StagedOutputSet(paths, overwrite=overwrite, plan=plan) as outputs,
        printable_page(source, 0) as (doc, index),
    ):
        artwork = doc.load_page(index)
        rect = artwork.rect
        sx, sy = compute_scale_matrix(rect, full_width_pt, height_pt)
        offset = 0.0
        for width, size, stage in zip(widths_mm, sizes, outputs.stage_paths, strict=True):
            x0, x1 = mm_to_pt(offset), mm_to_pt(offset + width + 2 * bleed_mm)
            clip = fitz.Rect(rect.x0 + x0 / sx, rect.y0, rect.x0 + x1 / sx, rect.y1)
            grid = render_dimensions(*size, effective)
            pix = _render_crop(artwork, clip, *grid, color)
            varies = not pixmap_is_unicolor(pix)
            _raise_if_silent_blank_render(artwork, varies, clip, sx, sy, color, pix.pixel(0, 0))
            with fitz.open() as out:
                trim = finished_trim_box(*size, bleed_mm)
                page, _ = add_raster_pdf_page(out, *size, pix, trim)
                if draw_edges:
                    _draw_hairline_border(page)
                raster_spec = RasterPdfSpec.capture(pix, page)
                out.save(stage)
            del pix
            outputs.snapshot_for_verification(stage)
            result = verify_pdf_output(
                stage, expected_size_pt=size, source_varies=varies, expected_raster=raster_spec,
                expected_trim_pt=trim,
            )
            if varies and result.uniform:
                raise RuntimeError("Output is uniform but the source crop contains artwork.")
            if log:
                print(f"[CROP] x=[{pt_to_mm(x0):.3f},{pt_to_mm(x1):.3f}] mm  "
                      f"grid={grid[0]}x{grid[1]} px at {effective} DPI")
            offset += width
        outputs.commit()
    for path in paths:
        print(f"Exported {path.name}")


def parse_args():
    p = argparse.ArgumentParser(description="Raster scale + artboard crop exporter")
    p.add_argument("input", help="Input PDF or AI (PDF-compatible)")
    p.add_argument("--b", "--bleed", dest="bleed_mm", type=float, required=True, help="Bleed in mm")
    p.add_argument("--h", "--height", dest="height_mm", type=float, required=True, help="Artboard height in mm (content)")
    p.add_argument("--widths", nargs='+', type=float, required=True, help="Artboard widths in mm (content)")
    p.add_argument("-o", "--outdir", default="./out", help="Output directory")
    p.add_argument("--dpi", type=int, default=300, help="Raster DPI for scaling and crops (default 300)")
    p.add_argument("--log-transform", action="store_true", help="Print debug info")
    p.add_argument("--draw-edges", action="store_true", help="Draw a 0.1pt border on outputs")
    p.add_argument("--overwrite", action="store_true", help="Replace existing numbered panels as one set")
    return p.parse_args()


def main():
    args = parse_args()

    in_path = Path(args.input)
    outdir = Path(args.outdir)
    values = validate_export_values(
        output_name=in_path.stem, bleed_mm=args.bleed_mm, widths_mm=args.widths,
        height_mm=args.height_mm, overlap_mm=0, overlap_mode="shared",
        dpi=args.dpi, export_format="pdf", preserve_vectors=False,
    )
    widths_mm = values.widths_mm
    bleed_mm = values.bleed_mm
    height_mm = values.height_mm
    outdir.mkdir(parents=True, exist_ok=True)

    target_w_pt = mm_to_pt(sum(widths_mm) + 2 * bleed_mm)
    target_h_pt = mm_to_pt(height_mm + 2 * bleed_mm)

    print(f"Input: {in_path.name}")
    print(f"Bleed: {bleed_mm:.1f} mm   Height: {height_mm:.1f} mm   Artboards: {len(widths_mm)}")
    labels = ", ".join(map(format_panel_label, widths_mm))
    print(f"Widths: [{labels}] mm  -> total content width: {format_panel_label(sum(widths_mm))} mm")
    print(f"Target full size (with outer bleeds): {pt_to_mm(target_w_pt):.1f} x {pt_to_mm(target_h_pt):.1f} mm")
    print(f"Output dir: {outdir}")

    paths = build_output_paths(outdir, validate_output_name(in_path.stem), len(widths_mm), "pdf")
    plan = OutputPlan.capture(paths, cleanup_stale=False)
    plan = replace(plan, source=(in_path, source_revision(in_path)))
    protect_sources([plan], [in_path])
    if plan.existing and not args.overwrite:
        raise OutputConflictError(f"{plan.existing[0].path} already exists. Use --overwrite to replace panels.")
    with fitz.open(in_path) as src:
        _export_panels(
            src, widths_mm, height_mm, bleed_mm, in_path.stem, outdir,
            log=args.log_transform, draw_edges=args.draw_edges, dpi=args.dpi,
            overwrite=args.overwrite, plan=plan,
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, fitz.mupdf.FzErrorBase) as exc:
        sys.exit(f"Export failed: {exc}")
