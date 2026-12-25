from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .concurrency import PDF_OPERATION_LOCK
from .crop import Crop, span
from .cuts import Cuts
from .illustrator_integration import get_illustrator_artboard_names
from .layout import parse_widths_list
from .modes import is_pdf_preserve_mode, normalize_export_mode
from .overlap_marks import DEFAULT_MARK_OPACITY
from .pdf_io import open_pdf_robust
from .source_state import SourcePage, check_source, merge_revision, source_revision
from .units import fmt_mm, pt_to_mm

INVALID_OUTPUT_NAME_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


@dataclass
class ArtworkProfile:
    """Session-only state for one queued artwork file."""

    file_path: str
    output_name: str = ""
    source_page_index: int = 0
    source_page_count: int = 1
    original_width_mm: float | None = None
    original_height_mm: float | None = None
    panel_widths: str = ""
    height_mm: str = ""
    bleed_mm: str = "0"
    overlap_mm: str = "0"
    overlap_mode: str = "Shared"
    dpi: str = "150"
    color_mode: str = "RGB"
    icc_mode: str = "Off"
    icc_profile_path: str = ""
    rendering_intent: str = "Perceptual"
    export_format: str = "PDF"
    raster_export_format: str = "PDF"
    export_mode: str = "Raster"
    preserve_vectors: bool = False
    vector_fit_mode: str = "stretch"
    output_status: str = "Ready"
    validation_state: str = "pending"
    selected: bool = False
    source_revision: str = ""
    source_changed: bool = False
    overlap_marks: bool = False
    overlap_mark_opacity: str = str(DEFAULT_MARK_OPACITY)
    # Draft text typed into Panels. Only Set changes the requested widths.
    pending_panel_count: str | None = None
    cuts: Cuts | None = None
    # The part of the page to print, see crop.py. The source file stays whole.
    crop: Crop | None = None
    # Workspace only. Never add this offset to an artwork crop or a print sheet.
    canvas_position: tuple[float, float] | None = None
    # Off prints without bleed and overlap. The typed values stay for when it is on again.
    bleed_on: bool = True
    # Boothworks: what the panels of a planned wall are called, from left to right. Shown while there are as many, print files are named after the artwork.
    panel_names: tuple[str, ...] = ()
    # Codes of the warnings, see issues.py, that don't matter for this artboard.
    dismissed: tuple[str, ...] = ()

    @property
    def active_bleed_mm(self) -> float:
        return float(self.bleed_mm) if self.bleed_on else 0.0

    @property
    def active_overlap_mm(self) -> float:
        if not self.bleed_on:
            return 0.0
        return float(self.overlap_mm) if self.overlap_mm.strip() else 2 * self.active_bleed_mm

    def refresh_source(self, page: SourcePage) -> bool:
        """Refresh the reference size without changing requested panel sizes."""
        self.source_revision, revision_changed = merge_revision(self.source_revision, page.revision)
        changed = (
            revision_changed
            or self.source_page_count != page.page_count
            or (self.original_width_mm is not None and abs(self.original_width_mm - page.width_mm) > 0.001)
            or (self.original_height_mm is not None and abs(self.original_height_mm - page.height_mm) > 0.001)
        )
        self.original_width_mm, self.original_height_mm = page.width_mm, page.height_mm
        self.source_page_count = page.page_count
        if changed:
            self.source_changed = True
            self.warn_again("changed")
            self.mark_edited()
        return changed

    def warn_again(self, code: str) -> None:
        """It happened once more, so an earlier dismissal doesn't cover it."""
        self.dismissed = tuple(c for c in self.dismissed if c != code)

    def mark_edited(self) -> None:
        self.validation_state = "pending"
        if self.output_status == "Done":
            self.output_status = "Ready"

    @property
    def artwork_size_mm(self) -> tuple[float | None, float | None]:
        """The part of the source that prints, as large as it is in the file."""
        if self.original_width_mm is None or self.original_height_mm is None:
            return None, None
        across, down = span(self.crop)
        return self.original_width_mm * across, self.original_height_mm * down

    @property
    def file_name(self) -> str:
        return self.output_name or Path(self.file_path).stem

    @property
    def source_file_name(self) -> str:
        return Path(self.file_path).name

    def validate_output_name(self) -> None:
        validate_output_name(self.file_name)

    def original_size_label(self) -> str:
        if self.original_width_mm is None or self.original_height_mm is None:
            return "-"
        return f"{fmt_mm(self.original_width_mm)} x {fmt_mm(self.original_height_mm)} mm"

    def current_size_label(self) -> str:
        """Show the assembled content size. The inspector keeps the panel list."""
        try:
            widths = parse_widths_list(self.panel_widths)
            height = float(self.height_mm)
        except ValueError:
            return "-"
        width = sum(widths)
        if not widths or any(w <= 0 for w in widths) or not math.isfinite(width):
            return "-"
        if height <= 0 or not math.isfinite(height):
            return "-"
        return f"{fmt_mm(width)} x {fmt_mm(height)} mm"

    def reset_size_to_original(self) -> bool:
        if self.original_width_mm is None or self.original_height_mm is None:
            return False
        sides = self.artwork_size_mm
        if self.crop:
            sides = (round(side, 4) for side in sides)
        width, height = (str(side).removesuffix(".0") for side in sides)
        if self.cuts or (self.panel_widths, self.height_mm) != (width, height):
            self.mark_edited()
        self.cuts = None
        self.panel_widths, self.height_mm = width, height
        self.pending_panel_count = None
        self.validation_state = "pending"
        return True

    def apply_export_mode_rules(self) -> None:
        self.export_mode = normalize_export_mode(self.export_mode)
        self.preserve_vectors = is_pdf_preserve_mode(self.export_mode)
        if self.preserve_vectors:
            if self.export_format.upper() in {"JPG", "JPEG", "TIF", "TIFF"}:
                self.raster_export_format = {
                    "JPG": "JPG",
                    "JPEG": "JPG",
                    "TIF": "TIFF",
                    "TIFF": "TIFF",
                }[self.export_format.upper()]
            self.export_format = "PDF"
            self.vector_fit_mode = "stretch"
        elif self.export_format.upper() not in {"PDF", "JPG", "JPEG", "TIF", "TIFF"}:
            self.export_format = self.raster_export_format


