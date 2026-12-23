from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .crop import Crop
from .cuts import Cuts
from .overlap_marks import DEFAULT_MARK_OPACITY


@dataclass(frozen=True)
class ProfileExportValues:
    bleed_mm: float
    widths_mm: list[float]
    height_mm: float
    overlap_mm: float
    overlap_mode: str
    dpi: int
    export_format: str
    preserve_vectors: bool
    color_mode: str
    icc_mode: str
    icc_profile_path: str
    rendering_intent: str
    overlap_marks: bool = False
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY
    cuts: Cuts | None = None
    crop: Crop | None = None


@dataclass(frozen=True)
class PendingExportJob:
    iid: str
    source_path: Path
    output_name: str
    page_index: int
    values: ProfileExportValues
