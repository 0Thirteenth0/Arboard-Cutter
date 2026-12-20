"""Backwards-compatible Python export helpers from the original desktop entry point."""
from pathlib import Path

from src.artboard_cutter_core.export import ExportOptions
from src.artboard_cutter_core.export import process_file as core_process_file
from src.artboard_cutter_core.layout import (
    compute_panel_layout as core_compute_panel_layout,
)
from src.artboard_cutter_core.layout import (
    parse_widths_list as core_parse_widths_list,
)
from src.artboard_cutter_core.modes import (
    normalize_export_mode as core_normalize_export_mode,
)
from src.artboard_cutter_core.output_io import (
    OutputPlan,
)
from src.artboard_cutter_core.overlap_marks import (
    DEFAULT_MARK_OPACITY,
)
from src.artboard_cutter_core.pdf_io import force_page_boxes as core_force_page_boxes
from src.artboard_cutter_core.pdf_io import open_pdf_robust as core_open_pdf_robust
from src.artboard_cutter_core.profiles import (
    validate_output_name as core_validate_output_name,
)
from src.artboard_cutter_core.raster_export import (
    export_artboards_streaming_from_src as core_export_raster,
)
from src.artboard_cutter_core.units import (
    compute_scale_matrix as core_compute_scale_matrix,
)
from src.artboard_cutter_core.units import (
    estimate_pixels as core_estimate_pixels,
)
from src.artboard_cutter_core.units import (
    fmt_mm as core_fmt_mm,
)
from src.artboard_cutter_core.units import (
    mm_to_pt as core_mm_to_pt,
)
from src.artboard_cutter_core.units import (
    pt_to_mm as core_pt_to_mm,
)
from src.artboard_cutter_core.vector_export import (
    export_artboards_vector_uniform as core_export_vector,
)


def mm_to_pt(mm: float) -> float:
    return core_mm_to_pt(mm)

def pt_to_mm(pt: float) -> float:
    return core_pt_to_mm(pt)

def force_page_boxes(page):
    return core_force_page_boxes(page)

def open_pdf_robust(p: Path):
    return core_open_pdf_robust(p)

def compute_scale_matrix(src_rect, target_w_pt, target_h_pt):
    return core_compute_scale_matrix(src_rect, target_w_pt, target_h_pt)

def estimate_pixels(w_pt, h_pt, dpi):
    return core_estimate_pixels(w_pt, h_pt, dpi)

def fmt_mm(v: float) -> str:
    return core_fmt_mm(v)

def parse_widths_list(s: str):
    return core_parse_widths_list(s)

def validate_output_name(name: str) -> str:
    return core_validate_output_name(name)

def normalize_overlap_mode(mode: str) -> str:
    return "Left" if (mode or "").strip().lower().startswith("left") else "Shared"

def overlap_mode_key(mode: str) -> str:
    return "left" if normalize_overlap_mode(mode) == "Left" else "shared"

def normalize_export_mode(mode: str) -> str:
    return core_normalize_export_mode(mode)

def compute_panel_layout(widths_mm, bleed_mm, overlap_mm, overlap_mode="Shared"):
    """
    Build per-panel horizontal extents so that:
      - bleed applies only to the outer edges (first/last panel)
      - shared mode overlaps are split equally between adjacent panels
      - left mode places full internal overlap on the right-hand panel's left edge
    Returns (layout, total_width_mm, overlap_eff) where layout is a list of dicts:
      {"outer_left", "outer_right", "content_left", "content_right", "width"}
    """
    layout, total_width, overlap_eff = core_compute_panel_layout(widths_mm, bleed_mm, overlap_mm, overlap_mode_key(overlap_mode))
    return [panel.to_legacy_dict() for panel in layout], total_width, overlap_eff


# ---------------------- Core processing ----------------------
# Raster path resamples to exact pixels and writes DPI metadata.
def export_artboards_streaming_from_src(
    src_doc,
    widths_mm,
    height_mm,
    bleed_mm,
    overlap_mm,
    base_name,
    outdir: Path,
    dpi: int,
    export_fmt: str = "pdf",
    log_cb=None,
    overlap_mode="Shared",
    overlap_marks: bool = False,
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY,
):
    return core_export_raster(
        src_doc,
        widths_mm,
        height_mm,
        bleed_mm,
        overlap_mm,
        overlap_mode_key(overlap_mode),
        base_name,
        outdir,
        dpi,
        export_fmt,
        log_cb=log_cb,
        overlap_marks=overlap_marks,
        overlap_mark_opacity=overlap_mark_opacity,
    )

# Vector (uniform) path with fit mode (unchanged)
def export_artboards_vector_uniform(
    src_doc,
    widths_mm,
    height_mm,
    bleed_mm,
    overlap_mm,
    base_name,
    outdir: Path,
    fit_mode: str = "height",  # "height" or "width"
    log_cb=None,
    overlap_mode="Shared",
    overlap_marks: bool = False,
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY,
):
    return core_export_vector(
        src_doc,
        widths_mm,
        height_mm,
        bleed_mm,
        overlap_mm,
        overlap_mode_key(overlap_mode),
        base_name,
        outdir,
        fit_mode,
        log_cb=log_cb,
        overlap_marks=overlap_marks,
        overlap_mark_opacity=overlap_mark_opacity,
    )

def process_file(
    file_path: Path,
    bleed_mm: float,
    widths_mm,
    height_mm: float,
    overlap_mm: float,
    dpi: int,
    output_root: Path,
    overlap_mode: str = "Shared",
    export_fmt: str = "pdf",
    preserve_vectors: bool = False,
    vector_fit_mode: str = "stretch",  # "stretch", "height", or "width"
    page_index: int = 0,
    output_name: str | None = None,
    overwrite: bool = False,
    cleanup_stale: bool = False,
    cancel_check=None,
    color_mode: str = "RGB",
    icc_mode: str = "Off",
    icc_profile_path: str = "",
    rendering_intent: str = "Perceptual",
    verify_outputs: bool = True,
    log_cb=None,
    output_plan: OutputPlan | None = None,
    overlap_marks: bool = False,
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY,
):
    return core_process_file(
        file_path,
        ExportOptions(
            bleed_mm=bleed_mm,
            widths_mm=list(widths_mm),
            height_mm=height_mm,
            overlap_mm=overlap_mm,
            overlap_mode=overlap_mode_key(overlap_mode),
            overlap_marks=overlap_marks,
            overlap_mark_opacity=overlap_mark_opacity,
            dpi=dpi,
            output_root=output_root,
            export_fmt=export_fmt,
            preserve_vectors=preserve_vectors,
            vector_fit_mode=vector_fit_mode,
            page_index=page_index,
            output_name=output_name,
            overwrite=overwrite,
            cleanup_stale=cleanup_stale,
            cancel_check=cancel_check,
            color_mode=color_mode,
            icc_mode=icc_mode,
            icc_profile_path=icc_profile_path,
            rendering_intent=rendering_intent,
            verify_outputs=verify_outputs,
            output_plan=output_plan,
        ),
        log_cb=log_cb,
    )
