from __future__ import annotations

import json
import math
import os
import tempfile
from collections.abc import Iterable
from dataclasses import asdict, fields
from pathlib import Path

from .color_management import ICC_MODES, RENDERING_INTENTS, normalize_icc_mode
from .concurrency import replace_file
from .crop import check_crop
from .cuts import Cuts
from .layout import panel_width_tokens
from .modes import is_pdf_preserve_mode
from .output_io import FileRevision, OutputPlan, protect_sources
from .profiles import ArtworkProfile, validate_output_name
from .settings import default_app_data_dir

JOB_FILE_VERSION = 4
CUTS_JOB_VERSION = 3
MARKS_JOB_VERSION = 2
LEGACY_JOB_FILE_VERSION = 1
JOB_FILE_EXTENSION = ".artboard-job"
LEGACY_JOB_FILE_EXTENSION = ".artboard-job.json"

_PROFILE_STRING_FIELDS = {
    "source_revision",
    "file_path",
    "output_name",
    "panel_widths",
    "height_mm",
    "bleed_mm",
    "overlap_mm",
    "overlap_mode",
    "overlap_mark_opacity",
    "dpi",
    "color_mode",
    "icc_mode",
    "icc_profile_path",
    "rendering_intent",
    "export_format",
    "raster_export_format",
    "export_mode",
    "vector_fit_mode",
    "output_status",
    "validation_state",
}


def default_recovery_job_path() -> Path:
    return default_app_data_dir() / "session-recovery.artboard-job.json"


def is_job_file_path(path: str | Path) -> bool:
    name = Path(path).name.casefold()
    return name.endswith((JOB_FILE_EXTENSION, LEGACY_JOB_FILE_EXTENSION))


def startup_job_path(arguments: list[str]) -> Path | None:
    """Return the job document passed by Explorer or a command-line launch."""
    for argument in arguments:
        if argument and not argument.startswith("-") and is_job_file_path(argument):
            return Path(argument).expanduser()
    return None


def save_job(
    path: Path,
    profiles: list[ArtworkProfile],
    *,
    pending_sources: Iterable[str | Path] = (),
    output_dir: str | Path | None = None,
    recovery_output_dir: str = "",
    expected_revision: FileRevision | None = None,
) -> None:
    job_path = Path(path)
    if not profiles:
        raise ValueError("The artwork queue is empty.")
    for profile in profiles:
        panel_width_tokens(profile.panel_widths)
    if not is_job_file_path(job_path) or ":" in job_path.name:
        raise ValueError("Save the job as an .artboard-job or .artboard-job.json file.")
    plan = OutputPlan.capture([job_path], cleanup_stale=False)
    if expected_revision is not None and plan.existing != (expected_revision,):
        raise ValueError("The job changed on disk or was removed. Use Save As to save a separate copy.")
    sources = {Path(profile.file_path) for profile in profiles}
    sources.update(map(Path, pending_sources))
    protect_sources([plan], sources)
    # A v1 reader would discard the marks or silently print the previous
    # widths while a panel count is still awaiting Set. Older programs would
    # also print artwork that was cropped away, or a bleed that is switched off.
    version = LEGACY_JOB_FILE_VERSION
    if any(p.crop or not p.bleed_on for p in profiles):
        version = JOB_FILE_VERSION
    elif any(p.cuts for p in profiles):
        version = CUTS_JOB_VERSION
    elif any(p.overlap_marks or p.pending_panel_count is not None for p in profiles):
        version = MARKS_JOB_VERSION
    payload = {
        "version": version,
        "profiles": [asdict(profile) for profile in profiles],
    }
    if output_dir is not None:
        # Omission means a legacy document. An explicit blank asks the operator
        # to choose a destination before printing, even after a restart.
        payload["output_dir"] = str(Path(output_dir).expanduser().absolute()) if output_dir else ""
    if recovery_output_dir.strip():
        payload["recovery_output_dir"] = str(Path(recovery_output_dir).expanduser().absolute())
    job_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f".{job_path.name}.",
            suffix=".tmp",
            dir=job_path.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        # The window waits for a recovery copy when it closes, and the next edit makes another.
        patience = 1 if output_dir is None else 6
        replace_file(temp_path, job_path, patience=patience, check=plan.check_unchanged)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def load_job(path: Path) -> list[ArtworkProfile]:
    """Read just the profiles for callers that manage their own destination."""
    return _load_profiles(_read_payload(path))


def load_job_document(path: Path) -> tuple[list[ArtworkProfile], str | None]:
    """Read a regular job and its destination together, without touching the destination."""
    payload = _read_payload(path)
    profiles = _load_profiles(payload)
    if "output_dir" not in payload:
        if "recovery_output_dir" in payload:
            # A manually imported snapshot cannot redirect a normal job.
            return profiles, None
        return profiles, str(Path(path).absolute().parent)
    folder = payload["output_dir"]
    if (not isinstance(folder, str) or folder != folder.strip()
            or any(ord(char) < 32 for char in folder) or not Path(folder).is_absolute()):
        return profiles, ""
    return profiles, folder


def load_recovery_job(path: Path) -> tuple[list[ArtworkProfile], str]:
    """Only trust absolute destinations from a claimed session snapshot."""
    payload = _read_payload(path)
    folder = payload.get("recovery_output_dir")
    if not isinstance(folder, str) or "\x00" in folder or not Path(folder).is_absolute():
        folder = ""
    return _load_profiles(payload), folder