def validate_output_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Output name cannot be empty.")
    if cleaned in {".", ".."}:
        raise ValueError("Output name cannot be '.' or '..'.")
    invalid = sorted({ch for ch in cleaned if ch in INVALID_OUTPUT_NAME_CHARS or ord(ch) < 32})
    if invalid:
        raise ValueError(f"Output name contains invalid character(s): {' '.join(invalid)}")
    if cleaned.endswith((" ", ".")):
        raise ValueError("Output name cannot end with a space or period.")
    if cleaned.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError(f"Output name is reserved by Windows: {cleaned}")
    return cleaned


def sanitize_output_name(name: str, fallback: str) -> str:
    cleaned = name.strip()
    chars = []
    for ch in cleaned:
        if ch in INVALID_OUTPUT_NAME_CHARS or ord(ch) < 32:
            chars.append("_")
        else:
            chars.append(ch)
    cleaned = "".join(chars).rstrip(" .")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = fallback
    if cleaned.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return validate_output_name(cleaned)


def make_unique_output_names(names: list[str]) -> list[str]:
    """Return Windows-safe, case-insensitively unique output names."""
    used: set[str] = set()
    result: list[str] = []
    for name in names:
        candidate = name
        suffix = 2
        while candidate.casefold() in used:
            candidate = f"{name}{suffix}"
            suffix += 1
        used.add(candidate.casefold())
        result.append(candidate)
    return result


