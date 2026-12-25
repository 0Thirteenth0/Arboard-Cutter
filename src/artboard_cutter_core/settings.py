from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .concurrency import open_locked_file, replace_file
from .modes import normalize_export_mode
from .overlap_marks import DEFAULT_MARK_OPACITY

EXPORT_PRESET_FIELDS = (
    "bleed_on",
    "bleed_mm",
    "overlap_mm",
    "overlap_mode",
    "overlap_marks",
    "overlap_mark_opacity",
    "dpi",
    "color_mode",
    "export_format",
    "export_mode",
    "icc_mode",
    "icc_profile_path",
    "rendering_intent",
)
SWITCHES = ("bleed_on", "overlap_marks")
FLAGS = (*SWITCHES, "keep_shape", "glow_effects")

WINDOW_GEOMETRY_PATTERN = re.compile(
    r"([1-9]\d{0,5})x([1-9]\d{0,5})(?:(\+?-\d{1,6}|\+\d{1,6})(\+?-\d{1,6}|\+\d{1,6}))?"
)


def normalize_export_presets(presets) -> dict[str, dict[str, str]]:
    """Keep presets limited to reusable export behavior, never artwork paths or dimensions."""
    if not isinstance(presets, dict):
        return {}
    normalized = {}
    for name, values in presets.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(values, dict):
            continue
        preset = {
            key: str(values[key])
            for key in EXPORT_PRESET_FIELDS
            if key in values and values[key] is not None
        }
        for key in SWITCHES:
            if key in preset:
                preset[key] = str(preset[key].strip().casefold() == "true")
        normalized[name] = preset
    return normalized


@dataclass
class AppSettings:
    last_input_path: str = ""
    last_output_dir: str = ""
    bleed_mm: str = "0"
    overlap_mm: str = "0"
    overlap_mode: str = "Shared"
    dpi: str = "150"
    color_mode: str = "RGB"
    export_format: str = "PDF"
    export_mode: str = "PDF Preserve"
    icc_mode: str = "Off"
    icc_profile_path: str = ""
    rendering_intent: str = "Perceptual"
    recent_files: list[str] | None = None
    recent_output_dirs: list[str] | None = None
    presets: dict[str, dict[str, str]] | None = None
    theme: str = "Soft Blue"
    window_geometry: str = ""
    overlap_marks: bool = False
    overlap_mark_opacity: str = str(DEFAULT_MARK_OPACITY)
    bleed_on: bool = True
    glow_effects: bool = True  # glows breathe, run around artboards and leave trails
    keep_shape: bool = False  # typing one side of an artboard changes the other in proportion


def default_app_data_dir() -> Path:
    override = os.environ.get("ARTBOARD_CUTTER_DATA_DIR")
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "ArtboardCutter"
    return Path.home() / ".artboard_cutter"


def default_settings_path() -> Path:
    return default_app_data_dir() / "settings.json"


def default_log_dir() -> Path:
    return default_app_data_dir() / "logs"


def default_output_dir() -> Path:
    documents = Path.home() / "Documents"
    return (documents if documents.exists() else Path.home()) / "Artboard Cutter Exports"


def load_settings(path: Path | None = None) -> AppSettings:
    try:
        return _read_settings(path or default_settings_path())
    except OSError:
        return AppSettings()


def _read_settings(settings_path: Path) -> AppSettings:
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, RecursionError):
        return AppSettings()
    if not isinstance(data, dict):
        return AppSettings()
    values = {k: v for k, v in data.items() if k in AppSettings.__dataclass_fields__}
    collection_fields = {"recent_files", "recent_output_dirs", "presets"}
    for key in list(values):
        expected_type = bool if key in FLAGS else str
        if key not in collection_fields and not isinstance(values[key], expected_type):
            values.pop(key)
    settings = AppSettings(**values)
    settings.recent_files = (
        [item for item in settings.recent_files if isinstance(item, str) and item.strip()]
        if isinstance(settings.recent_files, list)
        else []
    )
    settings.recent_output_dirs = (
        [item for item in settings.recent_output_dirs if isinstance(item, str) and item.strip()]
        if isinstance(settings.recent_output_dirs, list)
        else []
    )
    settings.presets = normalize_export_presets(settings.presets)
    settings.color_mode = "CMYK" if str(settings.color_mode).upper() == "CMYK" else "RGB"
    settings.export_mode = normalize_export_mode(settings.export_mode)
    if settings.window_geometry and not WINDOW_GEOMETRY_PATTERN.fullmatch(settings.window_geometry):
        settings.window_geometry = ""
    return settings


def save_settings(
    settings: AppSettings,
    path: Path | None = None,
    *,
    previous_presets: dict[str, dict[str, str]] | None = None,
) -> None:
    settings_path = path or default_settings_path()
    settings.export_mode = normalize_export_mode(settings.export_mode)
    settings.presets = normalize_export_presets(settings.presets)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    # A stable lock file covers the complete read/merge/replace operation.
    # Locking settings.json itself would lose the lock when it is replaced.
    with open_locked_file(settings_path.with_name(settings_path.name + ".lock"), blocking=True):
        if previous_presets is not None:
            # Propagate read failures so an inaccessible file cannot be
            # mistaken for a new installation with no presets.
            latest = _read_settings(settings_path).presets or {}
            for name in previous_presets.keys() | settings.presets.keys():
                before = previous_presets.get(name)
                edited = settings.presets.get(name)
                if before == edited:
                    continue
                if latest.get(name) not in (before, edited):
                    raise ValueError(f"Another window changed preset '{name}'. Review it before editing again.")
                if edited is None:
                    latest.pop(name, None)
                else:
                    latest[name] = edited
            settings.presets = latest
        _write_settings(settings, settings_path)


def _write_settings(settings: AppSettings, settings_path: Path) -> None:
    payload = json.dumps(asdict(settings), indent=2)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f".{settings_path.name}.",
            suffix=".tmp",
            dir=settings_path.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        replace_file(temp_path, settings_path, patience=0.3)  # the window waits for it
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