def _read_payload(path: Path) -> dict:
    job_path = Path(path)
    try:
        payload = json.loads(job_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"Could not read job file: {exc}") from exc
    if (
        not isinstance(payload, dict)
        or type(payload.get("version")) is not int
        or payload["version"] not in (LEGACY_JOB_FILE_VERSION, MARKS_JOB_VERSION, CUTS_JOB_VERSION, JOB_FILE_VERSION)
        or not isinstance(payload.get("profiles"), list)
    ):
        raise ValueError("Unsupported or invalid Artboard Cutter job file.")
    return payload


def _validate_job_modes(profile: ArtworkProfile) -> None:
    """Compatible aliases are allowed. Unknown explicit values must not change a job silently."""
    if profile.export_mode.strip().lower() != "raster" and not is_pdf_preserve_mode(profile.export_mode):
        raise ValueError(f"unsupported export_mode: {profile.export_mode!r}")
    for field, choices in (
        ("color_mode", ("RGB", "CMYK")),
        ("export_format", ("PDF", "JPG", "JPEG", "TIF", "TIFF")),
        ("raster_export_format", ("PDF", "JPG", "JPEG", "TIF", "TIFF")),
        ("icc_mode", (*ICC_MODES, "embed", "assign")),
        ("rendering_intent", RENDERING_INTENTS),
        ("vector_fit_mode", ("stretch", "width", "height")),
    ):
        value = getattr(profile, field).strip().casefold()
        match = next((option for option in choices if option.casefold() == value), None)
        if not match:
            raise ValueError(f"unsupported {field}: {value!r}")
        setattr(profile, field, match)
    profile.icc_mode = normalize_icc_mode(profile.icc_mode)
    overlap = profile.overlap_mode.strip().casefold().replace("-", "_").replace(" ", "_")
    if overlap not in {"left", "left_only", "left_overlap", "shared", "shared_overlap"}:
        raise ValueError(f"unsupported overlap_mode: {profile.overlap_mode!r}")


def _load_profiles(payload: dict) -> list[ArtworkProfile]:
    allowed = {field.name for field in fields(ArtworkProfile)}
    profiles = []
    validated_sources = set()
    for index, item in enumerate(payload["profiles"], 1):
        try:
            if not isinstance(item, dict):
                raise TypeError("profile must be a JSON object")
            values = {key: value for key, value in item.items() if key in allowed}
            position = values.get("canvas_position")
            if position is not None:
                if (not isinstance(position, list) or len(position) != 2
                        or any(type(n) not in (int, float) or not abs(n) <= 1e12 for n in position)):
                    raise ValueError("Invalid canvas position.")
                values["canvas_position"] = tuple(position)
            if values.get("cuts") is not None:
                if payload["version"] < CUTS_JOB_VERSION:
                    raise ValueError("Two-dimensional cuts require a version 3 job.")
                values["cuts"] = Cuts.from_job(values["cuts"])
            values["crop"] = check_crop(values.get("crop"))
            names = values.get("panel_names") or ()
            if not isinstance(names, (list, tuple)) or not all(isinstance(name, str) for name in names):
                raise TypeError("panel_names must be a list of text")
            values["panel_names"] = tuple(validate_output_name(name) for name in names)
            dismissed = values.get("dismissed") or ()
            if not isinstance(dismissed, (list, tuple)) or not all(isinstance(code, str) for code in dismissed):
                raise TypeError("dismissed must be a list of text")
            values["dismissed"] = tuple(dismissed)
            profile = ArtworkProfile(**values)
            for field_name in _PROFILE_STRING_FIELDS:
                if not isinstance(getattr(profile, field_name), str):
                    raise TypeError(f"{field_name} must be text")
            if profile.pending_panel_count is not None and not isinstance(profile.pending_panel_count, str):
                raise TypeError("pending_panel_count must be text or null")
            panel_width_tokens(profile.panel_widths)
            if not profile.file_path.strip():
                raise ValueError("source path is missing")
            if profile.file_path not in validated_sources:
                # Unchecked rows still participate in source and hard-link
                # protection. Distinguish missing artwork from unusable paths
                # before the GUI replaces a working queue.
                source = Path(profile.file_path)
                try:
                    source.resolve().stat()
                except FileNotFoundError:
                    pass
                except (OSError, ValueError, RuntimeError) as exc:
                    raise ValueError(f"invalid source path: {exc}") from exc
                validated_sources.add(profile.file_path)
            if isinstance(profile.source_page_index, bool) or not isinstance(profile.source_page_index, int):
                raise TypeError("source_page_index must be a whole number")
            if isinstance(profile.source_page_count, bool) or not isinstance(profile.source_page_count, int):
                raise TypeError("source_page_count must be a whole number")
            if (
                profile.source_page_index < 0
                or profile.source_page_count < 1
                or profile.source_page_index >= profile.source_page_count
            ):
                raise ValueError("source page values are invalid")
            for field_name in ("selected", "preserve_vectors", "source_changed", "overlap_marks", "bleed_on"):
                if not isinstance(getattr(profile, field_name), bool):
                    raise TypeError(f"{field_name} must be true or false")
            for field_name in ("original_width_mm", "original_height_mm"):
                dimension = getattr(profile, field_name)
                if dimension is not None:
                    if isinstance(dimension, bool) or not isinstance(dimension, (int, float)):
                        raise TypeError(f"{field_name} must be a number or null")
                    dimension = float(dimension)
                    if not math.isfinite(dimension) or dimension <= 0:
                        raise ValueError(f"{field_name} must be a positive finite number")
                    setattr(profile, field_name, dimension)
            if "export_mode" not in values and profile.preserve_vectors:
                profile.export_mode = "PDF Preserve"
            _validate_job_modes(profile)
            profile.apply_export_mode_rules()
            profile.validate_output_name()
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Invalid profile at position {index}: {exc}") from exc
        profiles.append(profile)
    if not profiles:
        raise ValueError("The job file does not contain any artwork profiles.")
    return profiles