def create_artwork_profiles(
    file_path: Path,
    *,
    bleed_on: bool = True,
    bleed_mm: str = "0",
    overlap_mm: str = "0",
    overlap_mode: str = "Shared",
    overlap_marks: bool = False,
    overlap_mark_opacity: str = str(DEFAULT_MARK_OPACITY),
    dpi: str = "150",
    color_mode: str = "RGB",
    icc_mode: str = "Off",
    icc_profile_path: str = "",
    rendering_intent: str = "Perceptual",
    export_format: str = "PDF",
    export_mode: str = "Raster",
    artboard_names: list[str] | None = None,
    use_illustrator_names: bool = False,
) -> list[ArtworkProfile]:
    revision = source_revision(Path(file_path))
    with PDF_OPERATION_LOCK:
        return _create_artwork_profiles_locked(
            file_path,
            revision=revision,
            bleed_on=bleed_on,
            bleed_mm=bleed_mm,
            overlap_mm=overlap_mm,
            overlap_mode=overlap_mode,
            overlap_marks=overlap_marks,
            overlap_mark_opacity=overlap_mark_opacity,
            dpi=dpi,
            color_mode=color_mode,
            icc_mode=icc_mode,
            icc_profile_path=icc_profile_path,
            rendering_intent=rendering_intent,
            export_format=export_format,
            export_mode=export_mode,
            artboard_names=artboard_names,
            use_illustrator_names=use_illustrator_names,
        )


def _create_artwork_profiles_locked(
    file_path: Path,
    *,
    revision: str,
    bleed_on: bool = True,
    bleed_mm: str = "0",
    overlap_mm: str = "0",
    overlap_mode: str = "Shared",
    overlap_marks: bool = False,
    overlap_mark_opacity: str = str(DEFAULT_MARK_OPACITY),
    dpi: str = "150",
    color_mode: str = "RGB",
    icc_mode: str = "Off",
    icc_profile_path: str = "",
    rendering_intent: str = "Perceptual",
    export_format: str = "PDF",
    export_mode: str = "Raster",
    artboard_names: list[str] | None = None,
    use_illustrator_names: bool = False,
) -> list[ArtworkProfile]:
    path = Path(file_path)
    doc = open_pdf_robust(path)
    profiles: list[ArtworkProfile] = []
    try:
        stem = path.stem
        page_count = max(1, int(doc.page_count))
        if artboard_names is None and use_illustrator_names:
            artboard_names = get_illustrator_artboard_names(path)
        if artboard_names and len(artboard_names) >= page_count:
            raw_names = artboard_names[:page_count]
        else:
            raw_names = [stem if page_count == 1 else f"{stem}{idx + 1}" for idx in range(page_count)]
        output_names = make_unique_output_names(
            [sanitize_output_name(name, stem if page_count == 1 else f"{stem}{idx + 1}") for idx, name in enumerate(raw_names)]
        )
        for page_index in range(page_count):
            page = doc.load_page(page_index)
            rect = page.rect
            profile = ArtworkProfile(
                file_path=str(path),
                source_revision=revision,
                output_name=output_names[page_index],
                source_page_index=page_index,
                source_page_count=page_count,
                original_width_mm=pt_to_mm(rect.width),
                original_height_mm=pt_to_mm(rect.height),
                bleed_on=bleed_on,
                bleed_mm=bleed_mm,
                overlap_mm=overlap_mm,
                overlap_mode=overlap_mode,
                overlap_marks=overlap_marks,
                overlap_mark_opacity=overlap_mark_opacity,
                dpi=dpi,
                color_mode=("CMYK" if str(color_mode).upper() == "CMYK" else "RGB"),
                icc_mode=icc_mode,
                icc_profile_path=icc_profile_path,
                rendering_intent=rendering_intent,
                export_format=export_format,
                raster_export_format=export_format,
                export_mode=export_mode,
                vector_fit_mode="stretch",
            )
            profile.apply_export_mode_rules()
            profile.reset_size_to_original()
            profiles.append(profile)
    finally:
        doc.close()
    check_source(path, revision, check_content=False)
    return profiles
