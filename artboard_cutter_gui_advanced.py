#!/usr/bin/env python3
import logging
import math
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import traceback
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from itertools import pairwise
from pathlib import Path
from time import monotonic
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import NamedTuple

import pymupdf as fitz

# Optional drag-and-drop support
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    BaseTk = TkinterDnD.Tk
    DND_AVAILABLE = True
except ImportError:
    BaseTk = tk.Tk
    DND_AVAILABLE = False
    DND_FILES = None

from src.artboard_cutter_core.color_management import (
    ICC_MODES,
    RENDERING_INTENTS,
    read_output_profile,
)
from src.artboard_cutter_core.concurrency import PDF_OPERATION_LOCK
from src.artboard_cutter_core.errors import ExportCancelled, error_message
from src.artboard_cutter_core.export import ExportOptions
from src.artboard_cutter_core.export import process_file as core_process_file
from src.artboard_cutter_core.illustrator_integration import (
    get_illustrator_artboard_names,
)
from src.artboard_cutter_core.jobs import (
    default_recovery_job_path,
    load_job,
    load_recovery_job,
    save_job,
    startup_job_path,
)
from src.artboard_cutter_core.layout import (
    MAX_PANELS,
    PanelWidthText,
    artwork_scale,
    compute_preview_page_height,
    format_panel_label,
    format_panel_widths,
)
from src.artboard_cutter_core.layout import (
    add_evenly_distributed_panel as core_add_evenly_distributed_panel,
)
from src.artboard_cutter_core.layout import (
    compute_panel_layout as core_compute_panel_layout,
)
from src.artboard_cutter_core.layout import (
    parse_widths_list as core_parse_widths_list,
)
from src.artboard_cutter_core.layout import (
    redistribute_panel_widths as core_redistribute_panel_widths,
)
from src.artboard_cutter_core.layout import (
    resize_adjacent_panel_widths as core_resize_adjacent_panel_widths,
)
from src.artboard_cutter_core.logging_config import get_logger
from src.artboard_cutter_core.lossless_png import inspect_lossless_png
from src.artboard_cutter_core.lossless_tiff_pdf import (
    export_lossless_tiff_pdf,
    inspect_lossless_tiff,
)
from src.artboard_cutter_core.modes import (
    PDF_PRESERVE_EXPORT_MODE,
)
from src.artboard_cutter_core.modes import (
    is_pdf_preserve_mode as core_is_pdf_preserve_mode,
)
from src.artboard_cutter_core.modes import (
    normalize_export_mode as core_normalize_export_mode,
)
from src.artboard_cutter_core.output_io import (
    OutputPlan,
    build_output_paths,
    find_duplicate_paths,
    protect_sources,
)
from src.artboard_cutter_core.overlap_marks import (
    DEFAULT_MARK_OPACITY,
    mark_length_mm,
    mark_strokes,
    panel_marks,
    parse_mark_opacity,
    raster_mark_ranges,
)
from src.artboard_cutter_core.pdf_io import checked_png_page
from src.artboard_cutter_core.pdf_io import force_page_boxes as core_force_page_boxes
from src.artboard_cutter_core.pdf_io import open_pdf_robust as core_open_pdf_robust
from src.artboard_cutter_core.preflight import (
    combined_disk_space_warning,
    estimate_export_job,
    format_bytes,
)
from src.artboard_cutter_core.profiles import (
    ArtworkProfile,
    make_unique_output_names,
    sanitize_output_name,
)
from src.artboard_cutter_core.profiles import (
    create_artwork_profiles as core_create_artwork_profiles,
)
from src.artboard_cutter_core.profiles import (
    validate_output_name as core_validate_output_name,
)
from src.artboard_cutter_core.raster_export import (
    choose_safe_raster_dpi,
    render_dimensions,
)
from src.artboard_cutter_core.raster_export import (
    export_artboards_streaming_from_src as core_export_raster,
)
from src.artboard_cutter_core.raster_images import PIL_AVAILABLE, Image, pixmap_to_pil
from src.artboard_cutter_core.recovery import (
    RecoveryWriter,
    SnapshotLock,
    is_snapshot_path,
    new_snapshot_path,
    snapshot_candidates,
)
from src.artboard_cutter_core.settings import (
    AppSettings,
    default_log_dir,
    default_output_dir,
    load_settings,
    save_settings,
)
from src.artboard_cutter_core.source_state import (
    PreviewRequest,
    SourcePage,
    check_source,
    inspect_sources,
    source_stamp,
)
from src.artboard_cutter_core.studio_style import style_studio
from src.artboard_cutter_core.studio_window import (
    client_animation_enabled,
    window_placement,
    work_areas,
)
from src.artboard_cutter_core.themes import THEME_NAMES, get_theme, normalize_theme_name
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
    preview_render_scale,
)
from src.artboard_cutter_core.units import (
    pt_to_mm as core_pt_to_mm,
)
from src.artboard_cutter_core.validation import (
    finite_target_size,
    validate_export_values,
)
from src.artboard_cutter_core.vector_export import (
    export_artboards_vector_uniform as core_export_vector,
)
from src.artboard_cutter_core.vector_export import print_pixmap, printable_page
from src.artboard_cutter_core.version import APP_VERSION
from src.artboard_cutter_core.workflow import PendingExportJob, ProfileExportValues

# Optional: ImageTk for drawing preview images on Canvas
try:
    from PIL import ImageColor, ImageTk  # type: ignore
    IMAGE_TK_AVAILABLE = True
except ImportError:
    IMAGE_TK_AVAILABLE = False

_logger = logging.getLogger("artboard_cutter.gui")


# ---------------------- Units & helpers ----------------------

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

def resource_path(relative_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative_path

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


# ---------------------- THEME ----------------------
def apply_theme(root: tk.Tk, style: ttk.Style, theme_name: str):
    theme = get_theme(theme_name)
    C = theme.colors
    root._theme_tokens = C
    # base window + text
    root.configure(bg=C["app_bg"])
    root.option_clear()
    style.theme_use("clam")

    style_studio(root, style, C)

    # Patch Text widgets (manually)
    for child in root.winfo_children():
        _patch_text_colors(child, C, root)
    if hasattr(root, "_side_scroll_canvas"):
        root._side_scroll_canvas.configure(bg=C["card_bg"])
    if hasattr(root, "preview_canvas"):
        root.preview_canvas.configure(bg=C["canvas_bg"])

def _patch_text_colors(widget, C, root):
    if isinstance(widget, tk.Menu):
        widget.configure(
            background=C["input_bg"], foreground=C["text_primary"],
            activebackground=C["selection_bg"], activeforeground=C["selection_fg"],
        )
    if isinstance(widget, ttk.Combobox):
        # Tk caches the popup after first use. The option database covers
        # new lists, but the cached Tcl list is not a Python child widget.
        popup = f"{widget}.popdown.f.l"
        if root.tk.call("winfo", "exists", popup):
            root.tk.call(
                popup, "configure", "-background", C["input_bg"], "-foreground", C["text_primary"],
                "-selectbackground", C["selection_bg"], "-selectforeground", C["selection_fg"],
            )
    if isinstance(widget, tk.Text):
        widget.configure(
            bg=C["input_bg"],
            fg=C["text_primary"],
            insertbackground=C["text_primary"],
            selectbackground=C["selection_bg"],
            selectforeground=C["selection_fg"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=C["card_border"],
            highlightcolor=C["accent"],
        )
    # Patch Canvas background to match theme panel
    if isinstance(widget, tk.Canvas):
        widget.configure(bg=C.get("canvas_bg", C["card_bg"]))
    for ch in widget.winfo_children():
        _patch_text_colors(ch, C, root)


class _NameEdit(NamedTuple):
    iid: str
    editor: ttk.Entry
    commit: Callable[[], str]


class PreflightCancelled(Exception):
    """Raised when the operator deliberately stops before export begins."""


# ---------------------- GUI ----------------------
class App(BaseTk):
    def __init__(self, startup_job: Path | None = None):
        super().__init__()
        self.title("Artboard Cutter")
        icon_path = resource_path("assets/artboard_cutter.ico")
        if icon_path.exists():
            try:
                self.iconbitmap(str(icon_path))
            except tk.TclError as exc:
                _logger.warning("Cannot load window icon %s: %s", icon_path, exc)
        self._settings = load_settings()
        self._ui_scale = max(1.0, float(self.tk.call("tk", "scaling")) * 0.75)
        minimum, placement = window_placement(self._settings.window_geometry, work_areas(self), self._ui_scale)
        self.minsize(*minimum)
        self.geometry(placement)
        self._side_scroll_after = None
        self._side_scroll_target = 0
        self._studio_size = None
        self._layout_after = None
        self._layout_size = None
        self._pending_size = None

        self._style = ttk.Style(self)
        self.theme_var = tk.StringVar(value=normalize_theme_name(self._settings.theme))
        self.dark_mode = tk.BooleanVar(value=get_theme(self.theme_var.get()).is_dark)
        apply_theme(self, self._style, self.theme_var.get())
        self.theme_var.trace_add("write", self._on_theme_changed)

        # state for aspect ratio sync
        self._src_w_mm = None
        self._src_h_mm = None
        self._src_ar = None
        self._syncing = False
        self._profiles = {}
        self._file_groups = {}
        self._active_iid = None
        self._loading_profile = False
        self._export_events = queue.Queue()
        self._export_thread = None
        self._export_cancel_event = threading.Event()
        self._export_running = False
        self._close_after_export = False
        self._destroyed = False
        self._settings_enabled = False
        self._pending_import_paths = set()
        self._import_tasks = deque()
        self._active_import = None
        self._save_job_after_imports = False
        self._deferred_imports = []
        self._name_generation = 0
        self._name_requests: dict[str, dict[str, str]] = {}
        self._active_output_plans = {}
        self._import_generation = 0
        self._preview_request = None
        self._deferred_preview = None
        self._recovery_save_after_id = None
        self._poll_after_id = None
        self._recovery_offer_after_id = None
        self._startup_job_after_id = None
        self._startup_job_path = Path(startup_job) if startup_job is not None else None
        self._legacy_recovery_path = default_recovery_job_path()
        self._recovery_path = new_snapshot_path(self._legacy_recovery_path)
        self._recovery_lock = None
        self._recovery_writer = RecoveryWriter(lambda text, events=self._export_events: events.put(("log", text)))
        self._build_modern_ui()
        self._poll_after_id = self.after(50, self._poll_export_events)
        if self._startup_job_path is not None:
            self._startup_job_after_id = self.after(100, self._load_startup_job)
        else:
            self._recovery_offer_after_id = self.after(400, self._offer_session_recovery)

    def report_callback_exception(self, exc_type, exc, tb):
        """The standalone Windows application has no console for Tk tracebacks."""
        _logger.error("Tk callback failed", exc_info=(exc_type, exc, tb))
        if hasattr(self, "log"):
            try:
                self.log_print(f"[ERROR] {error_message(exc)}")
            except tk.TclError:
                _logger.debug("Activity log is unavailable during shutdown", exc_info=True)

    def _cancel_timer(self, after_id):
        try:
            self.after_cancel(after_id)
        except tk.TclError:
            # A timer may have expired while the window was closing.
            _logger.debug("Tk timer %s already expired", after_id, exc_info=True)

    def destroy(self):
        self._destroyed = True
        for attribute in (
            "_side_scroll_after",
            "_layout_after",
            "_poll_after_id",
            "_recovery_offer_after_id",
            "_recovery_save_after_id",
            "_startup_job_after_id",
            "_preview_frame_after_id",
            "_preview_settle_after_id",
        ):
            after_id = getattr(self, attribute, None)
            if after_id is not None:
                self._cancel_timer(after_id)
                setattr(self, attribute, None)
        self._recovery_writer.flush()
        if self._recovery_lock is not None:
            self._recovery_lock.close()
            self._recovery_lock = None
        super().destroy()


    def _icon(self, name: str):
        return getattr(self, "_icons", {}).get(name)

    def _button(self, parent, text: str, command, icon: str | None = None, style: str = "TButton", **kwargs):
        image = self._icon(icon) if icon else None
        if image is not None:
            kwargs.setdefault("compound", "left")
            kwargs.setdefault("image", image)
        return ttk.Button(parent, text=text, command=command, style=style, **kwargs)

    # ---------- Settings persistence ----------
    def _selected_or_recent_file_path(self) -> str:
        sel = self.files_tree.selection()
        if sel:
            profile = self._profiles.get(sel[-1])
            if profile:
                return profile.file_path
        children = self.files_tree.get_children("")
        if children:
            leaf = self._first_profile_iid(children[-1]) or children[-1]
            profile = self._profiles.get(leaf)
            if profile:
                return profile.file_path
        return self._settings.last_input_path

    def _collect_settings(self) -> AppSettings:
        self._save_selected_profile_settings()
        recent_files = list(dict.fromkeys(
            [profile.file_path for profile in self._profiles.values()] + (self._settings.recent_files or [])
        ))[:10]
        recent_output_dirs = list(dict.fromkeys(
            [self.outdir_var.get()] + (self._settings.recent_output_dirs or [])
        ))[:10]
        return AppSettings(
            last_input_path=self._selected_or_recent_file_path(),
            last_output_dir=self.outdir_var.get(),
            bleed_mm=self.bleed_var.get(),
            overlap_mm=self.overlap_var.get(),
            overlap_mode=self.overlap_mode_var.get(),
            overlap_marks=self.overlap_marks_var.get(),
            overlap_mark_opacity=self.overlap_mark_opacity_var.get(),
            dpi=self.dpi_var.get(),
            color_mode=self.color_mode_var.get(),
            export_format=self.format_var.get(),
            export_mode=self.export_mode_var.get(),
            icc_mode=self.icc_mode_var.get(),
            icc_profile_path=self.icc_profile_var.get(),
            rendering_intent=self.rendering_intent_var.get(),
            recent_files=recent_files,
            recent_output_dirs=recent_output_dirs,
            presets=self._settings.presets or {},
            theme=self.theme_var.get(),
            window_geometry=self.geometry(),
        )

    def _save_settings(self, *, presets=None):
        settings = self._collect_settings()
        if presets is not None:
            settings.presets = presets
        try:
            save_settings(settings, previous_presets=self._settings.presets or {})
        except (OSError, ValueError) as e:
            _logger.warning("Cannot save settings: %s", e)
            if hasattr(self, "log"):
                self.log_print(f"[WARN] Could not save settings: {e}")
            if presets is not None:
                self._settings.presets = load_settings().presets
                self._refresh_preset_choices()
                messagebox.showwarning("Preset was not saved", str(e))
            return False
        self._settings = settings
        self._refresh_preset_choices()
        return True

    def _schedule_recovery_save(self):
        if not hasattr(self, "_recovery_path"):
            return
        if self._recovery_save_after_id is not None:
            self._cancel_timer(self._recovery_save_after_id)
        self._recovery_save_after_id = self.after(500, self._write_recovery_session, True)

    def _write_recovery_session(self, background=False, *, pending_iids=()) -> str | None:
        """Return a failure reason if the immediate checkpoint could not be saved."""
        if self._recovery_save_after_id is not None:
            self._cancel_timer(self._recovery_save_after_id)
            self._recovery_save_after_id = None
        try:
            if self._profiles:
                if self._recovery_lock is None:
                    self._recovery_lock = SnapshotLock(self._recovery_path)
                # The worker never touches mutable Tk state or live profiles.
                snapshot = [
                    replace(p, output_status="Pending") if iid in pending_iids else replace(p)
                    for iid, p in self._profiles.items()
                ]
                write = partial(
                    save_job, self._recovery_path, snapshot,
                    pending_sources=tuple(self._pending_import_paths),
                    recovery_output_dir=self.outdir_var.get(),
                )
            elif self._recovery_lock is not None:
                write = partial(self._recovery_path.unlink, missing_ok=True)
            else:
                return
            if background:
                self._recovery_writer.submit(write)
            else:
                self._recovery_writer.flush()
                write()
        except (OSError, ValueError, RuntimeError) as exc:
            _logger.warning("Cannot write recovery file %s: %s", self._recovery_path, exc)
            if hasattr(self, "log"):
                self.log_print(f"[WARN] Could not save session recovery: {exc}")
            return error_message(exc)
        return None

    def _offer_session_recovery(self, startup_job=None) -> bool:
        self._recovery_offer_after_id = None
        if self._profiles or self._pending_import_paths or self._export_running or self._recovery_lock is not None:
            return False
        for path in snapshot_candidates(self._legacy_recovery_path):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                lock = SnapshotLock(path)
            except OSError:
                continue  # Another window still owns it, or it cannot be locked.
            try:
                profiles, folder = load_recovery_job(path)
                question = (
                    f"Restore {len(profiles)} item(s) from the interrupted queue starting with "
                    f"{profiles[0].source_file_name}?"
                )
                if folder:
                    question += f"\n\nOutput folder: {folder}"
                else:
                    question += "\n\nNo output folder was saved. Choose one before resuming."
                if startup_job:
                    question += f"\n\nChoose No to open {startup_job.name} and keep this recovery for later."
                else:
                    question += "\n\nChoose No to discard this recovery."
                if not messagebox.askyesno("Recover previous session?", question):
                    if startup_job:
                        return False
                    path.unlink(missing_ok=True)
                    continue
                self._recovery_path = path
                self._recovery_lock = lock
            except (ValueError, OSError) as exc:
                self.log_print(f"[WARN] Could not restore {path.name}: {exc}")
                continue
            finally:
                if self._recovery_lock is not lock:
                    lock.close()
            self.outdir_var.set(folder)
            self._restore_recovered_profiles(profiles)
            return True
        return False

    def _restore_recovered_profiles(self, profiles):
        # Older snapshots recorded the active job but left later rows Ready.
        legacy_batch = any(p.output_status == "Processing" for p in profiles)
        for profile in profiles:
            if profile.output_status in {"Processing", "Pending"} or (
                legacy_batch and profile.selected and profile.output_status == "Ready"
            ):
                profile.output_status = "Interrupted"
        self._insert_saved_profiles(profiles)
        self.status_var.set("Recovered the previous queue. Use Retry / Resume for interrupted jobs.")

    def _insert_saved_profiles(self, profiles):
        grouped = {}
        for profile in profiles:
            grouped.setdefault(profile.file_path, []).append(profile)
        for source_path, source_profiles in grouped.items():
            if not Path(source_path).is_file():
                for profile in source_profiles:
                    profile.output_status, profile.validation_state = "Source missing", "error"
            self._insert_imported_profiles(source_path, source_profiles, None, {})

    def _close_cleanly(self):
        self._save_settings()
        self._recovery_writer.flush()
        try:
            self._recovery_path.unlink(missing_ok=True)
        except OSError as exc:
            _logger.warning("Recovery file remains at %s: %s", self._recovery_path, exc)
            messagebox.showwarning(
                "Recovery file retained",
                f"Could not remove {self._recovery_path.name}. This queue may appear again on startup.\n\n{exc}",
            )
        self.destroy()

    def _close_with_recovery(self):
        """Checkpoint the final worker states before releasing the window's lock."""
        self._close_after_export = False
        failure = self._write_recovery_session()
        if failure:
            messagebox.showwarning(
                "Could not save the interrupted queue",
                f"{failure}\n\nThe window will stay open. Save the job before closing.",
            )
            return
        self._save_settings()
        self.destroy()

    def _on_close(self):
        if self._export_running:
            if messagebox.askyesno(
                "Export in progress",
                "Cancel the export and close safely? You can recover the queue on the next launch.",
            ):
                # Tk dispatches worker completion events during a modal prompt.
                if self._export_running:
                    self._close_after_export = True
                    self.on_cancel_export()
                else:
                    self._close_with_recovery()
            return
        self._close_cleanly()

    def _build_modern_ui(self):
        self._studio = ttk.Frame(self, style="Root.TFrame")
        self._studio.place(relwidth=1, relheight=1)
        self._studio.columnconfigure(0, weight=1)
        self._studio.rowconfigure(1, weight=1)
        self._studio.grid_propagate(False)
        self.bind("<Configure>", self._queue_window_layout, add="+")
        self._queue_controls = []
        self._settings_widgets = []
        self._build_toolbar()

        work = ttk.Frame(self._studio, style="Root.TFrame")
        work.grid(row=1, column=0, sticky="nsew", padx=12)
        work.columnconfigure(0, weight=1)
        work.rowconfigure(0, weight=1)
        work.grid_propagate(False)
        self._build_preview(work)
        self._build_drawer(work)
        self._build_inspector(work)
        self._build_export_bar()
        work.bind("<Configure>", self._resize_studio)
        self._register_file_drop_targets(self.preview_canvas, self._queue_frame, self.files_tree, self.queue_empty_label)
        self.bind("<Control-o>", lambda _event: self.add_files_button.invoke())
        self.bind("<Control-s>", lambda _event: self.save_job_button.invoke())
        self.bind("<Control-Return>", lambda _event: self.start_export_button.invoke())
        self.bind("<Control-0>", lambda _event: self._preview_fit())
        _patch_text_colors(self, self._theme_tokens, self)
        self._side_scroll_canvas.configure(bg=self._theme_tokens["card_bg"])
        self._disable_combobox_wheel_changes()

        self.widths_var.trace_add("write", self._on_widths_changed)
        self.panel_count_var.trace_add("write", self._on_panel_count_changed)
        self.height_var.trace_add("write", self._on_height_changed)
        self.bleed_var.trace_add("write", self._on_profile_setting_changed)
        self.overlap_var.trace_add("write", self._on_profile_setting_changed)
        self.overlap_mode_var.trace_add("write", self._on_profile_setting_changed)
        self.overlap_marks_var.trace_add("write", self._on_profile_setting_changed)
        self.overlap_mark_opacity_var.trace_add("write", self._on_profile_setting_changed)
        self.dpi_var.trace_add("write", self._on_profile_setting_changed)
        self.color_mode_var.trace_add("write", self._on_profile_setting_changed)
        self.icc_mode_var.trace_add("write", self._on_profile_setting_changed)
        self.icc_profile_var.trace_add("write", self._on_profile_setting_changed)
        self.rendering_intent_var.trace_add("write", self._on_profile_setting_changed)
        self.export_mode_var.trace_add("write", self._on_export_mode_changed)
        self.format_var.trace_add("write", self._on_profile_setting_changed)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_settings_enabled(False)
        self._render_preview_empty("No artwork loaded", "Add files to the queue to see preview.")


    def _build_toolbar(self):
        bar = ttk.Frame(self._studio, style="Root.TFrame")
        bar.grid(row=0, column=0, sticky="ew", padx=14, pady=5)
        if IMAGE_TK_AVAILABLE:
            try:
                with Image.open(resource_path("assets/artboard_cutter.ico")) as logo:
                    size = round(28 * self._ui_scale)
                    self._logo = ImageTk.PhotoImage(logo.resize((size, size), Image.Resampling.LANCZOS), master=self)
                ttk.Label(bar, image=self._logo, style="Root.TLabel").pack(side="left", padx=(0, 7))
            except (OSError, tk.TclError) as exc:
                _logger.warning("Cannot load toolbar logo: %s", exc)
        title = ttk.Label(bar, text="Artboard Cutter", style="Title.TLabel")
        title.pack(side="left", padx=(0, 12))
        self.add_files_button = self._button(bar, "Add files", self.on_add_files, icon="add_files", style="Tool.TButton")
        self.save_job_button = self._button(bar, "Save job", self.on_save_job, icon="save", style="Tool.TButton")
        load = self._button(bar, "Load job", self.on_load_job, icon="load", style="Tool.TButton")
        for button in (self.add_files_button, load, self.save_job_button):
            self._queue_controls.append(button)
            button.pack(side="left", padx=(0, 6))
        self._button(bar, "About", self.on_about, style="Tool.TButton").pack(side="right")
        self.theme_combo = ttk.Combobox(bar, textvariable=self.theme_var, values=THEME_NAMES, state="readonly", width=16)
        self.theme_combo.pack(side="right", padx=8)
        self._bind_combobox_clear_selection(self.theme_combo)
        theme_label = ttk.Label(bar, text="Theme", style="RootMuted.TLabel")
        theme_label.pack(side="right")

        def fit_toolbar(event):
            available = event.width - sum(w.winfo_reqwidth() for w in bar.winfo_children())
            # Leave room for button and logo padding. The title also appears
            # in the native frame, so it can give way to interactive controls.
            show_title = available + theme_label.winfo_reqwidth() >= 62
            if not show_title and title.winfo_manager():
                title.pack_forget()
            elif show_title and not title.winfo_manager():
                title.pack(side="left", padx=(0, 12), before=self.add_files_button)
            if available < 62 and theme_label.winfo_manager():
                theme_label.pack_forget()
            elif available >= 62 and not theme_label.winfo_manager():
                theme_label.pack(side="right")

        bar.bind("<Configure>", fit_toolbar)

    def _queue_window_layout(self, event):
        # Windows sends a stream of intermediate sizes during a border
        # drag. Keep the last complete layout until the burst settles.
        if event.widget is not self or self._destroyed:
            return
        size = event.width, event.height
        if size == self._pending_size or min(size) <= 1:
            return
        self._pending_size = size
        if self._layout_after is not None:
            self._cancel_timer(self._layout_after)
            self._layout_after = None
        if self._layout_size == size:
            return
        # Map, maximize, restore and snap should respond immediately.
        if self._layout_size is None or any(
            abs(a - b) > 100 * self._ui_scale for a, b in zip(size, self._layout_size)
        ):
            self._apply_window_layout()
        else:
            self._layout_after = self.after(55, self._apply_window_layout)

    def _apply_window_layout(self):
        self._layout_after = None
        width, height = self._layout_size = self._pending_size
        self._studio.place(relwidth=0, relheight=0, width=width, height=height)

    def _resize_studio(self, event):
        # Only negotiate a new grid size when a dimension really changed.
        inspector = round(min(396 * self._ui_scale, max(316 * self._ui_scale, event.width * 0.32)))
        drawer = round(min(158 * self._ui_scale, max(96 * self._ui_scale, event.height * 0.224)))
        if self._studio_size is None or self._studio_size[0] != inspector:
            event.widget.columnconfigure(1, minsize=inspector + 10)
        if self._studio_size is None or self._studio_size[1] != drawer:
            # Capture visibility before Tk removes rows during a shrink.
            iid = self._active_iid
            self._queue_anchor = None
            if (
                drawer < self._drawer.winfo_height() and iid
                and self.files_tree.exists(iid) and self.files_tree.bbox(iid)
            ):
                self._queue_anchor = iid
            self._drawer.configure(height=drawer)
        self._studio_size = inspector, drawer
        # Keep one full queue row when open. At high DPI a short desktop
        # can otherwise leave no canvas between the header and the queue.
        self._preview_space = event.height - self._queue_tab.winfo_reqheight() - 7 - drawer
        compact = self._preview_space - self._preview_chrome_height() < 88 * self._ui_scale
        if compact and not self._compact_workspace and self._drawer.winfo_manager():
            self._show_drawer(None, automatic=True)
        elif not compact and self._drawer_auto_hidden:
            self._show_drawer(self._drawer_tab)
        else:
            self._fit_preview_chrome()
        self._compact_workspace = compact

    def _preview_chrome_height(self):
        return self._preview_tools.winfo_reqheight() + self._preview_summary.winfo_reqheight() + 16

    def _fit_preview_chrome(self):
        # When explicitly opening the drawer on a very short display, give
        # up the summary and then the toolbar before obscuring the artwork.
        open_drawer = bool(self._drawer.winfo_manager())
        room = self._preview_space - 64 * self._ui_scale
        for widget, needed in (
            (self._preview_summary, self._preview_chrome_height()),
            (self._preview_tools, self._preview_tools.winfo_reqheight() + 8),
        ):
            show = not open_drawer or room >= needed
            if show and not widget.winfo_manager():
                widget.grid()
            elif not show and widget.winfo_manager():
                widget.grid_remove()

    def _build_preview(self, work):
        panel = ttk.Frame(work, style="Card.TFrame")
        panel.grid(row=0, column=0, sticky="nsew")
        panel.grid_propagate(False)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        self._preview_tools = tools = ttk.Frame(panel, style="CardBody.TFrame")
        tools.grid(row=0, column=0, sticky="ew", padx=10, pady=4)
        self.artwork_title = tk.StringVar(value="Live preview")
        self.preview_var = tk.StringVar(value="Target: -")
        self._zoom_label = tk.StringVar(value="100%")
        self._button(tools, "Fit", self._preview_fit, icon="fit", style="Tool.TButton").pack(side="right", padx=(6, 0))
        self._button(tools, "+", lambda: self._preview_zoom_by(1.2), style="Tool.TButton", width=2).pack(side="right")
        ttk.Label(tools, textvariable=self._zoom_label, anchor="center", width=7).pack(side="right")
        self._button(tools, "−", lambda: self._preview_zoom_by(1 / 1.2), style="Tool.TButton", width=2).pack(side="right")
        ttk.Label(tools, textvariable=self.artwork_title, style="Section.TLabel", width=1).pack(
            side="left", fill="x", expand=True, padx=(3, 6)
        )
        self.preview_canvas = tk.Canvas(panel, highlightthickness=0, width=1, height=1)
        self.preview_canvas.grid(row=1, column=0, sticky="nsew")
        self._summary = tk.StringVar()
        summary = ttk.Label(panel, textvariable=self._summary, style="Muted.TLabel", anchor="w", width=1)
        self._preview_summary = summary
        summary.grid(row=2, column=0, sticky="ew", padx=12, pady=4)
        self._preview_frame_after_id = self._preview_settle_after_id = None
        self.preview_canvas.bind("<Configure>", self._queue_preview_frame)
        self.preview_canvas.bind("<ButtonPress-1>", self._preview_left_press)
        self.preview_canvas.bind("<B1-Motion>", self._preview_left_drag)
        self.preview_canvas.bind("<ButtonRelease-1>", self._preview_left_release)
        self.preview_canvas.bind("<Motion>", self._preview_motion)
        self.preview_canvas.bind("<Leave>", self._preview_leave)
        self.preview_canvas.bind("<ButtonPress-2>", self._preview_pan_start)
        self.preview_canvas.bind("<B2-Motion>", self._preview_pan_move)
        self.preview_canvas.bind("<ButtonRelease-2>", self._preview_pan_release)
        self.preview_canvas.bind("<MouseWheel>", self._preview_mousewheel)
        self._bg_preview_im = None
        self._bg_preview_tk = None
        self._preview_zoom = 1.0
        self._preview_pan = [0.0, 0.0]
        self._preview_drag = None
        self._preview_edge_drag = None
        self._hover_seam = None
        self._preview_view = None
        self._preview_edge_targets = []


    def _build_drawer(self, work):
        self._preview_space = math.inf
        self._compact_workspace = False
        self._name_editor = None
        self._queue_anchor = None
        tabs = ttk.Frame(work, style="Root.TFrame")
        tabs.grid(row=1, column=0, sticky="ew", pady=(4, 3))
        self.queue_summary = tk.StringVar(value="0 of 0 checked")
        self._queue_tab = self._button(tabs, "Queue", lambda: self._show_drawer("queue"), icon="queue", style="Tab.TButton")
        self._log_tab = self._button(tabs, "Activity log", lambda: self._show_drawer("log"), icon="log", style="Tab.TButton")
        self._queue_tab.pack(side="left")
        self._log_tab.pack(side="left", padx=5)
        self._drawer_toggle = self._button(tabs, "Hide", self._toggle_drawer, style="Compact.TButton")
        self._drawer_toggle.pack(side="right")
        ttk.Label(tabs, textvariable=self.queue_summary, style="RootMuted.TLabel").pack(side="left", padx=4)

        def fit_tabs(event):
            label = "Log" if event.width < 240 * self._ui_scale else "Activity log"
            if label != self._log_tab.cget("text"):
                self._log_tab.configure(text=label)

        tabs.bind("<Configure>", fit_tabs)
        self._drawer = ttk.Frame(work, style="Card.TFrame", height=155)
        self._drawer.grid(row=2, column=0, sticky="ew")
        self._drawer.grid_propagate(False)
        self._drawer.columnconfigure(0, weight=1)
        self._drawer.rowconfigure(0, weight=1)
        self._queue_frame = files_frame = ttk.Frame(self._drawer, style="CardBody.TFrame")
        files_frame.grid(row=0, column=0, sticky="nsew")
        queue_columns = ("select", "original_size", "current_size", "status", "actions", "path")
        self.files_tree = ttk.Treeview(files_frame, columns=queue_columns, show="tree headings", selectmode="extended", height=2)
        headings = {
            "select": "Select",
            "name": "File Name",
            "original_size": "Original Size",
            "current_size": "Current Size",
            "status": "Output Status",
            "actions": "Actions",
            "path": "Path",
        }
        widths = {
            "select": 52,
            "name": 160,
            "original_size": 112,
            "current_size": 134,
            "status": 100,
            "actions": 90,
            "path": 0,
        }
        self.files_tree.heading("#0", text=headings["name"])
        self.files_tree.column("#0", width=widths["name"], minwidth=105, anchor="w", stretch=True)
        for col in queue_columns:
            self.files_tree.heading(col, text=headings[col])
            size = round(widths[col] * self._ui_scale)
            self.files_tree.column(col, width=size, minwidth=size, anchor="center" if col in ("select", "actions") else "w", stretch=False)
        self._queue_widths = {col: self.files_tree.column(col, "width") for col in ("select", "status", "actions")}
        self._queue_column_layout = None
        self.files_tree.grid(row=0, column=0, sticky="nsew")
        files_frame.rowconfigure(0, weight=1)
        files_frame.columnconfigure(0, weight=1)
        sb = ttk.Scrollbar(files_frame, orient="vertical", command=self.files_tree.yview)

        def scroll_vertical(first, last):
            sb.set(first, last)
            self._position_name_editor()

        self.files_tree.configure(yscrollcommand=scroll_vertical)
        sb.grid(row=0, column=1, sticky="ns")

        scroll_x = ttk.Scrollbar(files_frame, orient="horizontal", command=self.files_tree.xview)
        scroll_x.grid(row=1, column=0, sticky="ew")

        def scroll_queue(first, last):
            scroll_x.set(first, last)
            self._position_name_editor()
            if float(first) <= 0 and float(last) >= 1:
                scroll_x.grid_remove()
            else:
                scroll_x.grid()

        self.files_tree.configure(xscrollcommand=scroll_queue)
        self.queue_empty_label = ttk.Label(
            files_frame, text="Add artwork to create your queue", style="Empty.TLabel", anchor="center",
        )
        buttons = ttk.Frame(files_frame, style="CardBody.TFrame")
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", padx=4, pady=3)
        commands = (
            ("Check all", self.on_check_all), ("None", self.on_uncheck_all),
            ("Check selected", self.on_check_selected), ("Remove", self.on_remove_selected),
            ("Clear", self.on_clear),
        )
        toolbar = []
        for label, action in commands:
            button = self._button(buttons, label, action, style="Compact.TButton")
            button.pack(side="left", padx=2)
            toolbar.append(button)
            self._queue_controls.append(button)
        self._queue_more = more = ttk.Menubutton(buttons, text="More", takefocus=True)
        menu = tk.Menu(more, tearoff=False)
        more.configure(menu=menu)
        self._queue_controls.append(more)
        shown = len(toolbar)

        def fit_buttons(event):
            nonlocal shown
            widths = [b.winfo_reqwidth() + 4 for b in toolbar]
            visible = len(toolbar)
            if sum(widths) > event.width:
                room = event.width - more.winfo_reqwidth() - 4
                while visible and sum(widths[:visible]) > room:
                    visible -= 1
            if visible == shown:
                return
            more.pack_forget()
            for button in toolbar[visible:]:
                button.pack_forget()
            for button in toolbar[shown:visible]:
                button.pack(side="left", padx=2)
            if visible < len(toolbar):
                menu.delete(0, "end")
                for label, action in commands[visible:]:
                    menu.add_command(label=label, command=action)
                more.pack(side="left", padx=2)
            shown = visible

        buttons.bind("<Configure>", fit_buttons)
        self.files_tree.bind("<Button-1>", self.on_tree_click)
        self.files_tree.bind("<Double-1>", self.on_tree_double_click)
        self.files_tree.bind("<<TreeviewSelect>>", self.on_tree_select)
        self.files_tree.bind("<space>", self._toggle_focused_row)
        self.files_tree.bind("<Configure>", self._fit_queue_columns)
        self._log_frame = ttk.Frame(self._drawer, style="CardBody.TFrame")
        self._log_frame.grid(row=0, column=0, sticky="nsew")
        self._button(self._log_frame, "Open logs folder", self.on_open_logs_folder, style="Compact.TButton").pack(
            side="bottom", anchor="e", padx=5, pady=3
        )
        self.log = tk.Text(self._log_frame, height=2, width=1, wrap="word", state="disabled", font=("Consolas", 9))
        scroll = ttk.Scrollbar(self._log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self._show_drawer("queue")
        self._update_queue_empty_state()

    def _fit_queue_columns(self, event):
        # Keep the checkbox, status and row action visible on a small display.
        columns = ["select", "status", "actions"]
        if event.width >= 510 * self._ui_scale:
            columns.insert(1, "current_size")
        if event.width >= 630 * self._ui_scale:
            columns.insert(1, "original_size")
        # On a very small high-DPI display the three normally fixed columns
        # can be wider than the entire queue. Keep their hit targets on screen.
        sizes = self._queue_widths
        room = max(0, event.width - 105 - 4)
        compact = room < sum(sizes.values())
        if compact:
            sizes = {"select": room // 6, "status": room * 5 // 12, "actions": room * 5 // 12}
        layout = (columns, sizes)
        if self._queue_column_layout != layout:
            self._queue_column_layout = layout
            self.files_tree.heading("select", text="✓" if compact else "Select")
            self.files_tree.heading("status", text="Status" if compact else "Output Status")
            for col, size in sizes.items():
                self.files_tree.column(col, width=size, minwidth=size)
            self.files_tree.configure(displaycolumns=columns)
            # Tk retains the previous name width after hiding data columns.
            # Refit it so a needless horizontal scrollbar cannot cover row 1.
            fixed = sum(self.files_tree.column(c, "width") for c in columns)
            self.files_tree.column("#0", width=max(105, event.width - fixed - 4))
            self.files_tree.xview_moveto(0)
        # A completely hidden row has no bbox. Avoid pulling a manually
        # scrolled queue back to an offscreen selection on every configure.
        if self._active_iid and self.files_tree.exists(self._active_iid):
            row = self.files_tree.bbox(self._active_iid)
            if (not row and self._queue_anchor == self._active_iid) or (row and row[1] + row[3] > event.height):
                self.files_tree.see(self._active_iid)
        self._queue_anchor = None
        self._position_name_editor()

    def _show_drawer(self, tab, *, automatic=False):
        if tab != "queue" and not self._finish_name_edit():
            return
        self._drawer_auto_hidden = automatic
        if tab is None:
            self._drawer.grid_remove()
            self._drawer_toggle.configure(text="Show")
            self._fit_preview_chrome()
            return
        self._drawer_tab = tab
        self._drawer.grid()
        self._drawer_toggle.configure(text="Hide")
        self._fit_preview_chrome()
        for name, frame, button in (
            ("queue", self._queue_frame, self._queue_tab), ("log", self._log_frame, self._log_tab)
        ):
            if name == tab:
                frame.grid()
                button.state(["selected"])
            else:
                frame.grid_remove()
                button.state(["!selected"])

    def _toggle_drawer(self):
        self._show_drawer(None if self._drawer.winfo_manager() else self._drawer_tab)

    def _toggle_focused_row(self, _event=None):
        iid = self.files_tree.focus()
        if iid and not self._export_running:
            self.files_tree.see(iid)
            if iid in self._profiles:
                self._toggle_item(iid)
            else:
                self._toggle_group(iid)
        return "break"

    def _refresh_queue_count(self):
        count = sum(p.selected for p in self._profiles.values())
        self.queue_summary.set(f"{count} of {len(self._profiles)} checked")

    def _build_inspector(self, work):
        side_outer = ttk.Frame(work, style="Card.TFrame")
        side_outer.grid(row=0, column=1, rowspan=3, sticky="nsew", padx=(10, 0))
        side_outer.rowconfigure(0, weight=1)
        side_outer.columnconfigure(0, weight=1)
        self._side_scroll_canvas = tk.Canvas(side_outer, width=1, height=1, highlightthickness=0, borderwidth=0)
        self._side_scroll_y = ttk.Scrollbar(side_outer, orient="vertical", command=self._scrollbar_move)
        self._side_scroll_canvas.configure(yscrollcommand=self._side_scroll_y.set)
        self._side_scroll_canvas.grid(row=0, column=0, sticky="nsew")
        side = ttk.Frame(self._side_scroll_canvas, style="CardBody.TFrame", padding=(14, 12, 17, 12))
        self._side_scroll_content = side
        self._side_scroll_window = self._side_scroll_canvas.create_window((0, 0), window=side, anchor="nw")
        side.bind("<Configure>", self._on_side_scroll_content_configure)
        self._side_scroll_canvas.bind("<Configure>", self._on_side_scroll_canvas_configure)
        self._build_panel_controls(side)
        self._build_output_controls(side)
        # Wheel events must reach the inspector before the combobox or
        # spinbox class binding can change a print setting.
        self._bind_inspector_navigation(side_outer)

    def _bind_inspector_navigation(self, widget):
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(event, self._on_side_mousewheel)
        if isinstance(widget, (ttk.Entry, ttk.Button, ttk.Radiobutton)):
            widget.bind("<FocusIn>", self._reveal_control, add="+")
        for child in widget.winfo_children():
            self._bind_inspector_navigation(child)

    def _reveal_control(self, event):
        self._stop_side_scroll()
        canvas = self._side_scroll_canvas
        control = event.widget
        # The pending canvas position can already differ from the screen
        # coordinates during a wheel gesture or rapid Tab navigation.
        top = control.winfo_rooty() - self._side_scroll_content.winfo_rooty() - canvas.canvasy(0)
        bottom = top + control.winfo_height()
        if top < 0 or bottom > canvas.winfo_height():
            delta = top - 12 if top < 0 else bottom - canvas.winfo_height() + 12
            canvas.yview_moveto((canvas.canvasy(0) + delta) / max(1, self._side_scroll_content.winfo_height()))

    @staticmethod
    def _inspector_row(parent, label):
        row = ttk.Frame(parent, style="CardBody.TFrame")
        row.pack(fill="x", pady=4)
        ttk.Label(row, text=label, width=14, style="Field.TLabel").pack(side="left", padx=(0, 6))
        return row

    def _build_panel_controls(self, side):
        self._section_heading(side, "Panel layout", "panels")
        row = self._inspector_row(side, "Panels")
        self.panel_count_var = tk.StringVar(value="1")
        self._width_count = 1
        self.panel_count_spin = ttk.Spinbox(
            row, from_=1, to=MAX_PANELS, textvariable=self.panel_count_var, width=4,
            justify="center", style="PanelCount.TSpinbox",
        )
        self.panel_count_spin.pack(side="left", fill="x", expand=True)
        self.set_panel_count_button = self._button(row, "Set", self.on_set_panel_count, style="Tool.TButton")
        self.set_panel_count_button.pack(side="left", padx=5)
        self.add_panel_button = self._button(row, "+ Panel", self.on_add_panel, style="Tool.TButton")
        self.add_panel_button.pack(side="left")
        self.panel_count_spin.bind("<Return>", lambda _event: self.set_panel_count_button.invoke())
        self.panel_count_spin.bind("<Control-Return>", self._export_from_panel_count)
        row = self._inspector_row(side, "Widths (mm)")
        self._panel_widths = PanelWidthText()
        self._width_edit = None
        self._width_undo = deque(maxlen=32)
        self._width_redo = deque(maxlen=32)
        self.widths_var = tk.StringVar()
        self.widths_entry = ttk.Entry(
            row, textvariable=self.widths_var, width=10, validate="key",
            validatecommand=(self.register(self._capture_width_edit), "%i", "%P"),
        )
        self.widths_entry.bind("<<Undo>>", lambda _: self._restore_width_edit(self._width_undo, self._width_redo))
        self.widths_entry.bind("<<Redo>>", lambda _: self._restore_width_edit(self._width_redo, self._width_undo))
        self.widths_entry.bind("<<Copy>>", lambda _: self._copy_widths(cut=False))
        self.widths_entry.bind("<<Cut>>", lambda _: self._copy_widths(cut=True))
        self.widths_entry.bind("<<Paste>>", self._paste_widths)
        self.widths_entry.pack(side="left", fill="x", expand=True)
        row = self._inspector_row(side, "Height (mm)")
        self.height_var = tk.StringVar()
        self._height_exact = ""
        self.height_entry = ttk.Entry(row, textvariable=self.height_var, width=6)
        self.height_entry.pack(side="left", fill="x", expand=True)
        self.reset_size_button = self._button(row, "Reset size", self.on_reset_size, style="Tool.TButton")
        self.reset_size_button.pack(side="left", padx=(6, 0))
        self._settings_widgets.extend([self.widths_entry, self.height_entry, self.reset_size_button])
        row = ttk.Frame(side, style="CardBody.TFrame")
        row.pack(fill="x", pady=4)
        self.bleed_var = tk.StringVar(value=self._settings.bleed_mm)
        self.overlap_var = tk.StringVar(value=self._settings.overlap_mm)
        ttk.Label(row, text="Bleed (mm)").pack(side="left", padx=(0, 6))
        self.bleed_entry = ttk.Entry(row, textvariable=self.bleed_var, width=4)
        self.bleed_entry.pack(side="left", fill="x", expand=True)
        ttk.Label(row, text="Overlap (mm)").pack(side="left", padx=(10, 6))
        self.overlap_entry = ttk.Entry(row, textvariable=self.overlap_var, width=4)
        self.overlap_entry.pack(side="left", fill="x", expand=True)
        self._settings_widgets.extend([self.bleed_entry, self.overlap_entry])
        overlap_mode_choices = self._inspector_row(side, "Overlap side")
        self.overlap_mode_var = tk.StringVar(value=normalize_overlap_mode(self._settings.overlap_mode))
        self.overlap_mode_shared = ttk.Radiobutton(overlap_mode_choices, text="Shared", variable=self.overlap_mode_var, value="Shared")
        self.overlap_mode_left = ttk.Radiobutton(overlap_mode_choices, text="Left", variable=self.overlap_mode_var, value="Left")
        self.overlap_mode_shared.pack(side="left", padx=(0, 10))
        self.overlap_mode_left.pack(side="left")
        self._settings_widgets.extend([self.overlap_mode_shared, self.overlap_mode_left])
        marks_row = self._inspector_row(side, "Overlap marks")
        self.overlap_marks_var = tk.BooleanVar(value=self._settings.overlap_marks)
        self.overlap_marks_toggle = ttk.Checkbutton(
            marks_row, text="Overlap marks", variable=self.overlap_marks_var, style="Switch.TCheckbutton",
        )
        self.overlap_marks_toggle.pack(side="left")
        self.overlap_mark_opacity_var = tk.StringVar(value=self._settings.overlap_mark_opacity)
        ttk.Label(marks_row, text="Opacity (%)", style="Field.TLabel").pack(side="left", padx=(8, 6))
        self.overlap_mark_opacity_spin = ttk.Spinbox(
            marks_row, from_=0, to=100, increment=1, textvariable=self.overlap_mark_opacity_var,
            width=4, justify="center", style="PanelCount.TSpinbox",
        )
        self.overlap_mark_opacity_spin.pack(side="left", fill="x", expand=True)
        self._settings_widgets.extend([self.overlap_marks_toggle, self.overlap_mark_opacity_spin])


    def _build_output_controls(self, side):
        ttk.Separator(side).pack(fill="x", pady=11)
        self._section_heading(side, "Export settings", "settings")
        saved_mode = normalize_export_mode(self._settings.export_mode)
        self.export_mode_var = tk.StringVar(value=saved_mode)
        export_mode_choices = self._inspector_row(side, "Mode")
        self.export_mode_raster = ttk.Radiobutton(export_mode_choices, text="Raster", variable=self.export_mode_var, value="Raster")
        self.export_mode_vector = ttk.Radiobutton(export_mode_choices, text="Lossless PDF", variable=self.export_mode_var, value=PDF_PRESERVE_EXPORT_MODE)
        self.export_mode_raster.pack(side="left", padx=(0, 10))
        self.export_mode_vector.pack(side="left")
        self._settings_widgets.extend([self.export_mode_raster, self.export_mode_vector])


        self.preserve_vectors_var = tk.BooleanVar(value=core_is_pdf_preserve_mode(saved_mode))
        self.fit_mode_var = tk.StringVar(value="stretch")
        self._raster_rows = ttk.Frame(side, style="CardBody.TFrame")
        self._raster_rows.pack(fill="x")
        self._lossless_note = ttk.Label(
            side, style="Muted.TLabel", wraplength=250, justify="left",
            text="Keeps PDF artwork and original TIFF or PNG samples. No DPI or color conversion.",
        )
        row = self._inspector_row(self._raster_rows, "Format")
        saved_format = self._settings.export_format if self._settings.export_format in ("PDF", "JPG", "TIFF") else "PDF"
        self.format_var = tk.StringVar(value=saved_format)
        self.format_combo = ttk.Combobox(row, textvariable=self.format_var, values=["PDF", "JPG", "TIFF"], state="readonly", width=10)
        self.format_combo.pack(side="left", fill="x", expand=True)
        self._settings_widgets.append(self.format_combo)


        row = self._inspector_row(self._raster_rows, "DPI")
        self.dpi_var = tk.StringVar(value=self._settings.dpi)
        self.dpi_entry = ttk.Entry(row, textvariable=self.dpi_var, width=12)
        self.dpi_entry.pack(side="left", fill="x", expand=True)
        self._settings_widgets.append(self.dpi_entry)

        row = self._inspector_row(self._raster_rows, "Color mode")
        saved_color_mode = "CMYK" if self._settings.color_mode.upper() == "CMYK" else "RGB"
        self.color_mode_var = tk.StringVar(value=saved_color_mode)
        self.color_mode_combo = ttk.Combobox(
            row,
            textvariable=self.color_mode_var,
            values=["RGB", "CMYK"],
            state="readonly",
            width=10,
        )
        self.color_mode_combo.pack(side="left", fill="x", expand=True)
        self._settings_widgets.append(self.color_mode_combo)

        row = self._inspector_row(self._raster_rows, "ICC handling")
        self.icc_mode_var = tk.StringVar(value=getattr(self._settings, "icc_mode", "Off"))
        self.icc_mode_combo = ttk.Combobox(row, textvariable=self.icc_mode_var, values=ICC_MODES, state="readonly", width=14)
        self.icc_mode_combo.pack(side="left", fill="x", expand=True)
        self._settings_widgets.append(self.icc_mode_combo)


        self._profile_row = row = self._inspector_row(self._raster_rows, "ICC profile")
        self.icc_profile_var = tk.StringVar(value=getattr(self._settings, "icc_profile_path", ""))
        self.icc_profile_entry = ttk.Entry(row, textvariable=self.icc_profile_var, width=6)
        self.icc_profile_entry.pack(side="left", fill="x", expand=True)
        self.icc_browse_button = self._button(row, "Browse", self.on_browse_icc_profile, style="Tool.TButton")
        self.icc_browse_button.pack(side="left", padx=(6, 0))
        self._settings_widgets.append(self.icc_profile_entry)


        self._intent_row = row = self._inspector_row(self._raster_rows, "Intent")
        self.rendering_intent_var = tk.StringVar(value=getattr(self._settings, "rendering_intent", "Perceptual"))
        self.rendering_intent_combo = ttk.Combobox(
            row, textvariable=self.rendering_intent_var, values=RENDERING_INTENTS, state="readonly", width=20
        )
        self.rendering_intent_combo.pack(side="left", fill="x", expand=True)
        self._settings_widgets.append(self.rendering_intent_combo)


        self._preset_section = ttk.Frame(side, style="CardBody.TFrame")
        self._preset_section.pack(fill="x")
        ttk.Separator(self._preset_section).pack(fill="x", pady=11)
        self._section_heading(self._preset_section, "Presets", "presets")
        preset_row = ttk.Frame(self._preset_section, style="CardBody.TFrame")
        preset_row.pack(fill="x", pady=4)
        self.preset_var = tk.StringVar(value="")
        self.preset_combo = ttk.Combobox(
            preset_row,
            textvariable=self.preset_var,
            values=sorted((self._settings.presets or {}).keys(), key=str.casefold),
            state="readonly",
            width=5,
        )
        self.preset_combo.pack(side="left", fill="x", expand=True)
        self.apply_preset_button = self._button(preset_row, "Apply", self.on_apply_preset, style="Compact.TButton")
        self.apply_preset_button.pack(side="left", padx=(6, 0))
        self.save_preset_button = self._button(preset_row, "Save", self.on_save_preset, style="Compact.TButton")
        self.save_preset_button.pack(side="left", padx=(6, 0))
        self.delete_preset_button = self._button(preset_row, "Delete", self.on_delete_preset, style="Compact.TButton")
        self.delete_preset_button.pack(side="left", padx=(6, 0))
        self._settings_widgets.extend(
            [self.preset_combo, self.apply_preset_button, self.save_preset_button, self.delete_preset_button]
        )


    def _section_heading(self, parent, label, icon):
        ttk.Label(
            parent, text=label, style="Section.TLabel", image=self._icon(icon), compound="left",
        ).pack(anchor="w", pady=(0, 7))

    def _build_export_bar(self):
        bar = ttk.Frame(self._studio, style="Card.TFrame", padding=(12, 6))
        bar.grid(row=2, column=0, sticky="ew", padx=12, pady=(7, 8))
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="Output folder", style="Field.TLabel").grid(row=0, column=0, padx=(0, 10))
        self.outdir_var = tk.StringVar(value=self._settings.last_output_dir or str(default_output_dir()))
        self.outdir_var.trace_add("write", lambda *_: self._schedule_recovery_save())
        output = ttk.Entry(bar, textvariable=self.outdir_var, width=8)
        output.grid(row=0, column=1, sticky="ew")
        browse = self._button(bar, "Browse", self.on_browse_outdir, icon="browse_folder", style="Tool.TButton")
        browse.grid(row=0, column=2, padx=(5, 14))
        self._queue_controls.extend([output, browse])
        self.status_var = tk.StringVar(value="Add artwork, then check the files to export.")
        ttk.Label(bar, textvariable=self.status_var, style="Muted.TLabel", width=1).grid(
            row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0)
        )
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=100, style="Export.Horizontal.TProgressbar")
        self.progress.grid(row=1, column=3, columnspan=2, sticky="ew", pady=(6, 0))
        self.progress.grid_remove()
        self.retry_failed_button = self._button(bar, "Retry / Resume", self.on_retry_failed, style="Tool.TButton")
        self.retry_failed_button.grid(row=0, column=3, padx=(0, 8))
        self.start_export_button = self._button(bar, "Start export", self.on_start, icon="export", style="Accent.TButton")
        self.start_export_button.grid(row=0, column=4, sticky="ew")
        self.cancel_export_button = self._button(bar, "Cancel export", self.on_cancel_export, icon="cancel", style="Danger.TButton")
        self.cancel_export_button.grid(row=0, column=4, sticky="ew")
        buttons = self.start_export_button, self.cancel_export_button
        bar.columnconfigure(4, minsize=max(b.winfo_reqwidth() for b in buttons))
        bar.rowconfigure(0, minsize=max(b.winfo_reqheight() for b in buttons))
        self.cancel_export_button.grid_remove()
        self.cancel_export_button.configure(state="disabled")

    def _on_side_scroll_content_configure(self, event):
        self._side_scroll_canvas.configure(scrollregion=(0, 0, event.width, event.height))
        self._sync_inspector_scrollbar()

    def _on_side_scroll_canvas_configure(self, event):
        canvas = self._side_scroll_canvas
        if event.width != self._side_scroll_content.winfo_width():
            canvas.itemconfigure(self._side_scroll_window, width=event.width)
        self._sync_inspector_scrollbar()

    def _sync_inspector_scrollbar(self):
        canvas = self._side_scroll_canvas
        scrollbar = self._side_scroll_y
        needs_scroll = self._side_scroll_content.winfo_reqheight() > canvas.winfo_height()
        if needs_scroll and not scrollbar.winfo_manager():
            # Use the inspector's outer gutter, keeping the artwork and
            # fields stationary when a change in export mode adds rows.
            scrollbar.place(relx=1, anchor="ne", width=12, relheight=1)
        elif not needs_scroll and scrollbar.winfo_manager():
            self._stop_side_scroll()
            scrollbar.place_forget()
            canvas.yview_moveto(0)

    def _stop_side_scroll(self):
        if self._side_scroll_after is not None:
            self._cancel_timer(self._side_scroll_after)
            self._side_scroll_after = None

    def _scrollbar_move(self, *args):
        self._stop_side_scroll()
        self._side_scroll_canvas.yview(*args)

    def _on_side_mousewheel(self, event):
        canvas = self._side_scroll_canvas
        height = self._side_scroll_content.winfo_height()
        limit = height - canvas.winfo_height()
        delta = {4: 120, 5: -120}.get(getattr(event, "num", None), getattr(event, "delta", 0))
        if limit <= 0 or not delta:
            return "break"
        current = canvas.canvasy(0)
        # Keep subpixel motion until presentation. Reset the accumulator
        # if another input has moved the viewport between wheel events.
        base = self._side_scroll_target
        if self._side_scroll_after is None and round(base) != current:
            base = current
        self._stop_side_scroll()
        step = -delta * 48 * self._ui_scale / 120
        self._side_scroll_target = max(0, min(limit, base + step))
        # Precision touchpads already provide momentum. Only ease a physical
        # wheel notch, and never delay keyboard focus or scrollbar input.
        if abs(delta) < 120 or self.theme_var.get() == "High Contrast" or not client_animation_enabled():
            canvas.yview_moveto(round(self._side_scroll_target) / height)
        else:
            self._ease_scroll(current, monotonic() - 0.012)
        return "break"

    def _ease_scroll(self, origin, start):
        self._side_scroll_after = None
        t = min(1, (monotonic() - start) / 0.11)
        position = origin + (self._side_scroll_target - origin) * (1 - (1 - t) ** 3)
        self._side_scroll_canvas.yview_moveto(position / max(1, self._side_scroll_content.winfo_height()))
        if t < 1 and round(position) != round(self._side_scroll_target):
            self._side_scroll_after = self.after(15, self._ease_scroll, origin, start)


    def _checkbox_text(self, selected: bool) -> str:
        return "☑" if selected else "☐"

    def _update_queue_empty_state(self):
        if not hasattr(self, "queue_empty_label"):
            return
        has_items = bool(self.files_tree.get_children(""))
        self._refresh_queue_count()
        if has_items:
            self.queue_empty_label.place_forget()
        else:
            self.queue_empty_label.place(in_=self.files_tree, relx=0.5, rely=0.5, y=12, anchor="center")

    def _disable_combobox_wheel_changes(self):
        def block_scroll(_event):
            return "break"

        self.bind_class("TCombobox", "<MouseWheel>", block_scroll)
        self.bind_class("TCombobox", "<Button-4>", block_scroll)
        self.bind_class("TCombobox", "<Button-5>", block_scroll)

    def _bind_combobox_clear_selection(self, combo):
        def clear_selection(_event=None):
            if combo.winfo_exists():
                combo.selection_clear()

        combo.bind("<FocusIn>", clear_selection, add="+")
        combo.bind("<ButtonRelease-1>", lambda _event: self.after_idle(clear_selection), add="+")
        combo.bind("<<ComboboxSelected>>", lambda _event: self.after_idle(clear_selection), add="+")

    def on_open_logs_folder(self):
        log_dir = default_log_dir()
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(str(log_dir))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.run(["open", str(log_dir)], check=True)
            else:
                subprocess.run(["xdg-open", str(log_dir)], check=True)
            self.status_var.set(f"Opened logs folder: {log_dir}")
        except (OSError, subprocess.CalledProcessError) as exc:
            messagebox.showerror("Could not open logs folder", f"{log_dir}\n\n{exc}")

    def on_about(self):
        messagebox.showinfo(
            "About Artboard Cutter",
            f"Artboard Cutter {APP_VERSION}\n\n"
            "Production artwork panel export with streamed TIFF, lossless PDF, ICC color management, "
            "staged verification, job recovery, and reusable export presets.\n\n"
            "Copyright (C) 2026 Artboard Cutter contributors\n"
            "Licensed under GNU AGPLv3. You may redistribute and modify this program "
            "under that license. This program comes with NO WARRANTY.\n\n"
            "License: https://www.gnu.org/licenses/agpl-3.0.html\n"
            "Source and notices: https://github.com/0Thirteenth0/Artboard-Cutter\n"
            "See LICENSE and THIRD_PARTY_NOTICES.md in the release downloads.",
        )

    # ---------- Theme ----------
    def _on_theme_changed(self, *_):
        normalized = normalize_theme_name(self.theme_var.get())
        if normalized != self.theme_var.get():
            self.theme_var.set(normalized)
            return
        self.dark_mode.set(get_theme(self.theme_var.get()).is_dark)
        self._stop_side_scroll()
        apply_theme(self, self._style, self.theme_var.get())
        self._update_preview()

    def _on_export_mode_changed(self, *_, restore_format=True):
        if self._syncing or self._export_running:
            return
        mode = normalize_export_mode(self.export_mode_var.get())
        if self.export_mode_var.get() != mode:
            self.export_mode_var.set(mode)
            return
        is_pdf_preserve = core_is_pdf_preserve_mode(mode)
        self.preserve_vectors_var.set(is_pdf_preserve)
        profile = self._profiles.get(self._active_iid)
        if is_pdf_preserve:
            current_format = self.format_var.get().upper()
            if current_format in {"JPG", "TIFF"} and profile:
                profile.raster_export_format = current_format
            if current_format != "PDF":
                self.format_var.set("PDF")
        elif restore_format and profile and self.format_var.get() == "PDF" and profile.raster_export_format in {"JPG", "TIFF"}:
            self.format_var.set(profile.raster_export_format)
        self._sync_format_controls()
        if hasattr(self, "status_var"):
            self.status_var.set(
                "Lossless PDF clips PDF content or embeds original TIFF and PNG pixels without DPI rendering."
                if is_pdf_preserve
                else "Raster mode renders panels at the selected DPI."
            )
        self._save_selected_profile_settings()
        self._update_preview()

    def _refresh_preset_choices(self):
        if not hasattr(self, "preset_combo"):
            return
        names = sorted((self._settings.presets or {}).keys(), key=str.casefold)
        self.preset_combo.configure(values=names)
        if self.preset_var.get() not in names:
            self.preset_var.set("")

    def on_save_preset(self):
        if not self._active_iid:
            return
        name = simpledialog.askstring("Save export preset", "Preset name:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        presets = dict(self._settings.presets or {})
        if name in presets and not messagebox.askyesno("Replace preset?", f"Replace the existing preset '{name}'?"):
            return
        presets[name] = {
            "bleed_mm": self.bleed_var.get(),
            "overlap_mm": self.overlap_var.get(),
            "overlap_mode": self.overlap_mode_var.get(),
            "overlap_marks": str(self.overlap_marks_var.get()),
            "overlap_mark_opacity": self.overlap_mark_opacity_var.get(),
            "dpi": self.dpi_var.get(),
            "color_mode": self.color_mode_var.get(),
            "export_format": self.format_var.get(),
            "export_mode": self.export_mode_var.get(),
            "icc_mode": self.icc_mode_var.get(),
            "icc_profile_path": self.icc_profile_var.get(),
            "rendering_intent": self.rendering_intent_var.get(),
        }
        if not self._save_settings(presets=presets):
            return
        self.preset_var.set(name)
        self.status_var.set(f"Saved export preset: {name}. Artwork size and output folder are not included.")

    def on_apply_preset(self):
        if self._export_running:
            return
        preset = (self._settings.presets or {}).get(self.preset_var.get())
        if not preset or not self._active_iid:
            return
        self._loading_profile = True
        self._syncing = True
        try:
            self.bleed_var.set(preset.get("bleed_mm", "0"))
            self.overlap_var.set(preset.get("overlap_mm", "0"))
            self.overlap_mode_var.set(normalize_overlap_mode(preset.get("overlap_mode", "Shared")))
            self.overlap_marks_var.set(preset.get("overlap_marks") == "True")
            self.overlap_mark_opacity_var.set(preset.get("overlap_mark_opacity", str(DEFAULT_MARK_OPACITY)))
            self.dpi_var.set(preset.get("dpi", "150"))
            self.color_mode_var.set(preset.get("color_mode", "RGB"))
            self.format_var.set(preset.get("export_format", "PDF"))
            self.export_mode_var.set(normalize_export_mode(preset.get("export_mode", "Raster")))
            self.icc_mode_var.set(preset.get("icc_mode", "Off"))
            self.icc_profile_var.set(preset.get("icc_profile_path", ""))
            self.rendering_intent_var.set(preset.get("rendering_intent", "Perceptual"))
        finally:
            self._syncing = False
            self._loading_profile = False
        self._on_export_mode_changed(restore_format=False)
        self.status_var.set(f"Applied export preset: {self.preset_var.get()}. Artwork size is unchanged.")

    def on_delete_preset(self):
        name = self.preset_var.get()
        if not name or name not in (self._settings.presets or {}):
            return
        if not messagebox.askyesno("Delete preset?", f"Delete the preset '{name}'?"):
            return
        presets = dict(self._settings.presets or {})
        presets.pop(name, None)
        if not self._save_settings(presets=presets):
            return
        self.status_var.set(f"Deleted preset: {name}")

    # ---------- Files tree helpers ----------
    def _profile_iids(self):
        return list(self._profiles.keys())

    def _first_profile_iid(self, iid):
        if iid in self._profiles:
            return iid
        for child in self.files_tree.get_children(iid):
            found = self._first_profile_iid(child)
            if found:
                return found
        return None

    def _child_profile_iids(self, iid):
        if iid in self._profiles:
            return [iid]
        return [child for child in self.files_tree.get_children(iid) if child in self._profiles]

    @staticmethod
    def _file_path_key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    def _add_file_item(self, path: str):
        path = str(Path(path).expanduser().resolve())
        if self._active_output_plans:
            try:
                protect_sources(self._active_output_plans.values(), [Path(path)])
            except (RuntimeError, OSError) as exc:
                messagebox.showwarning("File in active export", str(exc))
                return None
        if self._export_running:
            return None
        path_key = self._file_path_key(path)
        if path_key in self._file_groups:
            iid = self._file_groups[path_key]
            self.files_tree.selection_set(iid)
            self.files_tree.focus(iid)
            self.files_tree.see(iid)
            return iid
        if path_key in self._pending_import_paths:
            return None
        self._pending_import_paths.add(path_key)
        import_generation = self._import_generation
        defaults = {
            "bleed_mm": self.bleed_var.get(),
            "overlap_mm": self.overlap_var.get(),
            "overlap_mode": self.overlap_mode_var.get(),
            "overlap_marks": self.overlap_marks_var.get(),
            "overlap_mark_opacity": self.overlap_mark_opacity_var.get(),
            "dpi": self.dpi_var.get(),
            "color_mode": self.color_mode_var.get(),
            "export_format": self.format_var.get(),
            "export_mode": self.export_mode_var.get(),
            "icc_mode": self.icc_mode_var.get(),
            "icc_profile_path": self.icc_profile_var.get(),
            "rendering_intent": self.rendering_intent_var.get(),
        }
        self.status_var.set(f"Reading artwork information: {Path(path).name}...")

        def work():
            try:
                profiles = core_create_artwork_profiles(Path(path), **defaults)
                error = None
            except Exception as exc:
                # A decoder failure must still complete the pending import.
                _logger.exception("Failed to inspect artwork %s", path)
                profiles = []
                error = error_message(exc)
            self._export_events.put(("import_ready", import_generation, path, profiles, error, defaults))

        # PDF access is serialized. Queue imports instead of starting a
        # sleeping thread for every file in a large drag-and-drop batch.
        self._import_tasks.append((import_generation, path, work, defaults))
        self._dispatch_import()
        return None

    def _dispatch_import(self):
        if self._active_import is not None or not self._import_tasks:
            return
        generation, path, work, defaults = self._import_tasks.popleft()
        self._active_import = (generation, path)
        try:
            threading.Thread(target=work, name="Artwork import", daemon=True).start()
        except RuntimeError as exc:
            self._export_events.put(("import_ready", generation, path, [], error_message(exc), defaults))

    def _insert_imported_profiles(
        self,
        path: str,
        profiles: list[ArtworkProfile],
        error: str | None,
        defaults: dict,
        *,
        import_generation: int | None = None,
    ):
        if import_generation is not None and import_generation != self._import_generation:
            return None
        if self._export_running:
            self._deferred_imports.append((path, profiles, error, defaults, import_generation))
            return None
        path_key = self._file_path_key(path)
        self._pending_import_paths.discard(path_key)
        if error:
            self.log_print(f"[WARN] Cannot probe {path}: {error}")
            profiles = [
                ArtworkProfile(
                    file_path=path,
                    output_name=Path(path).stem,
                    **defaults,
                    raster_export_format=defaults["export_format"],
                    output_status="Probe failed",
                    validation_state="error",
                )
            ]

        parent = ""
        if len(profiles) > 1:
            parent = self.files_tree.insert(
                "",
                "end",
                text=Path(path).name,
                values=(self._checkbox_text(False), "", "", f"0/{len(profiles)} selected", "Get Names", path),
                open=True,
            )
            self._file_groups[path_key] = parent
        last_iid = None
        for profile in profiles:
            iid = self.files_tree.insert(parent, "end")
            self._profiles[iid] = profile
            self._update_profile_row(iid)
            last_iid = iid
        if parent:
            self._update_group_row(parent)
        if len(profiles) == 1 and last_iid:
            self._file_groups[path_key] = last_iid
        if last_iid:
            first_new = self.files_tree.get_children(parent)[0] if parent else last_iid
            self.files_tree.selection_set(first_new)
            self.files_tree.focus(first_new)
            self.files_tree.see(first_new)
        self._update_queue_empty_state()
        filename = Path(path).name
        self.status_var.set(f"Added {filename} to the artwork queue.")
        messages = []
        for profile in profiles:
            page_label = (
                f" page {profile.source_page_index + 1}/{profile.source_page_count}"
                if profile.source_page_count > 1
                else ""
            )
            messages.append(
                f"[INFO] Source size {filename}{page_label}: "
                f"width={fmt_mm(profile.original_width_mm)} mm, height={fmt_mm(profile.original_height_mm)} mm"
                if profile.original_width_mm is not None and profile.original_height_mm is not None
                else f"[WARN] Source dimensions unavailable for {filename}{page_label}."
            )
        if messages:
            self.log_print("\n".join(messages))
        self._schedule_recovery_save()
        return last_iid

    def _update_profile_row(self, iid):
        profile = self._profiles.get(iid)
        if not profile:
            return
        if iid == self._active_iid:
            self.artwork_title.set(profile.file_name)
        self.files_tree.item(
            iid,
            text=profile.file_name,
            values=(
                self._checkbox_text(profile.selected),
                profile.original_size_label(),
                profile.current_size_label(),
                profile.output_status,
                "Remove",
                profile.file_path,
            ),
        )

    def _update_group_row(self, group_iid):
        children = self._child_profile_iids(group_iid)
        if not children:
            return
        path = self._profiles[children[0]].file_path
        selected = sum(1 for child in children if self._profiles[child].selected)
        status = f"{selected}/{len(children)} selected"
        all_selected = selected == len(children)
        action = "Loading..." if group_iid in self._name_requests else "Get Names"
        self.files_tree.item(
            group_iid,
            text=Path(path).name,
            values=(self._checkbox_text(all_selected), "", "", status, action, path),
        )

    def _toggle_item(self, iid):
        profile = self._profiles.get(iid)
        if not profile:
            return
        profile.selected = not profile.selected
        self._refresh_queue_count()
        self._update_profile_row(iid)
        parent = self.files_tree.parent(iid)
        if parent:
            self._update_group_row(parent)
        self._schedule_recovery_save()

    def _toggle_group(self, iid):
        children = self._child_profile_iids(iid)
        if not children:
            return
        new_state = not all(self._profiles[child].selected for child in children)
        for child in children:
            self._profiles[child].selected = new_state
            self._update_profile_row(child)
        self._update_group_row(iid)
        self._refresh_queue_count()
        self._schedule_recovery_save()

    def on_tree_click(self, event):
        region = self.files_tree.identify("region", event.x, event.y)
        iid = self.files_tree.identify_row(event.y)
        if not iid or region != "cell":
            return None
        column = self.files_tree.identify_column(event.x)
        col = self.files_tree.column(column, "id")
        if self._export_running and col in {"select", "actions"}:
            return "break"
        if col == "select":
            if iid in self._profiles:
                self._toggle_item(iid)
            else:
                self._toggle_group(iid)
            return "break"
        if col == "actions":
            if iid in self._profiles:
                self._remove_iid(iid)
            else:
                self._apply_illustrator_names_to_group(iid)
            return "break"
        return None

    def on_tree_double_click(self, event):
        region = self.files_tree.identify("region", event.x, event.y)
        col = self.files_tree.identify_column(event.x)
        iid = self.files_tree.identify_row(event.y)
        if region != "tree" or col != "#0" or not iid or iid not in self._profiles:
            return None
        self._begin_name_edit(iid)
        return "break"

    def _position_name_editor(self):
        if self._name_editor is None:
            return
        iid, editor, commit = self._name_editor
        tree = self.files_tree
        bbox = tree.bbox(iid, "#0") if tree.exists(iid) else None
        if not bbox:
            commit()
            return
        x, y, w, h = bbox
        editor.place(x=x, y=y, width=w, height=h)

    def _finish_name_edit(self):
        """Keep an invalid entry available for correction before navigating."""
        if self._name_editor:
            self._name_editor.commit()
        return self._name_editor is None

    def _begin_name_edit(self, iid):
        profile = self._profiles.get(iid)
        if not profile or self._export_running:
            return
        if not self._finish_name_edit():
            return
        generation = self._name_generation
        bbox = self.files_tree.bbox(iid, "#0")
        if not bbox:
            return
        x, y, w, h = bbox
        editor = ttk.Entry(self.files_tree)
        editor.insert(0, profile.file_name)
        editor.select_range(0, "end")
        editor.focus_set()
        editor.place(x=x, y=y, width=w, height=h)
        validating = False

        def commit(_event=None):
            nonlocal validating
            if validating:
                return "break"
            if self._export_running or generation != self._name_generation or iid not in self._profiles:
                return cancel()
            try:
                new_name = validate_output_name(editor.get())
            except ValueError as exc:
                validating = True
                try:
                    self.files_tree.see(iid)
                    messagebox.showerror("Invalid output name", str(exc))
                    editor.focus_set()
                finally:
                    validating = False
                return "break"
            if new_name != profile.file_name:
                profile.mark_edited()
            profile.output_name = new_name
            # A committed edit takes precedence over an in-flight lookup,
            # including when the operator changes the label back.
            pending = self._name_requests.get(self.files_tree.parent(iid))
            if pending is not None:
                pending.pop(iid, None)
            self._update_profile_row(iid)
            self._schedule_recovery_save()
            return cancel()

        def cancel(_event=None):
            self._name_editor = None
            editor.destroy()
            return "break"

        self._name_editor = _NameEdit(iid, editor, commit)
        editor.bind("<Return>", commit)
        editor.bind("<FocusOut>", commit)
        editor.bind("<Escape>", cancel)

    def _apply_illustrator_names_to_group(self, group_iid):
        if self._export_running:
            return
        generation = self._name_generation
        children = self._child_profile_iids(group_iid)
        if not children:
            return
        source_path = Path(self._profiles[children[0]].file_path)
        if source_path.suffix.lower() != ".ai":
            messagebox.showinfo("Artboard names", "Illustrator artboard names are only available for .ai files.")
            return
        self.status_var.set(f"Reading Illustrator artboard names from {source_path.name}...")
        self.files_tree.set(group_iid, "actions", "Loading...")
        requested = {iid: self._profiles[iid].file_name for iid in children}
        self._name_requests[group_iid] = requested

        def finish(names):
            if self._name_requests.get(group_iid) is not requested:
                return
            self._name_requests.pop(group_iid)
            if not self.files_tree.exists(group_iid):
                return
            if self._export_running or generation != self._name_generation:
                self.files_tree.set(group_iid, "actions", "Get Names")
                return
            if not names:
                self.files_tree.set(group_iid, "actions", "Get Names")
                messagebox.showwarning(
                    "Artboard names unavailable",
                    "Could not read artboard names from Adobe Illustrator. Open Illustrator first, make sure it is responsive, then try again. Numbered queue names were kept.",
                )
                self.status_var.set("Could not read Illustrator artboard names.")
                return
            editable = []
            reserved = []
            sanitized_names = []
            for child in self._child_profile_iids(group_iid):
                profile = self._profiles[child]
                if requested.get(child) != profile.file_name:
                    reserved.append(profile.file_name)
                    continue
                editable.append(child)
                idx = profile.source_page_index
                fallback = f"{source_path.stem}{profile.source_page_index + 1}" if profile.source_page_count > 1 else source_path.stem
                raw_name = names[idx] if idx < len(names) else fallback
                sanitized_names.append(sanitize_output_name(raw_name, fallback))
            # Resolve collisions in favor of manually edited names.
            unique = make_unique_output_names(reserved + sanitized_names)[len(reserved):]
            for child, name in zip(editable, unique, strict=True):
                profile = self._profiles[child]
                if name != profile.file_name:
                    profile.mark_edited()
                profile.output_name = name
                self._update_profile_row(child)
            self._update_group_row(group_iid)
            self._schedule_recovery_save()
            self.status_var.set(f"Loaded Illustrator artboard names for {source_path.name}.")

        def work():
            names = get_illustrator_artboard_names(source_path, timeout_seconds=20, require_running=True)
            self._export_events.put(("call", lambda: finish(names)))

        try:
            threading.Thread(target=work, name="Illustrator names", daemon=True).start()
        except RuntimeError:
            finish(None)

    def on_tree_select(self, _event=None):
        sel = self.files_tree.selection()
        if self._name_editor and self._name_editor.iid not in sel:
            self._name_editor.commit()
        if not sel:
            self._save_selected_profile_settings()
            self._clear_active_preview()
            return
        iid = sel[-1]
        if iid not in self._profiles:
            leaf = self._first_profile_iid(iid)
            if not leaf:
                return
            iid = leaf
            self.files_tree.selection_set(iid)
            self.files_tree.focus(iid)
            return
        if iid == self._active_iid:
            return
        self._cancel_seam_drag()
        self._save_selected_profile_settings()
        self._active_iid = iid
        self._preview_drag = None
        self._preview_zoom = 1.0
        self._preview_pan = [0.0, 0.0]
        self._load_profile_into_settings(iid)

    def on_check_selected(self):
        self._set_checked(self.files_tree.selection(), True)

    def on_uncheck_selected(self):
        self._set_checked(self.files_tree.selection(), False)

    def on_check_all(self):
        self._set_checked(self.files_tree.get_children(""), True)

    def on_uncheck_all(self):
        self._set_checked(self.files_tree.get_children(""), False)

    def _set_checked(self, iids, checked):
        if self._export_running:
            return
        groups = set()
        for iid in iids:
            for child in self._child_profile_iids(iid):
                self._profiles[child].selected = checked
                self._update_profile_row(child)
                if parent := self.files_tree.parent(child):
                    groups.add(parent)
        for group in groups:
            self._update_group_row(group)
        self._refresh_queue_count()
        self._schedule_recovery_save()
    # ---------- Drag & drop / file buttons ----------
    def _register_file_drop_targets(self, *widgets):
        """Make every visible layer of the queue accept operating-system file drops."""
        if not DND_AVAILABLE:
            return
        for widget in widgets:
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self.on_drop)

    def on_drop(self, event):
        if self._export_running:
            return "refuse_drop"
        raw = self.tk.splitlist(event.data)
        for p in raw:
            # splitlist already removes Tcl grouping braces. Stripping braces
            # again would corrupt valid filenames such as "{proof}.pdf".
            p = str(p).strip()
            if p.lower().endswith((".pdf", ".ai", ".jpg", ".jpeg", ".png", ".tif", ".tiff")):
                self._add_file_item(p)
        return getattr(event, "action", None)

    def on_add_files(self):
        if self._export_running:
            return
        last_input = Path(self._settings.last_input_path) if self._settings.last_input_path else None
        initial_dir = last_input.parent if last_input and last_input.exists() else Path.cwd()
        files = filedialog.askopenfilenames(
            title="Select files",
            initialdir=str(initial_dir),
            filetypes=[
                ("Supported files", "*.pdf *.ai *.jpg *.jpeg *.png *.tif *.tiff"),
                ("PDF files", "*.pdf"),
                ("AI files", "*.ai"),
                ("Images", "*.jpg *.jpeg *.png *.tif *.tiff"),
                ("All files", "*.*"),
            ]
        )
        for f in files:
            self._add_file_item(f)

    def on_remove_selected(self):
        if self._export_running:
            messagebox.showwarning("Export in progress", "Cancel or finish the export before removing queue items.")
            return
        for iid in list(self.files_tree.selection()):
            self._remove_iid(iid)
        self._schedule_recovery_save()

    def _clear_active_preview(self):
        self._active_iid = None
        self.artwork_title.set("Live preview")
        self._set_settings_enabled(False)
        self._cancel_seam_drag()
        self._preview_request = None
        self._bg_preview_im = None
        self._bg_preview_tk = None
        self._preview_tile = None
        self._preview_drag = None
        self._preview_zoom = 1.0
        self._preview_pan = [0.0, 0.0]
        self._src_w_mm = self._src_h_mm = self._src_ar = None
        # The canvas can redraw later on resize or a theme change.
        # Clear the input geometry as well as the current image.
        self.widths_var.set("")
        self.height_var.set("")
        self.panel_count_var.set("")

    def on_clear(self):
        if self._export_running:
            messagebox.showwarning("Export in progress", "Cancel or finish the export before clearing the queue.")
            return
        self._import_generation += 1
        self._pending_import_paths.clear()
        self._import_tasks.clear()
        self._save_job_after_imports = False
        for iid in list(self.files_tree.get_children("")):
            self._remove_iid(iid, select_next=False)
        self._profiles.clear()
        self._file_groups.clear()
        self._name_requests.clear()
        self._clear_active_preview()
        self._update_queue_empty_state()
        self._schedule_recovery_save()

    def on_save_job(self):
        if self._export_running:
            messagebox.showwarning("Export in progress", "Finish or cancel the export before saving the job.")
            return
        if self._pending_import_paths:
            self._save_job_after_imports = True
            self.status_var.set("Waiting for artwork imports to finish before saving the job...")
            return
        self._save_job_after_imports = False
        if not self._finish_name_edit():
            return
        self._save_selected_profile_settings()
        if not self._profiles:
            messagebox.showwarning("Empty queue", "Add artwork before saving a job.")
            return
        path = filedialog.asksaveasfilename(
            title="Save Artboard Cutter job",
            defaultextension=".artboard-job",
            filetypes=[("Artboard Cutter jobs", "*.artboard-job"), ("Legacy job files", "*.artboard-job.json")],
        )
        if not path:
            return
        try:
            if self._pending_import_paths:
                raise ValueError("New imports started. Wait for them to finish and save the job again.")
            if is_snapshot_path(Path(path), default_recovery_job_path()):
                raise ValueError("This filename is reserved for session recovery. Choose a different job filename.")
            save_job(Path(path), list(self._profiles.values()), pending_sources=self._pending_import_paths)
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Could not save job", str(exc))
            return
        self.status_var.set(f"Saved job: {Path(path).name}")

    def on_load_job(self):
        if self._export_running:
            messagebox.showwarning("Export in progress", "Finish or cancel the export before loading a job.")
            return
        path = filedialog.askopenfilename(
            title="Load Artboard Cutter job",
            filetypes=[
                ("Artboard Cutter jobs", "*.artboard-job *.artboard-job.json"),
                ("Legacy job files", "*.artboard-job.json"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self.load_job_path(Path(path))

    def _load_startup_job(self):
        self._startup_job_after_id = None
        path = self._startup_job_path
        self._startup_job_path = None
        if path is not None and not self._offer_session_recovery(startup_job=path):
            self.load_job_path(path)

    def load_job_path(self, path: Path, *, confirm_replace: bool = True) -> bool:
        """Load a job selected in the GUI or passed by Windows Explorer."""
        if self._export_running:
            messagebox.showwarning("Export in progress", "Finish or cancel the export before loading a job.")
            return False
        path = Path(path)
        try:
            profiles = load_job(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load job", str(exc))
            return False
        if (
            confirm_replace
            and (self._profiles or self._pending_import_paths)
            and not messagebox.askyesno("Replace current queue?", "Replace the current artwork queue with this job?")
        ):
            return False
        self.on_clear()
        self._insert_saved_profiles(profiles)
        self.status_var.set(f"Loaded job: {path.name}")
        return True

    def _remove_iid(self, iid, select_next=True, remove_empty_parent=True):
        if self._export_running or not self.files_tree.exists(iid):
            return
        if iid not in self._profiles:
            path = self.files_tree.set(iid, "path")
            for child in list(self.files_tree.get_children(iid)):
                self._remove_iid(child, select_next=False, remove_empty_parent=False)
            if self.files_tree.exists(iid):
                self.files_tree.delete(iid)
            self._name_requests.pop(iid, None)
            self._file_groups.pop(path, None)
            self._file_groups.pop(self._file_path_key(path), None)
        else:
            # Keep the profile and its source protections until Tk has
            # actually removed the corresponding row.
            parent = self.files_tree.parent(iid)
            self.files_tree.delete(iid)
            if iid == self._active_iid:
                self._cancel_seam_drag()
                self._active_iid = None
            profile = self._profiles.pop(iid, None)
            if parent and self.files_tree.exists(parent):
                if self.files_tree.get_children(parent):
                    self._update_group_row(parent)
                elif remove_empty_parent:
                    path = self.files_tree.set(parent, "path")
                    self.files_tree.delete(parent)
                    self._name_requests.pop(parent, None)
                    self._file_groups.pop(path, None)
                    self._file_groups.pop(self._file_path_key(path), None)
            elif profile:
                self._file_groups.pop(profile.file_path, None)
                self._file_groups.pop(self._file_path_key(profile.file_path), None)
        if not select_next:
            self._update_queue_empty_state()
            return
        children = self._profile_iids()
        if children:
            next_iid = children[0]
            self.files_tree.selection_set(next_iid)
            self.files_tree.focus(next_iid)
        else:
            self._clear_active_preview()
        self._update_queue_empty_state()
        self._schedule_recovery_save()

    def on_browse_outdir(self):
        initial = Path(self.outdir_var.get()).expanduser()
        if not initial.exists():
            initial = Path.cwd()
        d = filedialog.askdirectory(title="Choose output folder", initialdir=str(initial))
        if d:
            self.outdir_var.set(d)
            self._save_settings()

    def on_browse_icc_profile(self):
        initial = Path(self.icc_profile_var.get()).expanduser().parent if self.icc_profile_var.get() else Path.cwd()
        path = filedialog.askopenfilename(
            title="Choose output ICC profile",
            initialdir=str(initial if initial.exists() else Path.cwd()),
            filetypes=[("ICC profiles", "*.icc *.icm"), ("All files", "*.*")],
        )
        if path:
            self.icc_profile_var.set(path)

    # ---------- Log & parsing ----------
    def log_print(self, msg: str):
        self.log.configure(state="normal")
        try:
            self.log.insert("end", msg + "\n")
            # An unmapped log may be only one pixel wide. Asking Tk to locate
            # the last character forces it to wrap the text at that width.
            self.log.yview_moveto(1)
        finally:
            self.log.configure(state="disabled")

    # ---------- Artwork profile state ----------
    def _set_settings_enabled(self, enabled: bool):
        enabled = enabled and not self._export_running
        self._settings_enabled = bool(enabled)
        state = "normal" if enabled else "disabled"
        combo_state = "readonly" if enabled else "disabled"
        for widget in getattr(self, "_settings_widgets", []):
            widget.configure(state=combo_state if isinstance(widget, ttk.Combobox) else state)
        if hasattr(self, "reset_size_button"):
            can_reset = enabled and self._active_profile_has_original_size()
            self.reset_size_button.configure(state=("normal" if can_reset else "disabled"))
        if hasattr(self, "add_panel_button"):
            self.add_panel_button.configure(state=("normal" if enabled else "disabled"))
        for name in ("panel_count_spin", "set_panel_count_button"):
            if hasattr(self, name):
                getattr(self, name).configure(state=("normal" if enabled else "disabled"))
        self._sync_format_controls()

    def _sync_format_controls(self):
        if not hasattr(self, "format_combo"):
            return
        can_edit_marks = self._settings_enabled and not self._export_running and self.overlap_marks_var.get()
        self.overlap_mark_opacity_spin.configure(state="normal" if can_edit_marks else "disabled")
        preserve = core_is_pdf_preserve_mode(self.export_mode_var.get())
        if preserve:
            self._raster_rows.pack_forget()
            self._lossless_note.pack(fill="x", before=self._preset_section, pady=(6, 0))
        else:
            self._lossless_note.pack_forget()
            self._raster_rows.pack(fill="x", before=self._preset_section)
        for row, visible in (
            (self._profile_row, self.icc_mode_var.get() != "Off"),
            (self._intent_row, self.icc_mode_var.get() == "Convert"),
        ):
            if visible:
                row.pack(fill="x", pady=4)
            else:
                row.pack_forget()
        if not self._settings_enabled or self._export_running or preserve:
            self.format_combo.configure(state="disabled")
        else:
            self.format_combo.configure(state="readonly")
        if hasattr(self, "dpi_entry"):
            self.dpi_entry.configure(
                state="disabled" if (not self._settings_enabled or self._export_running or preserve) else "normal"
            )
        if hasattr(self, "color_mode_combo"):
            self.color_mode_combo.configure(
                state="disabled" if (not self._settings_enabled or self._export_running or preserve) else "readonly"
            )
        icc_disabled = not self._settings_enabled or self._export_running or preserve
        if hasattr(self, "icc_mode_combo"):
            self.icc_mode_combo.configure(state="disabled" if icc_disabled else "readonly")
        if hasattr(self, "icc_profile_entry"):
            self.icc_profile_entry.configure(
                state="disabled" if icc_disabled or self.icc_mode_var.get() == "Off" else "normal"
            )
        if hasattr(self, "icc_browse_button"):
            self.icc_browse_button.configure(state="disabled" if icc_disabled else "normal")
        if hasattr(self, "rendering_intent_combo"):
            self.rendering_intent_combo.configure(
                state="disabled" if icc_disabled or self.icc_mode_var.get() != "Convert" else "readonly"
            )

    def _active_profile_has_original_size(self) -> bool:
        profile = self._profiles.get(self._active_iid)
        return bool(profile and profile.original_width_mm is not None and profile.original_height_mm is not None)

    def _load_profile_into_settings(self, iid, *, refresh_image=True):
        profile = self._profiles.get(iid)
        self.artwork_title.set(profile.file_name if profile else "Live preview")
        if not profile:
            self._set_settings_enabled(False)
            return
        self._loading_profile = True
        self._syncing = True
        try:
            self.bleed_var.set(profile.bleed_mm)
            self.overlap_var.set(profile.overlap_mm)
            self.overlap_mode_var.set(normalize_overlap_mode(profile.overlap_mode))
            self.overlap_marks_var.set(profile.overlap_marks)
            self.overlap_mark_opacity_var.set(profile.overlap_mark_opacity)
            self._show_panel_widths(profile.panel_widths)
            self._show_height(profile.height_mm)
            self.dpi_var.set(profile.dpi)
            self.color_mode_var.set(profile.color_mode)
            self.icc_mode_var.set(profile.icc_mode)
            self.icc_profile_var.set(profile.icc_profile_path)
            self.rendering_intent_var.set(profile.rendering_intent)
            self.format_var.set(profile.export_format)
            self.export_mode_var.set(profile.export_mode)
            self.preserve_vectors_var.set(profile.preserve_vectors)
            self.fit_mode_var.set(profile.vector_fit_mode)
            if profile.pending_panel_count is not None:
                self.panel_count_var.set(profile.pending_panel_count)
            self._src_w_mm = profile.original_width_mm
            self._src_h_mm = profile.original_height_mm
            self._src_ar = (self._src_w_mm / self._src_h_mm) if self._src_w_mm and self._src_h_mm else None
            if refresh_image:
                self._load_preview_image(Path(profile.file_path), profile.source_page_index)
        finally:
            self._syncing = False
            self._loading_profile = False
        self._set_settings_enabled(True)
        self._sync_format_controls()
        self._update_preview()

    def _load_preview_image(self, p: Path, page_index: int = 0):
        request = PreviewRequest(self._active_iid, p, int(page_index))
        self._preview_request = request
        self._bg_preview_im = None
        self._bg_preview_tk = None

        def work():
            if request != self._preview_request:
                return
            try:
                with PDF_OPERATION_LOCK:
                    if request != self._preview_request:
                        return
                    revision = source_stamp(p)
                    with (
                        open_pdf_robust(p) as doc,
                        printable_page(doc, page_index) as (print_doc, print_index),
                        checked_png_page(
                            print_doc.load_page(print_index), p, lambda: request != self._preview_request,
                        ) as (page, _),
                    ):
                        rect = page.rect
                        source = SourcePage.from_page(revision, page, doc.page_count)
                        if PIL_AVAILABLE:
                            max_dim_pt = max(float(rect.width), float(rect.height)) or 1.0
                            scale = preview_render_scale(max_dim_pt)
                            pix = print_pixmap(page, matrix=fitz.Matrix(scale, scale), alpha=False)
                            image = pixmap_to_pil(pix)
                        else:
                            image = None
                    check_source(p, revision, check_content=False)
                    request.source = source
                error = None
            except ExportCancelled:
                # A newer preview superseded this request during PNG validation.
                return
            except Exception as exc:
                _logger.exception("Preview worker failed for %s, page %d", p, page_index + 1)
                image = None
                error = error_message(exc)
            self._export_events.put(("preview_ready", request, image, error))

        try:
            threading.Thread(target=work, name="Artwork preview", daemon=True).start()
        except RuntimeError as exc:
            self._export_events.put(("preview_ready", request, None, error_message(exc)))

    def _save_selected_profile_settings(self):
        if self._loading_profile or self._export_running:
            return
        profile = self._profiles.get(self._active_iid)
        if not profile:
            return
        previous = replace(profile)
        profile.panel_widths = self._panel_widths.exact
        profile.height_mm = self._height_exact
        profile.bleed_mm = self.bleed_var.get()
        profile.overlap_mm = self.overlap_var.get()
        profile.overlap_mode = normalize_overlap_mode(self.overlap_mode_var.get())
        profile.overlap_marks = self.overlap_marks_var.get()
        profile.overlap_mark_opacity = self.overlap_mark_opacity_var.get()
        profile.dpi = self.dpi_var.get()
        profile.color_mode = self.color_mode_var.get()
        profile.icc_mode = self.icc_mode_var.get()
        profile.icc_profile_path = self.icc_profile_var.get()
        profile.rendering_intent = self.rendering_intent_var.get()
        profile.export_format = self.format_var.get()
        profile.export_mode = self.export_mode_var.get()
        if not core_is_pdf_preserve_mode(profile.export_mode) and profile.export_format.upper() in {"PDF", "JPG", "TIFF"}:
            profile.raster_export_format = profile.export_format.upper()
        profile.apply_export_mode_rules()
        if profile != previous:
            profile.mark_edited()
        self._update_profile_row(self._active_iid)
        self._schedule_recovery_save()

    def on_reset_size(self):
        if self._export_running:
            return
        profile = self._profiles.get(self._active_iid)
        if not profile or not profile.reset_size_to_original():
            return
        self._loading_profile = True
        self._syncing = True
        try:
            self._show_panel_widths(profile.panel_widths)
            self._show_height(profile.height_mm)
        finally:
            self._syncing = False
            self._loading_profile = False
        self._update_profile_row(self._active_iid)
        self._schedule_recovery_save()
        self._update_preview()

    def _show_panel_widths(self, text):
        self._width_undo.clear()
        self._width_redo.clear()
        self._width_edit = None
        self._panel_widths = PanelWidthText.from_saved(text)
        self.widths_var.set(self._panel_widths.display)

    def _capture_width_edit(self, index, proposed):
        # A variable trace alone cannot distinguish deletion of the first
        # or last in a run of identical labels.
        self._width_edit = (int(index), proposed)
        return True

    def _restore_width_edit(self, history, reverse):
        if history and self.widths_entry.instate(["!disabled"]):
            reverse.append(self._panel_widths)
            self._panel_widths = history.pop()
            self.widths_var.set(self._panel_widths.display)
            self.widths_entry.icursor("end")
        return "break"

    def _copy_widths(self, *, cut):
        entry = self.widths_entry
        if entry.selection_present():
            first, last = entry.index("sel.first"), entry.index("sel.last")
            text = self._panel_widths.selection(first, last)
            try:
                entry.clipboard_clear()
                entry.clipboard_append(text)
            except tk.TclError:
                self.status_var.set("Could not copy panel widths.")
                return "break"
            if cut and entry.instate(["!disabled"]):
                entry.delete(first, last)
        return "break"

    def _paste_widths(self, _event):
        entry = self.widths_entry
        if entry.instate(["disabled"]):
            return "break"
        try:
            text = entry.clipboard_get()
        except tk.TclError:
            return "break"
        if not text:
            return "break"
        if entry.selection_present():
            first, last = entry.index("sel.first"), entry.index("sel.last")
        else:
            first = last = entry.index("insert")
        current = self._panel_widths
        if first == 0 and last == entry.index("end"):
            # Clipboard values are authoritative even when two layouts have
            # identical rounded labels. Copy already carries exact values.
            updated = PanelWidthText.from_saved(text)
            cursor = "end"
        else:
            # Native Tk replacement sends separate delete and insert events.
            # Apply both to the spans before committing one edit to history.
            prefix, suffix = current.display[:first], current.display[last:]
            remaining = current.edited(prefix + suffix, index=first)
            updated = remaining.edited(prefix + text + suffix, index=first)
            cursor = first + len(text)
        if updated != current:
            self._record_width_edit(updated)
            self.widths_var.set(self._panel_widths.display)
        entry.selection_clear()
        entry.icursor(cursor)
        return "break"

    def _record_width_edit(self, updated):
        self._width_undo.append(self._panel_widths)
        self._panel_widths = updated
        self._width_redo.clear()

    def _on_widths_changed(self, *_):
        text = self.widths_var.get()
        edit, self._width_edit = self._width_edit, None
        if text != self._panel_widths.display:
            if edit is None or edit[1] != text or edit[0] < 0:
                self._width_undo.clear()
                self._width_redo.clear()
                self._panel_widths = PanelWidthText(text, text)
            elif (
                not self._panel_widths.display and len(text) > 1
                and self._width_undo and text == self._width_undo[-1].display
            ):
                # Preserve exact splits on direct reinsertion of cleared labels.
                self._record_width_edit(self._width_undo[-1])
            else:
                self._record_width_edit(self._panel_widths.edited(text, index=edit[0]))
        try:
            self._width_count = len(parse_widths_list(self._panel_widths.exact))
        except ValueError:
            # The text may be incomplete while the user is typing.
            self._width_count = None
        self.panel_count_var.set("" if self._width_count is None else str(self._width_count))
        self._save_selected_profile_settings()
        if self._preview_edge_drag and self._panel_widths.exact == self._preview_edge_drag["expected_widths"]:
            # Keep each edit in the job, but paint just the latest seam position.
            self._queue_preview_frame()
            return
        self._update_preview()

    def _show_height(self, text):
        self._height_exact = text
        try:
            height = float(text)
        except ValueError:
            height = math.nan
        self.height_var.set(format_panel_label(height) if math.isfinite(height) else text)

    def _on_height_changed(self, *_):
        if self._loading_profile:
            return
        self._height_exact = self.height_var.get()
        self._save_selected_profile_settings()
        self._update_preview()

    def _on_profile_setting_changed(self, *_):
        if self._loading_profile:
            return
        self._save_selected_profile_settings()
        self._sync_format_controls()
        self._update_preview()

    def _queue_preview_frame(self, _event=None):
        if _event is not None:  # Canvas <Configure> changes the drag coordinate system.
            self._cancel_seam_drag()
        # Resize, wheel and drag events can arrive faster than Tk repaints.
        # Never capture artwork or geometry here. Both can change before idle.
        if self._preview_frame_after_id is None:
            self._preview_frame_after_id = self.after_idle(self._paint_preview_frame)

    def _paint_preview_frame(self):
        self._preview_frame_after_id = None
        self._update_preview(interactive=True)

    def _settle_preview(self):
        self._preview_settle_after_id = None
        self._update_preview()

    def _preview_fit(self):
        self._cancel_seam_drag()
        self._preview_drag = None
        self._preview_zoom = 1.0
        self._preview_pan = [0.0, 0.0]
        self._update_preview()

    def _preview_zoom_by(self, factor: float, anchor=None):
        zoom = max(0.25, min(8.0, self._preview_zoom * factor))
        if zoom == self._preview_zoom:
            return
        # Zoom around the pointer, or the viewport center for toolbar buttons.
        # Derive this from the latest intent, even between two painted frames.
        dx = dy = 0
        if anchor is not None:
            dx = anchor.x - self.preview_canvas.winfo_width() / 2
            dy = anchor.y - self.preview_canvas.winfo_height() / 2
        ratio = zoom / self._preview_zoom
        px, py = self._preview_pan
        self._preview_pan = [dx + (px - dx) * ratio, dy + (py - dy) * ratio]
        self._preview_zoom = zoom
        if drag := self._preview_edge_drag:
            # Transform the original grab point along with the artwork. Motion
            # events can arrive before Tk has painted the new zoom level.
            pivot = anchor.x if anchor is not None else self.preview_canvas.winfo_width() / 2
            drag["start_x"] = pivot + (drag["start_x"] - pivot) * ratio
            drag["scale"] *= ratio
        if self._preview_drag and anchor is not None:
            self._preview_pan_start(anchor)
        self._queue_preview_frame()

    def _preview_mousewheel(self, event):
        # Precision wheels can send a fraction or multiple of a Windows notch.
        if event.delta:
            notches = event.delta if sys.platform == "darwin" else event.delta / 120
            self._preview_zoom_by(1.12 ** max(-32, min(32, notches)), event)

    def _preview_pan_start(self, event):
        self._cancel_seam_drag()
        self._preview_drag = (event.x, event.y, self._preview_pan[0], self._preview_pan[1])

    def _preview_pan_move(self, event):
        if not self._preview_drag:
            return
        x0, y0, pan_x, pan_y = self._preview_drag
        self._preview_pan = [pan_x + event.x - x0, pan_y + event.y - y0]
        self._queue_preview_frame()

    def _preview_pan_release(self, event=None):
        if not self._preview_drag:
            return
        if event is not None:
            self._preview_pan_move(event)
        self._preview_drag = None
        self._update_preview()

    def _preview_screen_to_mm(self, x: float, y: float) -> tuple[float, float] | None:
        view = self._preview_view or {}
        scale = view.get("scale")
        if not scale:
            return None
        return ((x - view["x0"]) / scale, (y - view["y0"]) / scale)

    def _find_preview_edge_target(self, event, tolerance_px: int = 8):
        if self._export_running:
            return None
        view = self._preview_view or {}
        if not view or not self._preview_edge_targets:
            return None
        scale = view.get("scale") or 0
        if scale <= 0:
            return None
        # Include the triangular handles immediately above the artwork.
        if event.y < view["y0"] - 7 * self._ui_scale or event.y > view["y0"] + view["page_h_mm"] * scale:
            return None
        tolerance_px *= self._ui_scale
        best = None
        best_distance = tolerance_px + 1
        for target in self._preview_edge_targets:
            edge_x_px = view["x0"] + target["x_mm"] * scale
            distance = abs(event.x - edge_x_px)
            if distance <= tolerance_px and distance < best_distance:
                best = target
                best_distance = distance
        return best

    def _cancel_seam_drag(self):
        self._highlight_seam(None)
        if self._preview_edge_drag:
            self._preview_edge_drag = None
            self.preview_canvas.configure(cursor="")

    def _seam_layout(self):
        return (
            self._active_iid,
            self._height_exact,
            self.bleed_var.get(),
            self.overlap_var.get(),
            self.overlap_mode_var.get(),
        )

    def _preview_left_press(self, event):
        self._cancel_seam_drag()
        target = self._find_preview_edge_target(event)
        if not target or self._active_iid not in self._profiles:
            return None
        try:
            widths = parse_widths_list(self._panel_widths.exact)
            overlap = self.overlap_var.get().strip()
            overlap = (2 * float(self.bleed_var.get())) if overlap == "" else float(overlap)
        except ValueError:
            return None
        self._preview_edge_drag = {
            "layout": self._seam_layout(),
            "expected_widths": self._panel_widths.exact,
            "edge_index": target["edge_index"],
            "start_x": event.x,
            "scale": self._preview_view["scale"],
            "start_widths": widths,
            "min_width": max(1.0, max(0.0, overlap) + 0.01),
        }
        self._highlight_seam(target["edge_index"])
        return "break"

    def _preview_left_drag(self, event):
        drag = self._preview_edge_drag
        if not drag:
            return None
        # Imports can switch the selection and keyboard edits can replace
        # this layout between two mouse events.
        if drag["layout"] != self._seam_layout() or drag["expected_widths"] != self._panel_widths.exact:
            self._cancel_seam_drag()
            return "break"
        delta_mm = (event.x - drag["start_x"]) / drag["scale"]
        try:
            widths = core_resize_adjacent_panel_widths(
                drag["start_widths"],
                drag["edge_index"],
                delta_mm,
                min_width_mm=drag["min_width"],
                clamp=False,
            )
        except (ValueError, IndexError):
            return "break"
        drag["expected_widths"] = format_panel_widths(widths)
        self._show_panel_widths(drag["expected_widths"])
        return "break"

    def _preview_left_release(self, _event=None):
        if not self._preview_edge_drag:
            return None
        self._preview_edge_drag = None
        self._save_selected_profile_settings()
        self._update_preview()
        self._preview_motion(_event) if _event is not None else self.preview_canvas.configure(cursor="")
        return "break"

    def _preview_motion(self, event):
        if self._preview_edge_drag:
            self.preview_canvas.configure(cursor="sb_h_double_arrow")
            return
        target = self._find_preview_edge_target(event)
        self._highlight_seam(target["edge_index"] if target else None)

    def _highlight_seam(self, index):
        if index == self._hover_seam:
            return
        self._hover_seam = index
        self._draw_active_seam(index)
        self.preview_canvas.configure(cursor="sb_h_double_arrow" if index is not None else "")

    def _draw_active_seam(self, index):
        cv = self.preview_canvas
        cv.delete("active_seam")
        view = self._preview_view
        if index is None or not view or index >= len(self._preview_edge_targets):
            return
        x = view["x0"] + self._preview_edge_targets[index]["x_mm"] * view["scale"]
        y = view["y0"]
        cv.create_line(x, y, x, y + view["page_h_mm"] * view["scale"],
                       fill=self._theme_tokens["preview_panel"], width=round(3 * self._ui_scale),
                       tags="active_seam")

    def _preview_leave(self, _event=None):
        if not self._preview_edge_drag:
            self._highlight_seam(None)

    def on_add_panel(self):
        if self._export_running or not self._profiles.get(self._active_iid):
            return
        try:
            widths = parse_widths_list(self._panel_widths.exact)
            widths = core_add_evenly_distributed_panel(widths)
        except ValueError as exc:
            messagebox.showerror("Cannot add panel", str(exc))
            return
        self._show_panel_widths(format_panel_widths(widths))
        self._save_selected_profile_settings()
        self._update_preview()

    def _on_panel_count_changed(self, *_):
        if self._loading_profile or self._export_running:
            return
        profile = self._profiles.get(self._active_iid)
        if not profile:
            return
        text = self.panel_count_var.get()
        try:
            count = int(text)
        except ValueError:
            count = None
        pending = text if count != self._width_count else None
        if profile.pending_panel_count != pending:
            profile.pending_panel_count = pending
            self._schedule_recovery_save()

    def _panel_counts_ready(self, iids):
        for iid in iids:
            profile = self._profiles[iid]
            if profile.pending_panel_count is None:
                continue
            # Return to the affected row without changing which jobs are checked.
            if iid != self._active_iid:
                self.files_tree.selection_set(iid)
                self.files_tree.focus(iid)
                self.files_tree.see(iid)
                self.on_tree_select()
            msg = f"{profile.file_name} has an unapplied panel count. Use Set to redistribute widths before exporting."
            self.status_var.set(msg)
            messagebox.showerror("Check panel count", msg)
            return False
        return True

    def _export_from_panel_count(self, _event):
        # The spinbox's plain Return binding redistributes the widths. Consume
        # Ctrl+Return here so neither Set nor the window binding also runs.
        selected = (iid for iid, profile in self._profiles.items() if profile.selected)
        if self._settings_enabled and not self._export_running and self._panel_counts_ready(selected):
            self.start_export_button.invoke()
        return "break"

    def on_set_panel_count(self):
        if self._export_running or not self._profiles.get(self._active_iid):
            return
        try:
            widths = parse_widths_list(self._panel_widths.exact)
            if not widths or any(width <= 0 for width in widths):
                raise ValueError("Panel widths must contain only positive numbers.")
            count = int(self.panel_count_var.get())
            redistributed = core_redistribute_panel_widths(sum(widths), count)
        except ValueError as exc:
            messagebox.showerror("Cannot set panel count", str(exc))
            return
        self._show_panel_widths(format_panel_widths(redistributed))
        self._save_selected_profile_settings()
        self._update_preview()

    # ---------- Preview ----------
    def _set_preview_summary(self, text, display=None):
        # Maintain a full description even on compact windows. The on-screen
        # line has a fixed height so resizing cannot bounce the artwork.
        if text != self.preview_var.get():
            self.preview_var.set(text)
        visible = text if display is None else display
        if visible != self._summary.get():
            self._summary.set(visible)

    def _preview_marks(self, panels, bleed, overlap, page_height, preserve):
        if not self.overlap_marks_var.get():
            return 0, ""
        try:
            opacity = parse_mark_opacity(self.overlap_mark_opacity_var.get())
        except ValueError:
            return 0, "Enter opacity 0–100%"
        if not opacity:
            return 0, "Marks off (0%)"
        if len(panels) < 2:
            return 0, "Marks need 2+ panels"
        if not bleed or not overlap:
            return 0, "Marks need bleed and overlap"
        fmt = self.format_var.get().strip().lower()
        if not preserve and fmt != "pdf":
            # Every panel has the same height, so only the widest panel
            # can limit the effective DPI for the entire artwork.
            size = mm_to_pt(max(p.outer_width for p in panels)), mm_to_pt(page_height)
            jpeg = fmt in ("jpg", "jpeg")
            try:
                dpi = int(self.dpi_var.get())
                if dpi <= 0:
                    return 0, "Check DPI for marks"
                if jpeg:
                    dpi, _ = choose_safe_raster_dpi([size], dpi, self.color_mode_var.get(), fmt, layout=panels)
                _, height = render_dimensions(*size, dpi)
                if not raster_mark_ranges(bleed, page_height, height, jpeg=jpeg):
                    return 0, "Marks skipped · Increase bleed or DPI"
            except (ValueError, OverflowError):
                return 0, "Check size and DPI for marks"
        return opacity, f"Marks {fmt_mm(mark_length_mm(bleed))} mm at {opacity}%"

    def _update_preview(self, *_, interactive=False):
        if self._loading_profile:
            return  # Profile and preset loading each issue one complete redraw.
        for name in ("_preview_frame_after_id", "_preview_settle_after_id"):
            if token := getattr(self, name):
                self._cancel_timer(token)
                setattr(self, name, None)
        self._zoom_label.set(f"{self._preview_zoom:.0%}")
        try:
            bleed = float(self.bleed_var.get())
            overlap = self.overlap_var.get().strip()
            overlap = (2 * bleed) if overlap == "" else float(overlap)
            height = float(self._height_exact)
        except ValueError:
            # Let the same validation handle missing, malformed and nonfinite values.
            bleed = overlap = height = math.nan
        try:
            widths = parse_widths_list(self._panel_widths.exact)
        except ValueError as exc:
            self._set_preview_summary(f"Invalid panel widths: {exc}")
            if hasattr(self, "preview_canvas"):
                self._render_preview_empty("Invalid panel widths", "Enter positive numbers separated by spaces or commas.")
            self._preview_view = None
            self._preview_edge_targets = []
            return

        if not widths:
            self._set_preview_summary("Target: -", "Wheel to zoom    ·    Middle-drag to pan    ·    Drag a seam to resize")
            if hasattr(self, "preview_canvas"):
                self._render_preview_empty("No artwork loaded", "Add files to the queue to see preview.")
            self._preview_view = None
            self._preview_edge_targets = []
            return

        if (
            not math.isfinite(bleed)
            or not math.isfinite(overlap)
            or not math.isfinite(height)
            or bleed < 0
            or overlap < 0
            or height <= 0
            or any(not math.isfinite(width) or width <= 0 for width in widths)
            or not finite_target_size(widths, height, bleed)
        ):
            self._set_preview_summary("Invalid dimensions. Use positive widths and height, with zero or positive bleed and overlap.")
            if hasattr(self, "preview_canvas"):
                self._render_preview_empty("Invalid artwork dimensions", "Check the widths, height, bleed and overlap.")
            self._preview_view = None
            self._preview_edge_targets = []
            return

        bleed_eff = max(0.0, bleed)
        overlap_mode = normalize_overlap_mode(self.overlap_mode_var.get())
        if len(widths) > 1 and overlap >= min(widths):
            self._set_preview_summary(
                f"Invalid overlap: {fmt_mm(overlap)} mm must be smaller than the narrowest panel ({fmt_mm(min(widths))} mm)."
            )
            self._render_preview_empty("Invalid panel overlap", "Reduce overlap or increase the narrowest panel width.")
            self._preview_view = None
            self._preview_edge_targets = []
            return
        panel_layout, total_w, overlap = core_compute_panel_layout(widths, bleed_eff, overlap, overlap_mode)
        n = len(panel_layout)
        fit_mode = "stretch"
        pv = core_is_pdf_preserve_mode(self.export_mode_var.get())
        page_h = compute_preview_page_height(total_w, height, bleed_eff, pv, fit_mode, self._src_w_mm, self._src_h_mm)

        if pv and fit_mode == "width":
            h_txt = "(auto by width)"
        else:
            h_txt = fmt_mm(page_h)

        w_txt = fmt_mm(total_w)
        scale_text = ""
        details = f"Bleed {fmt_mm(bleed_eff)} / Overlap {fmt_mm(overlap)} {overlap_mode}"
        parts = [f"{w_txt} × {h_txt} mm", f"{n} {'panel' if n == 1 else 'panels'}"]
        mark_opacity, marks_note = self._preview_marks(panel_layout, bleed_eff, overlap, page_h, pv)
        if marks_note:
            parts.append(marks_note)
        if self._src_w_mm and self._src_h_mm and self._src_w_mm > 0 and self._src_h_mm > 0 and height > 0:
            try:
                sx, sy, stretched = artwork_scale(widths, height, bleed_eff, self._src_w_mm, self._src_h_mm)
            except ValueError as exc:
                self._set_preview_summary(str(exc))
                self._render_preview_empty("Invalid artwork scale", str(exc))
                self._preview_view = None
                self._preview_edge_targets = []
                return
            warning = " - ASPECT STRETCH" if stretched else ""
            scale_text = f"   |   Scale X {sx:.1%} / Y {sy:.1%}{warning}"
            if stretched:
                parts.insert(1, f"Stretched   X {sx:.1%} / Y {sy:.1%}")
            else:
                parts.append(f"Scale {sx:.1%}")
        if self.preview_canvas.winfo_width() >= 685 * self._ui_scale:
            parts.append(details)
        if marks_note:
            details += f" / {marks_note}"
        self._set_preview_summary(
            f"Target: {w_txt} x {h_txt} mm   |   Panels: {n}   ({details}){scale_text}",
            "    ·    ".join(parts),
        )

        # Draw the visual preview on the canvas
        try:
            viewport = self._preview_viewport(page_h, total_w)
            cw, ch, scale = viewport
            # Keep at least a quarter of each axis in view, or the entire
            # artwork if it is narrower. Never accumulate unreachable pan.
            for axis, (window, span) in enumerate(((cw, total_w * scale), (ch, page_h * scale))):
                limit = (window + span) / 2 - min(span, window / 4)
                bounded = max(-limit, min(self._preview_pan[axis], limit))
                if bounded != self._preview_pan[axis]:
                    self._cancel_seam_drag()
                    self._preview_pan[axis] = bounded
            self._render_preview_canvas(
                panel_layout, bleed_eff, page_h, total_w, viewport=viewport, interactive=interactive,
                mark_opacity=mark_opacity,
            )
        except (tk.TclError, MemoryError, OverflowError) as exc:
            self._preview_view = None
            self._preview_edge_targets = []
            self._set_preview_summary(f"Preview unavailable: {error_message(exc)}")
            _logger.exception("Could not draw the panel preview")

    def _render_preview_empty(self, title: str, detail: str):
        self._preview_overlays = []
        if not hasattr(self, "preview_canvas"):
            return
        cv = self.preview_canvas
        self._highlight_seam(None)
        cv.delete("all")
        C = getattr(self, "_theme_tokens", get_theme(self.theme_var.get()).colors)
        cw = max(1, int(cv.winfo_width()))
        ch = max(1, int(cv.winfo_height()))
        empty = title == "No artwork loaded"
        if empty:
            title = "Drop artwork here" if DND_AVAILABLE else "Add artwork to begin"
            detail = "PDF, AI, TIFF, PNG or JPG   ·   Add files with Ctrl+O"
        cx, cy = cw / 2, ch / 2
        unit = self._ui_scale
        if empty and min(cw, ch) > 120 * unit:
            cv.create_rectangle(16, 16, cw - 16, ch - 16, outline=C["border_strong"], dash=(4, 5))
        if empty and min(cw, ch) >= 222 * unit:
            # Three deliberately separated print panels with a continuous ridge.
            top = cy - 83 * unit
            for i, (back, front) in enumerate((
                ((45, 28, 36), (52, 43, 47)),
                ((36, 18, 32), (47, 41, 46)),
                ((32, 25, 41), (46, 38, 53)),
            )):
                x = cx + (-73 + i * 50) * unit
                cv.create_rectangle(x, top, x + 46 * unit, top + 68 * unit, fill=C["card_bg"], outline="")
                if i == 2:
                    cv.create_oval(x + 7 * unit, top + 7 * unit, x + 20 * unit, top + 20 * unit,
                                   fill=C["preview_overlap"], outline="")
                for profile, ink in ((back, "accent"), (front, "selection_fg")):
                    cv.create_polygon(
                        x, top + profile[0] * unit, x + 23 * unit, top + profile[1] * unit,
                        x + 46 * unit, top + profile[2] * unit, x + 46 * unit, top + 68 * unit,
                        x, top + 68 * unit, fill=C[ink], outline="",
                    )
            cy += 24 * unit
        cv.create_text(cx, cy - 9 * unit, text=title, fill=C["text_primary"], font=(self._ui_bold, 14))
        cv.create_text(
            cx, cy + 10 * unit, anchor="n", text=detail, width=max(1, cw - 44), justify="center",
            fill=C["text_secondary"], font=(self._ui_face, 9),
        )

    def _place_preview_tile(self, x, y, draft):
        self.preview_canvas.create_image(x, y, image=self._bg_preview_tk, anchor="nw")
        if draft:
            self._preview_settle_after_id = self.after(90, self._settle_preview)

    def _draw_preview_background(self, x, y, width, height, cw, ch, *, interactive=False):
        """Scale only the visible part of the artwork, plus a small pan margin."""
        source = self._bg_preview_im
        x, y = round(x), round(y)
        width, height = max(1, round(width)), max(1, round(height))
        # These coordinates are pixels in the virtual zoomed page. The page
        # itself may be much larger than the screen and is never allocated.
        left, top = max(0, -x), max(0, -y)
        right, bottom = min(width, cw - x), min(height, ch - y)
        if left >= right or top >= bottom:
            self._bg_preview_tk = None
            return

        # The viewport can change without changing the scale or visible crop.
        key = (id(source), width, height)
        if self._bg_preview_tk is not None:
            cached_key, x1, y1, x2, y2, draft = self._preview_tile
            contains_crop = x1 <= left and y1 <= top and x2 >= right and y2 >= bottom
            if cached_key == key and contains_crop and (interactive or not draft):
                self._place_preview_tile(x + x1, y + y1, draft)
                return

        margin = 64
        x1, y1 = max(0, left - margin), max(0, top - margin)
        x2, y2 = min(width, right + margin), min(height, bottom + margin)
        box = (x1 * source.width / width, y1 * source.height / height,
               x2 * source.width / width, y2 * source.height / height)
        # Avoid filtering the entire source on every intermediate frame. The
        # exact crop is filtered once movement stops, even if the tile fits.
        method = Image.Resampling.NEAREST if interactive else Image.Resampling.BILINEAR
        tile = source.resize((x2 - x1, y2 - y1), resample=method, box=box)
        self._bg_preview_tk = ImageTk.PhotoImage(tile, master=self.preview_canvas)
        self._preview_tile = (key, x1, y1, x2, y2, interactive)
        self._place_preview_tile(x + x1, y + y1, interactive)

    def _preview_viewport(self, page_h_mm, total_w_mm):
        cw = max(1, self.preview_canvas.winfo_width())
        ch = max(1, self.preview_canvas.winfo_height())
        pad_y = min(round(24 * self._ui_scale), ch // 6)
        if total_w_mm <= 0 or page_h_mm <= 0 or cw <= 48 or ch <= 1:
            return cw, ch, 0
        scale = min((cw - 48) / total_w_mm, (ch - 2 * pad_y) / page_h_mm)
        return cw, ch, scale * self._preview_zoom

    def _render_preview_canvas(
        self, panel_layout, bleed_mm, page_h_mm, total_w_mm, *, viewport=None, interactive=False, mark_opacity=0,
    ):
        if not hasattr(self, "preview_canvas"):
            return
        cv = self.preview_canvas
        if not self._preview_edge_drag:
            self._highlight_seam(None)
        cv.delete("all")
        self._preview_overlays = []
        self._preview_view = None
        self._preview_edge_targets = []

        cw, ch, s = viewport or self._preview_viewport(page_h_mm, total_w_mm)
        unit = self._ui_scale
        if s <= 0:
            return

        # Theme colors
        C = getattr(self, "_theme_tokens", get_theme(self.theme_var.get()).colors)
        border = C.get("preview_border", C.get("border", "#888888"))
        accent = C.get("preview_panel", C.get("accent", "#4da3ff"))
        muted = C.get("preview_content", C.get("muted", "#b7b7b7"))
        overlap_fill = C.get("preview_overlap", "#f5b642")
        bleed_fill = C.get("preview_bleed", "#d64a4a")

        # Scale to fit and center
        x0 = (cw - total_w_mm * s) / 2.0 + self._preview_pan[0]
        y0 = (ch - page_h_mm * s) / 2.0 + self._preview_pan[1]
        self._preview_view = {
            "x0": x0,
            "y0": y0,
            "scale": s,
            "page_h_mm": page_h_mm,
            "total_w_mm": total_w_mm,
        }
        self._preview_edge_targets = [
            {"edge_index": idx, "x_mm": panel_layout[idx].content_right}
            for idx in range(max(0, len(panel_layout) - 1))
        ]

        def xx(mm):
            return x0 + mm * s

        def yy(mm):
            return y0 + mm * s

        # Background graphic (if available)
        if IMAGE_TK_AVAILABLE and self._bg_preview_im is not None:
            try:
                self._draw_preview_background(x0, y0, total_w_mm * s, page_h_mm * s, cw, ch, interactive=interactive)
            except (MemoryError, ValueError, OSError, tk.TclError) as exc:
                self._bg_preview_tk = None
                self._set_preview_summary(f"Artwork preview unavailable: {error_message(exc)}")
                _logger.warning("Could not draw background image: %s", error_message(exc))

        # Bleed bands
        if bleed_mm > 0:
            cv.create_rectangle(xx(0), yy(0), xx(bleed_mm), yy(page_h_mm), fill=bleed_fill, stipple="gray25", outline="")
            cv.create_rectangle(xx(max(0.0, total_w_mm - bleed_mm)), yy(0), xx(total_w_mm), yy(page_h_mm), fill=bleed_fill, stipple="gray25", outline="")
            cv.create_rectangle(xx(0), yy(0), xx(total_w_mm), yy(bleed_mm), fill=bleed_fill, stipple="gray25", outline="")
            cv.create_rectangle(xx(0), yy(max(0.0, page_h_mm - bleed_mm)), xx(total_w_mm), yy(page_h_mm), fill=bleed_fill, stipple="gray25", outline="")

        # Keep the full hit map, but send only visible guides to Tk.
        bottom = yy(page_h_mm)
        guides = [
            (xx(right.outer_left), xx(left.content_right), xx(left.outer_right))
            for left, right in pairwise(panel_layout)
            if xx(left.outer_right) >= 0 and xx(right.outer_left) <= cw
        ]
        dense = IMAGE_TK_AVAILABLE and len(guides) > 32
        if dense:
            self._draw_dense_guides(guides, cw, ch, y0, bottom, accent, overlap_fill)
        else:
            for start, _, end in guides:
                if end <= start:
                    continue
                cv.create_rectangle(
                    start, y0, end, bottom,
                    fill=overlap_fill,
                    stipple="gray25",
                    outline=overlap_fill,
                )

        # One page frame and one guide per seam. Repeatedly outlining whole
        # panels obscures narrow overlaps and overdraws the same edges.
        cv.create_rectangle(xx(0), yy(0), xx(total_w_mm), yy(page_h_mm), outline=border)
        if bleed_mm:
            cv.create_rectangle(
                xx(bleed_mm), yy(bleed_mm), xx(total_w_mm - bleed_mm), yy(page_h_mm - bleed_mm),
                outline=muted, dash=(3, 3),
            )
        for idx, panel in enumerate(panel_layout, 1):
            left, right = panel.content_left, panel.content_right
            span = (right - left) * s
            if xx(right) < 0 or xx(left) > cw:
                continue
            if span >= 30 * unit and y0 >= 22 * unit:
                label = f"Panel {idx}" if span >= 82 * unit else str(idx)
                if span >= 165 * unit:
                    label += f"   ·   {fmt_mm(right - left)} mm"
                cv.create_text(
                    xx((left + right) / 2), y0 - 12 * unit, text=label, tags=("panel_label",),
                    fill=C["text_primary"], font=(self._ui_bold, 9),
                )
            if dense or idx == len(panel_layout) or xx(right) > cw:
                continue
            x = xx(right)
            # A contrasting hairline stays legible on light and dark artwork.
            cv.create_line(x - 1, y0, x - 1, bottom, fill=C["primary_button_fg"])
            cv.create_line(x, y0, x, bottom, fill=accent,
                           tags=("seam", f"seam_{idx - 1}"))
            if span >= 25 * unit and y0 > 7 * unit:
                cv.create_polygon(x - 5 * unit, y0 - 6 * unit, x + 5 * unit, y0 - 6 * unit,
                                  x, y0, fill=accent, outline="")

        if self._preview_edge_drag:
            self._draw_active_seam(self._preview_edge_drag["edge_index"])
        length = mark_length_mm(bleed_mm) * s
        if mark_opacity and (y0 + length >= 0 or bottom - length <= ch):
            positions = []
            for i, panel in enumerate(panel_layout):
                if xx(panel.outer_right) < 0 or xx(panel.outer_left) > cw:
                    continue
                marks = panel_marks(panel_layout, i, bleed_mm, enabled=True, opacity_percent=mark_opacity)
                if marks:
                    positions.extend(xx(panel.outer_left + x) for x in marks.positions_mm)
            self._draw_preview_marks(
                [x for x in positions if 0 <= x <= cw], y0, bottom, length,
                cw, ch, s, mark_opacity,
            )

    def _draw_dense_guides(self, guides, cw, ch, top, bottom, accent, overlap):
        # A translucent strip retains every resolvable join without painting
        # over the entire artwork when several seams share a screen pixel.
        strip = Image.new("RGBA", (cw, 1))
        # Windows Tk builds an expensive clipping region for each run of
        # transparent pixels. Give the space between guides a single neutral
        # alpha step to keep that region rectangular. Preview only.
        first = max(0, round(guides[0][0]))
        last = min(cw, round(guides[-1][2]) + 1)
        strip.paste((128, 128, 128, 1), (first, 0, last, 1))
        tint = (*ImageColor.getrgb(overlap), 65)
        for left, _, right in guides:
            if right - left >= 1:
                strip.paste(tint, (max(0, round(left)), 0, min(cw, round(right)), 1))
        color = ImageColor.getrgb(accent)
        for i, (_, x, _) in enumerate(guides):
            pixel = round(x)
            if 0 <= pixel < cw:
                gap = min(x - guides[i - 1][1] if i else cw,
                          guides[i + 1][1] - x if i + 1 < len(guides) else cw)
                strip.putpixel((pixel, 0), (*color, max(25, min(220, round(gap * 24)))))
        self._put_preview_strip(strip, max(0, round(top)), min(ch, round(bottom)), "seam_guides")

    def _put_preview_strip(self, strip, start, end, tag):
        # Reuse the same short tile even on tall, zoomed-in displays.
        photo = None
        while start < end:
            height = min(256, end - start)
            if photo is None or photo.height() != height:
                tile = strip.resize((strip.width, height), Image.Resampling.NEAREST)
                photo = ImageTk.PhotoImage(tile, master=self.preview_canvas)
                self._preview_overlays.append(photo)
            self.preview_canvas.create_image(0, start, image=photo, anchor="nw", tags=tag)
            start += height

    def _draw_preview_marks(self, positions, top, bottom, length, cw, ch, scale, opacity):
        if not positions:
            return
        cv = self.preview_canvas
        if not IMAGE_TK_AVAILABLE or (self._bg_preview_im is None and len(positions) <= 64):
            # Keep geometric guides available before the artwork preview loads.
            for x in positions:
                for y1, y2 in ((top, top + length), (bottom - length, bottom)):
                    cv.create_line(x, y1, x, y2, fill="#ffffff", width=4 * self._ui_scale, tags="mark_backing")
                    cv.create_line(x, y1, x, y2, fill="#181818", width=2 * self._ui_scale, tags="overlap_mark")
            return

        # Composite a single row once, then stretch it vertically over the
        # visible ends. This avoids thousands of canvas items on dense layouts.
        strip = Image.new("RGBA", (cw, 1))
        for width, gray, alpha in mark_strokes(opacity):
            layer = Image.new("RGBA", strip.size)
            # Keep a two-pixel centerline at Fit without changing its alpha.
            pixels = max(1, round(width * max(scale, 10 * self._ui_scale)))
            ink = (gray * 255,) * 3 + (round(alpha * 255),)
            for x in positions:
                left = round(x - pixels / 2)
                layer.paste(ink, (left, 0, left + pixels, 1))
            strip.alpha_composite(layer)
        rows = max(1, round(length))
        for y in (round(top), round(bottom) - rows):
            self._put_preview_strip(strip, max(0, y), min(ch, y + rows), "overlap_mark")

    # ---------- Run ----------
    def _validate_profile_for_export(self, profile: ArtworkProfile):
        bleed_mm = float(profile.bleed_mm)
        widths_mm = parse_widths_list(profile.panel_widths)
        height_mm = float(profile.height_mm)
        overlap_txt = profile.overlap_mm.strip()
        overlap_mm = (2 * bleed_mm) if overlap_txt == "" else float(overlap_txt)
        preserve_vectors = core_is_pdf_preserve_mode(profile.export_mode)
        dpi_txt = profile.dpi.strip()
        try:
            dpi = int(dpi_txt) if dpi_txt else None
        except ValueError as exc:
            if preserve_vectors:
                dpi = None
            else:
                raise ValueError("DPI must be a whole number.") from exc
        values = validate_export_values(
            output_name=profile.file_name,
            bleed_mm=bleed_mm,
            widths_mm=widths_mm,
            height_mm=height_mm,
            overlap_mm=overlap_mm,
            overlap_mode=profile.overlap_mode,
            dpi=dpi,
            export_format=profile.export_format,
            preserve_vectors=preserve_vectors,
            color_mode=profile.color_mode,
        )
        if (
            not preserve_vectors
            and profile.icc_mode != "Off"
            and not profile.icc_profile_path.strip()
        ):
            raise ValueError("Choose a valid output ICC profile, or set ICC Handling to Off.")
        return ProfileExportValues(
            bleed_mm=values.bleed_mm,
            widths_mm=values.widths_mm,
            height_mm=values.height_mm,
            overlap_mm=values.overlap_mm,
            overlap_mode=values.overlap_mode,
            overlap_marks=profile.overlap_marks,
            overlap_mark_opacity=parse_mark_opacity(profile.overlap_mark_opacity) if profile.overlap_marks else 0,
            dpi=values.dpi,
            export_format=values.export_format,
            preserve_vectors=values.preserve_vectors,
            color_mode=values.color_mode,
            icc_mode=profile.icc_mode,
            icc_profile_path=profile.icc_profile_path,
            rendering_intent=profile.rendering_intent,
        )

    def _set_export_busy(self, busy: bool):
        self._export_running = busy
        if busy:
            self.progress.grid()
            self.start_export_button.grid_remove()
            self.cancel_export_button.grid()
        else:
            self.progress.grid_remove()
            self.cancel_export_button.grid_remove()
            self.start_export_button.grid()
        for control in self._queue_controls:
            control.configure(state="disabled" if busy else "normal")
        if hasattr(self, "start_export_button"):
            self.start_export_button.configure(state="disabled" if busy else "normal")
        if hasattr(self, "cancel_export_button"):
            self.cancel_export_button.configure(state="normal" if busy else "disabled")
        if hasattr(self, "retry_failed_button"):
            self.retry_failed_button.configure(state="disabled" if busy else "normal")
        if busy:
            self._cancel_seam_drag()
            self._set_settings_enabled(False)
        else:
            if self._deferred_preview is not None and self._deferred_preview is self._preview_request:
                self._accept_preview_source(self._deferred_preview)
            self._deferred_preview = None
            self._load_profile_into_settings(self._active_iid, refresh_image=False)
            for path, profiles, error, defaults, generation in self._deferred_imports:
                self._insert_imported_profiles(path, profiles, error, defaults, import_generation=generation)
            self._deferred_imports.clear()

    def on_cancel_export(self):
        if not self._export_running:
            return
        self._export_cancel_event.set()
        self.cancel_export_button.configure(state="disabled")
        self.status_var.set("Cancelling safely. A panel set already being published will finish.")

    def on_retry_failed(self):
        if self._export_running:
            return
        retry_iids = {
            iid for iid, profile in self._profiles.items()
            if profile.output_status in {"Error", "Source missing", "Cancelled", "Processing", "Interrupted", "Pending"}
        }
        if not retry_iids:
            messagebox.showinfo("Nothing to retry", "There are no failed or interrupted queue items.")
            return
        if not self._panel_counts_ready(retry_iids):
            return
        self._set_checked(self._profiles.keys() - retry_iids, False)
        self._set_checked(retry_iids, True)
        self.status_var.set(f"Ready to retry {len(retry_iids)} failed/interrupted job(s).")
        self.on_start()

    def _mark_jobs_interrupted(self, export_jobs, start_index: int):
        for pending in export_jobs[start_index:]:
            self._export_events.put(("job_state", pending.iid, "Interrupted", "pending"))

    @staticmethod
    def _inspect_output_plan(outdir, export_jobs, sources, check_cancelled):
        try:
            outdir.mkdir(parents=True, exist_ok=True)
            if not outdir.is_dir():
                raise ValueError(f"Output path is not a folder: {outdir}")
            with tempfile.NamedTemporaryFile(prefix=".artboard-cutter-write-test-", dir=outdir, delete=True):
                pass
        except OSError as exc:
            raise ValueError(f"Output folder is not writable: {outdir}\n{exc}") from exc

        plans = {}
        estimates = []
        profiles = {}
        for job in export_jobs:
            check_cancelled()
            values = job.values
            tiff_image = None
            if values.preserve_vectors and job.source_path.suffix.lower() in {".tif", ".tiff"}:
                _, tiff_image = inspect_lossless_tiff(job.source_path, job.page_index)
            elif values.preserve_vectors and job.source_path.suffix.lower() == ".png":
                tiff_image = inspect_lossless_png(job.source_path, job.page_index)
            paths = build_output_paths(
                outdir,
                validate_output_name(job.output_name),
                len(values.widths_mm),
                values.export_format,
                preserve_vectors=values.preserve_vectors,
            )
            plan = OutputPlan.capture(paths, cleanup_stale=True, check_cancelled=check_cancelled)
            if not values.preserve_vectors and values.icc_mode != "Off":
                path = Path(values.icc_profile_path).expanduser().absolute()
                if path not in profiles:
                    data, _, _ = read_output_profile(str(path), values.color_mode)
                    profiles[path] = (data, values.color_mode)
                data, mode = profiles[path]
                if mode != values.color_mode:
                    raise ValueError(f"The selected {mode} profile cannot also be used for {values.color_mode}: {path}")
                plan = replace(plan, icc_profile_bytes=data)
            plans[job.iid] = plan
            try:
                source_size_bytes = job.source_path.stat().st_size
            except OSError:
                source_size_bytes = None
            estimate = estimate_export_job(
                overlap_marks=values.overlap_marks and values.overlap_mark_opacity > 0,
                widths_mm=values.widths_mm,
                height_mm=values.height_mm,
                bleed_mm=values.bleed_mm,
                overlap_mm=values.overlap_mm,
                overlap_mode=values.overlap_mode,
                dpi=values.dpi,
                color_mode=values.color_mode,
                export_format=values.export_format,
                preserve_vectors=values.preserve_vectors,
                output_root=outdir,
                source_size_bytes=source_size_bytes,
                tiff_image=tiff_image,
                icc_size_bytes=len(plan.icc_profile_bytes or b""),
            )
            estimates.append((job.output_name, estimate))
        duplicates = find_duplicate_paths([path for plan in plans.values() for path in plan.final_paths])
        if duplicates:
            raise ValueError(
                f"Two selected jobs would write the same file:\n{duplicates[0]}\n"
                "Rename one of the queue items before exporting."
            )
        protect_sources(plans.values(), sources)
        return plans, estimates

    def _wait_for_preflight(self, operation):
        # Keep the same confirmation and recovery ordering while Tk processes
        # input and redraws. The worker reads only the frozen batch and paths.
        ready = tk.BooleanVar(master=self)
        result = queue.Queue()

        def run():
            try:
                result.put((operation(), None))
            except Exception as exc:
                _logger.debug("Preflight worker ended with an error", exc_info=True)
                result.put((None, exc))

        threading.Thread(target=run, name="Export preflight", daemon=True).start()
        self.after(1, self._poll_preflight, result, ready)
        self.wait_variable(ready)
        value, error = result.get_nowait()
        if error:
            raise error
        return value

    def _poll_preflight(self, result, ready):
        if result.empty():
            self.after(12, self._poll_preflight, result, ready)
        else:
            ready.set(True)

    def _confirm_current_artwork(self, jobs, pages):
        changes = []
        distortion = []
        missing = []
        for job in jobs:
            profile = self._profiles[job.iid]
            page = pages.get(job.iid)
            if page is None:
                profile.output_status, profile.validation_state = "Error", "error"
                self._update_profile_row(job.iid)
                missing.append(str(job.source_path))
                if pages:
                    # Skip stretch and change prompts for rows that cannot run.
                    continue
            elif profile.refresh_source(page):
                self._update_profile_row(job.iid)
                if job.iid == self._active_iid:
                    self._load_profile_into_settings(job.iid)
                self._schedule_recovery_save()
            if profile.source_changed:
                changes.append(f"{profile.file_name}  ({profile.original_size_label()})")
            values = job.values
            if profile.original_width_mm and profile.original_height_mm:
                sx, sy, stretched = artwork_scale(
                    values.widths_mm, values.height_mm, values.bleed_mm,
                    profile.original_width_mm, profile.original_height_mm,
                )
                if stretched:
                    distortion.append(f"{profile.file_name}: X {sx:.1%} / Y {sy:.1%}")
        if missing:
            self._schedule_recovery_save()
            paths = list(dict.fromkeys(missing))
            details = "\n".join(paths[:8])
            if len(paths) > 8:
                details += f"\n…and {len(paths) - 8} more."
            self.log_print("[ERROR] Missing source artwork:\n" + "\n".join(paths))
            if pages and not messagebox.askyesno(
                "Missing source artwork",
                f"{len(missing)} job(s) cannot run because source files are missing:\n\n{details}\n\n"
                f"Skip these jobs and continue with the other {len(pages)}? "
                "Restore the missing files and use Retry / Resume to export them.",
                default=messagebox.NO,
            ):
                raise PreflightCancelled("Export cancelled. Restore the missing source files and retry.")
        if changes and not messagebox.askyesno(
            "Source artwork changed",
            "These sources changed since import. Target dimensions were kept.\n\n"
            + "\n".join(changes[:8])
            + (f"\n…and {len(changes) - 8} more." if len(changes) > 8 else "")
            + "\n\nUse the updated artwork? Choose No to review the preview first.",
            default=messagebox.NO,
        ):
            raise PreflightCancelled("Export cancelled. Review the updated source artwork.")
        if distortion:
            preview = "\n".join(distortion[:8])
            if len(distortion) > 8:
                preview += f"\n...and {len(distortion) - 8} more"
            if not messagebox.askyesno(
                "Non-uniform artwork stretch",
                "The target proportions differ from the source, so these jobs will be stretched differently on X and Y:\n\n"
                f"{preview}\n\nContinue with the requested dimensions?",
            ):
                raise PreflightCancelled("Export cancelled before stretching artwork.")
        if not pages and missing:
            raise ValueError(f"Source file is missing: {missing[0]}\nRestore the source files and use Retry / Resume.")

    def _preflight_output_plan(self, outdir: Path, export_jobs, *, inspect_artwork=False):
        if not str(self.outdir_var.get()).strip():
            raise ValueError("Choose an output folder before exporting.")
        sources = {Path(profile.file_path) for profile in self._profiles.values()}
        sources.update(job.source_path for job in export_jobs)
        sources.update(map(Path, self._pending_import_paths))
        cancel = self._export_cancel_event if inspect_artwork else None

        def check_cancelled():
            if cancel is not None and cancel.is_set():
                raise PreflightCancelled("Export cancelled during preflight.")

        if inspect_artwork:
            pages = self._wait_for_preflight(partial(inspect_sources, export_jobs, check_cancelled))
            check_cancelled()
            self._confirm_current_artwork(export_jobs, pages)
            check_cancelled()
            export_jobs = tuple(job for job in export_jobs if job.iid in pages)
            prepare = partial(App._inspect_output_plan, outdir, export_jobs, sources, check_cancelled)
            plans, estimates = self._wait_for_preflight(prepare)
            plans = {
                job.iid: replace(plans[job.iid], source=(job.source_path, pages[job.iid].revision))
                for job in export_jobs
            }
        else:
            plans, estimates = App._inspect_output_plan(outdir, export_jobs, sources, check_cancelled)
        check_cancelled()
        total_panels = sum(estimate.panel_count for _name, estimate in estimates)
        total_disk = sum(estimate.estimated_disk_bytes for _name, estimate in estimates)
        warnings = []
        combined_warning = combined_disk_space_warning([estimate for _name, estimate in estimates])
        if combined_warning:
            warnings.append(combined_warning)
            self.log_print(f"[PREFLIGHT] {combined_warning}")
        affected = {}
        for name, estimate in estimates:
            self.log_print(f"[PREFLIGHT] {name}: " + "; ".join(estimate.summary_lines()))
            for warning in estimate.warnings:
                affected.setdefault(warning, []).append(name)
        for warning, names in affected.items():
            label = names[0] if len(names) == 1 else f"{len(names)} jobs"
            warnings.append(f"{label}: {warning}")
        details = [
            f"Output folder: {outdir.absolute()}",
            f"Jobs: {len(estimates)}   Panels: {total_panels}",
            f"Estimated output space: {format_bytes(total_disk)}",
        ]
        if len(estimates) == 1 and estimates[0][1].assembled_width_note:
            name, estimate = estimates[0]
            details.append(f"{name}: {estimate.assembled_width_note}")
        if warnings:
            details.extend(["", *warnings[:8]])
            if len(warnings) > 8:
                details.append(f"See the Activity Log for {len(warnings) - 8} more warning(s).")
        if not messagebox.askyesno(
            "Export preflight",
            "\n".join(details) + "\n\nContinue with export?",
        ):
            raise PreflightCancelled("Export cancelled during preflight.")
        changes = []
        for plan in plans.values():
            changes.extend(f"Replace  {rev.path.name}" for rev in plan.existing)
            changes.extend(f"Delete  {rev.path.name}" for rev in plan.stale)
        for start in range(0, len(changes), 12):
            page = changes[start:start + 12]
            if not messagebox.askyesno(
                "Approve file changes?",
                f"Files {start + 1}-{start + len(page)} of {len(changes)} in {outdir}\n\n"
                + "\n".join(page)
                + "\n\nExtra numbered files may be unrelated artwork. Approve these changes?",
                default=messagebox.NO,
            ):
                raise PreflightCancelled("Export cancelled. No files were changed.")
        return plans

    def _ui_event_batch(self):
        """Share the Tk thread with input and repaint work during busy exports."""
        deadline = monotonic() + 0.008
        messages = []
        for index in range(128):
            try:
                event = self._export_events.get_nowait()
            except queue.Empty:
                break
            kind = event[0] if event else None
            if kind == "log" and len(event) == 2 and isinstance(event[1], str):
                messages.append(event[1])
            else:
                # Progress ticks only update the bar. Flush text before any
                # callback that might read or append to the activity log.
                if messages and kind != "progress":
                    yield ("log", "\n".join(messages))
                    messages.clear()
                yield event
            # Check after imports and every few events so short sequences
            # such as a failed callback followed by completion stay together.
            if (kind == "import_ready" or (index + 1) % 32 == 0) and monotonic() >= deadline:
                break
        if messages:
            yield ("log", "\n".join(messages))

    def _poll_export_events(self):
        self._poll_after_id = None
        if self._destroyed:
            return
        state_changed = False
        try:
            for event in self._ui_event_batch():
                try:
                    if event[0] == "job_state":
                        state_changed = True
                    self._handle_export_event(event)
                except Exception as exc:
                    # One failed callback must not strand the event that unlocks the UI.
                    _logger.exception("Background UI action failed")
                    if not self._destroyed:
                        self.log_print(f"[WARN] Background UI action failed: {error_message(exc)}")
                if self._destroyed:
                    return
            if state_changed:
                self._write_recovery_session(background=True)
            if self._save_job_after_imports and not self._pending_import_paths and not self._export_running:
                self.on_save_job()
        finally:
            if not self._destroyed:
                delay = 50 if self._export_events.empty() else 1
                self._poll_after_id = self.after(delay, self._poll_export_events)

    def _accept_preview_source(self, request):
        profile = self._profiles.get(request.iid)
        if not profile or profile.source_revision.partition("|")[0] == request.source.revision:
            return False
        changed = profile.refresh_source(request.source)
        self._update_profile_row(request.iid)
        self._schedule_recovery_save()
        if changed:
            self.status_var.set("Source changed. Check the updated preview and target dimensions.")
        return True

    def _handle_export_event(self, event):
        kind = event[0]
        if kind == "log":
            self.log_print(event[1])
        elif kind == "call":
            event[1]()
        elif kind == "import_ready":
            _, import_generation, path, profiles, error, defaults = event
            if self._active_import == (import_generation, path):
                self._active_import = None
                self._dispatch_import()
            self._insert_imported_profiles(
                path,
                profiles,
                error,
                defaults,
                import_generation=import_generation,
            )
        elif kind == "preview_ready":
            _, request, image, error = event
            if request == self._preview_request:
                self._bg_preview_im = image
                self._bg_preview_tk = None
                if isinstance(request, PreviewRequest) and request.source:
                    if self._export_running:
                        self._deferred_preview = request
                    elif self._accept_preview_source(request) and request.iid == self._active_iid:
                        self._load_profile_into_settings(request.iid, refresh_image=False)
                if error:
                    self.log_print(f"[WARN] Could not render preview: {request.path} ({error})")
                self._update_preview()
        elif kind == "status":
            self.status_var.set(event[1])
        elif kind == "job_state":
            _, iid, output_status, validation_state = event
            profile = self._profiles.get(iid)
            if profile:
                profile.output_status = output_status
                profile.validation_state = validation_state
                if output_status == "Done":
                    profile.source_changed = False
                self._update_profile_row(iid)
        elif kind == "progress":
            self.progress["value"] = event[1]
        elif kind in {"done", "cancelled"}:
            _, count, errors, outdir = event
            self._active_output_plans = {}
            self._set_export_busy(False)
            self._export_thread = None
            if kind == "cancelled":
                message = f"Cancelled. {count} succeeded, {errors} failed. Completed outputs: {outdir}"
            else:
                message = f"Done. {count} succeeded, {errors} failed. Outputs: {outdir}"
            self.log_print("")
            self.log_print(message)
            self.status_var.set(message)
            if self._close_after_export:
                self._close_with_recovery()

    def on_start(self):
        if self._export_running:
            return
        if not self._finish_name_edit():
            return
        self._save_selected_profile_settings()
        checked_items = [(iid, p) for iid, p in self._profiles.items() if p.selected]
        if not checked_items:
            msg = "Tick the checkbox next to the file(s) you want to process."
            self.status_var.set(msg)
            messagebox.showwarning("No files selected", msg)
            return
        if not self._panel_counts_ready(iid for iid, _ in checked_items):
            return

        # A modal preflight prompt can dispatch an earlier Get Names callback.
        # Invalidate it before taking the immutable worker snapshot.
        self._name_generation += 1
        export_jobs = []
        try:
            for iid, profile in checked_items:
                values = self._validate_profile_for_export(profile)
                export_jobs.append(
                    PendingExportJob(
                        iid=iid,
                        source_path=Path(profile.file_path),
                        output_name=profile.file_name,
                        page_index=profile.source_page_index,
                        values=values,
                    )
                )
                profile.validation_state = "valid"
                self._update_profile_row(iid)
        except (ValueError, OSError, RuntimeError, OverflowError) as exc:
            msg = error_message(exc)
            self.status_var.set(msg)
            messagebox.showerror("Invalid parameters", msg)
            return

        self._export_cancel_event.clear()
        self._close_after_export = False
        self.progress["value"] = 0
        self.progress["maximum"] = len(export_jobs)
        self._set_export_busy(True)
        self.status_var.set("Checking artwork and existing outputs…")
        try:
            outdir = Path(self.outdir_var.get()).expanduser().absolute()
            plans = self._preflight_output_plan(outdir, tuple(export_jobs), inspect_artwork=True)
            if self._export_cancel_event.is_set():
                raise PreflightCancelled("Export cancelled during preflight.")
            export_jobs = [job for job in export_jobs if job.iid in plans]
            self.progress["maximum"] = len(export_jobs)
            # Only mark live rows Pending after a matching checkpoint is durable.
            failure = self._write_recovery_session(pending_iids={job.iid for job in export_jobs})
            if failure:
                raise RuntimeError(f"Could not save session recovery.\n\n{failure}")
            self._save_settings()
            self._active_output_plans = plans
            for iid, profile in checked_items:
                if iid not in plans:
                    continue
                profile.output_status = "Pending"
                self._update_profile_row(iid)
            self.status_var.set(f"Exporting {len(export_jobs)} file(s)...")
            self._launch_export(export_jobs, plans, outdir, preflight_errors=len(checked_items) - len(export_jobs))
        except Exception as exc:
            _logger.debug("Export stopped before the worker could start", exc_info=True)
            self._export_thread = None
            self._active_output_plans = {}
            failed_to_start = False
            for iid, profile in checked_items:
                if profile.output_status == "Pending":
                    profile.output_status = "Interrupted"
                    profile.validation_state = "pending"
                    self._update_profile_row(iid)
                    failed_to_start = True
            self._set_export_busy(False)
            if failed_to_start:
                self._write_recovery_session()
            message = error_message(exc)
            self.status_var.set(message)
            if not isinstance(exc, PreflightCancelled):
                messagebox.showerror("Cannot start export", message)
            if self._close_after_export:
                self._close_with_recovery()

    def _launch_export(self, export_jobs, plans, outdir, *, preflight_errors=0):
        def work():
            count = 0
            errors = preflight_errors
            cancelled = False
            for job_index, job in enumerate(export_jobs):
                i = job_index + 1
                if self._export_cancel_event.is_set():
                    cancelled = True
                    self._mark_jobs_interrupted(export_jobs, job_index)
                    break
                values = job.values
                plan = plans[job.iid]
                try:
                    self._export_events.put(("job_state", job.iid, "Processing", "valid"))
                    self._export_events.put(("status", f"Processing {job.output_name} ({i}/{len(export_jobs)})"))
                    process_file(
                        job.source_path,
                        bleed_mm=values.bleed_mm,
                        widths_mm=values.widths_mm,
                        height_mm=values.height_mm,
                        overlap_mm=values.overlap_mm,
                        overlap_mode=values.overlap_mode,
                        overlap_marks=values.overlap_marks,
                        overlap_mark_opacity=values.overlap_mark_opacity,
                        dpi=values.dpi,
                        output_root=outdir,
                        export_fmt=values.export_format,
                        preserve_vectors=values.preserve_vectors,
                        vector_fit_mode="stretch",
                        page_index=job.page_index,
                        output_name=job.output_name,
                        output_plan=plan,
                        overwrite=bool(plan.existing),
                        cleanup_stale=bool(plan.stale),
                        cancel_check=self._export_cancel_event.is_set,
                        color_mode=values.color_mode,
                        icc_mode=values.icc_mode,
                        icc_profile_path=values.icc_profile_path,
                        rendering_intent=values.rendering_intent,
                        log_cb=lambda message: self._export_events.put(("log", message)),
                    )
                    self._export_events.put(("job_state", job.iid, "Done", "valid"))
                    count += 1
                except ExportCancelled:
                    self._export_events.put(("job_state", job.iid, "Cancelled", "pending"))
                    self._mark_jobs_interrupted(export_jobs, job_index + 1)
                    cancelled = True
                    break
                except Exception as e:
                    # Isolate each job, including failures from third-party codecs.
                    _logger.exception("Export failed for %s", job.source_path)
                    errors += 1
                    self._export_events.put(("job_state", job.iid, "Error", "error"))
                    self._export_events.put(("log", f"[ERROR] {job.source_path}: {error_message(e)}"))
                finally:
                    self._export_events.put(("progress", i))
            self._export_events.put(("cancelled" if cancelled else "done", count, errors, outdir))

        self._export_thread = threading.Thread(target=work, daemon=False)
        self._export_thread.start()

def _check_packaged_pdf_fidelity(root: Path) -> None:
    """Exercise the packaged JPEG decoder and full-precision PDF placement."""
    from PIL import ImageOps

    large = root / "large.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=72000, height=57000)
        page.draw_rect((36000, 28500, 54000, 42750), color=None, fill=(1, 0, 0))
        # Use the bundled multi-segment CMYK profile, independent of printers.
        page.insert_image((0, 0, 100, 100), pixmap=fitz.Pixmap(fitz.csCMYK, 1, 1, bytes(4), False))
        profile = next(
            doc.xref_stream(i) for i in range(1, doc.xref_length())
            if doc.xref_get_key(i, "N") == ("int", "4")
        )
        doc.save(large)
    proof = process_file(large, 0, [pt_to_mm(57.5)], pt_to_mm(100), 0, 72, root / "proof", preserve_vectors=True)
    with fitz.open(proof.output_paths[0]) as doc:
        bounds = doc[0].get_drawings()[0]["rect"]
        if any(abs(a - b) > .0001 for a, b in zip(bounds, (28.75, 50, 43.125, 75), strict=True)):
            raise RuntimeError("Packaged PDF self-test changed a vector's position.")

    photo = root / "inks.jpg"
    image = Image.new("CMYK", (144, 72), (13, 39, 91, 45))
    image.paste((76, 21, 0, 255), (0, 0, 72, 72))
    exif = Image.Exif()
    exif[274] = 6
    image.save(photo, icc_profile=profile, exif=exif, dpi=(72, 72))
    panel = process_file(photo, 0, [25.4], 50.8, 0, 72, root / "proof", preserve_vectors=True)
    with fitz.open(panel.output_paths[0]) as doc, Image.open(photo) as original:
        ref = doc[0].get_images()[0][0]
        icc = int(doc.xref_get_key(ref, "ColorSpace")[1].split()[1])
        if doc.xref_stream_raw(ref) != photo.read_bytes() or doc.xref_stream(icc) != profile:
            raise RuntimeError("Packaged PDF self-test changed JPEG data or its ICC profile.")
        if doc[0].get_pixmap(colorspace=fitz.csCMYK).samples != ImageOps.exif_transpose(original).tobytes():
            raise RuntimeError("Packaged PDF self-test changed JPEG inks or orientation.")


def run_packaged_self_test() -> None:
    """Exercise Tk/DnD, TIFF codecs, ICC conversion and layered PDF placement."""
    root = BaseTk()
    try:
        root.withdraw()
        root.update_idletasks()
    finally:
        root.destroy()
    if not PIL_AVAILABLE:
        raise RuntimeError("Pillow is unavailable in the packaged application.")
    with tempfile.TemporaryDirectory(prefix="artboard-cutter-self-test-") as td:
        root = Path(td)
        _check_packaged_pdf_fidelity(root)
        source = root / "source.png"
        image = Image.new("RGB", (48, 32))
        for x in range(image.width):
            for y in range(image.height):
                image.putpixel((x, y), (x * 5 % 256, y * 7 % 256, (x + y) * 3 % 256))
        image.save(source)
        result = process_file(
            source,
            bleed_mm=0,
            widths_mm=[48],
            height_mm=32,
            overlap_mm=0,
            dpi=72,
            output_root=root / "out",
            export_fmt="tiff",
            output_name="self-test",
        )
        output = result.output_paths[0]
        with Image.open(output) as checked:
            checked.load()
            if checked.format != "TIFF" or checked.mode != "RGB":
                raise RuntimeError("Packaged TIFF self-test produced an invalid output.")

        marked = process_file(
            source, 4, [20, 20], 24, 6, 72, root / "marks", overlap_mode="Left",
            preserve_vectors=True, overlap_marks=True, overlap_mark_opacity=37,
        )
        for i, path in enumerate(marked.output_paths):
            with fitz.open(path) as pdf:
                page = pdf[0]
                trim = tuple(round(pt_to_mm(x), 3) for x in page.trimbox)
                if trim != ((4, 4, 24, 28) if i == 0 else (0, 4, 26, 28)):
                    raise RuntimeError("Packaged PDF lost the finished panel size or the join material.")
                strokes = page.get_drawings()
                if len(strokes) != (2 if i == 0 else 0):
                    raise RuntimeError("Packaged overlap marks appeared on the wrong panel.")
                if strokes:
                    ink = strokes[-1]
                    limits = sorted(
                        sorted(round(pt_to_mm(p.y), 3) for p in (a, b)) for _, a, b in ink["items"]
                    )
                    if limits != [[0, 2], [30, 32]] or abs(ink["stroke_opacity"] - 0.37) > 1e-6:
                        raise RuntimeError("Packaged overlap mark length, alignment or opacity changed.")

        import numpy as np
        import tifffile

        from src.artboard_cutter_core.verification import original_image_xref

        split = process_file(
            source, 0, [10.033] * 3, 2.54, 2, 300, root / "split", export_fmt="tiff", overlap_mode="Shared",
        )
        a, b, c = (tifffile.imread(path) for path in split.output_paths)
        if [im.shape[1] for im in (a, b, c)] != [130, 142, 131]:
            raise RuntimeError("Packaged TIFF panels used the wrong horizontal pixel grid.")
        if not np.array_equal(a[:, -23:], b[:, :23]) or not np.array_equal(b[:, -24:], c[:, :24]):
            raise RuntimeError("Packaged TIFF output lost registration across a join.")

        png = root / "transparent.png"
        rgba = np.array([[[97, 173, 81, 0], [97, 173, 81, 64], [19, 23, 67, 255]]], dtype=np.uint8)
        Image.fromarray(rgba).save(png)
        png_pdf = process_file(png, 0, [3], 1, 0, 72, root / "png", preserve_vectors=True)
        with fitz.open(png_pdf.output_paths[0]) as pdf:
            image_ref, mask = pdf[0].get_images()[0][:2]
            if pdf.xref_stream(image_ref) != rgba[..., :3].tobytes() or pdf.xref_stream(mask) != rgba[..., 3].tobytes():
                raise RuntimeError("Packaged Lossless PDF self-test changed PNG color or alpha samples.")

        jpeg_tiff = root / "jpeg-tables.tif"
        image.save(jpeg_tiff, compression="jpeg")
        jpeg_pdf = process_file(jpeg_tiff, 0, [48], 32, 0, 72, root / "jpeg", preserve_vectors=True)
        with fitz.open(jpeg_pdf.output_paths[0]) as pdf:
            ref = pdf[0].get_images()[0][0]
            if pdf.xref_stream(ref) != tifffile.imread(jpeg_tiff).tobytes():
                raise RuntimeError("Packaged Lossless PDF self-test changed JPEG-compressed TIFF pixels.")

        # These extensions load on demand. Test the frozen program's real
        # codec imports and exported samples, including the low byte.
        rng = np.random.default_rng(17)
        for codec in ("jpeg2000", "jpegxl", "jpegxr", "lerc", "lzma", "zstd", "deflate", "packbits", "lzw", "webp"):
            for depth in ((8,) if codec == "webp" else (8, 16)):
                samples = rng.integers(0, 1 << depth, size=(32, 32, 3), dtype=f"uint{depth}")
                fixture = root / f"{codec}-{depth}.tif"
                tifffile.imwrite(fixture, samples, photometric="rgb", compression=codec)
                panel = process_file(fixture, 0, [32], 32, 0, 72, root / "codecs", preserve_vectors=True)
                with fitz.open(panel.output_paths[0]) as pdf:
                    info = pdf[0].get_images()[0]
                    if info[4] != depth or pdf.xref_stream(info[0]) != samples.astype(f">u{depth // 8}").tobytes():
                        raise RuntimeError(f"Packaged {codec} TIFF changed {depth}-bit samples.")

        lossless_source = root / "lossless-source.tif"
        pixels = np.array([[[10, 20, 30], [40, 50, 60]]], dtype=np.uint8)
        tifffile.imwrite(lossless_source, pixels, photometric="rgb", compression="lzw", rowsperstrip=1)
        lossless_outputs = export_lossless_tiff_pdf(
            lossless_source,
            page_index=0,
            widths_mm=[2],
            height_mm=1,
            bleed_mm=0,
            overlap_mm=0,
            overlap_mode="shared",
            base_name="lossless-self-test",
            outdir=root / "lossless-out",
        )
        pdf = fitz.open(lossless_outputs[0])
        try:
            page = pdf.load_page(0)
            embedded = fitz.Pixmap(pdf, page.get_images(full=True)[0][0])
            if bytes(embedded.samples) != pixels.tobytes():
                raise RuntimeError("Packaged Lossless PDF self-test changed TIFF pixels.")
        finally:
            pdf.close()

        from PIL import ImageCms

        profile = root / "sRGB.icc"
        profile.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
        process_file(
            source, 0, [48], 32, 0, 72, root / "color", icc_mode="Convert", icc_profile_path=str(profile)
        )

        # A transparent key and its opaque neighbor share their high byte.
        # Exercise the bundled full-depth PNG decoder on the Raster path too.
        import struct
        import zlib

        import imagecodecs

        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        key = (18500, 8000, 41234)
        stripes = np.full((32, 96, 3), key, np.uint16)
        stripes[:, 32:64, 0] += 1
        stripes[:, 64:] = [65535, 0, 0]
        raw = imagecodecs.png_encode(stripes)
        metadata = chunk(b"iCCP", b"sRGB\0\0" + zlib.compress(profile.read_bytes()))
        metadata += chunk(b"tRNS", struct.pack(">3H", *key))
        keyed = root / "keyed.png"
        keyed.write_bytes(raw[:33] + metadata + raw[33:])
        result = process_file(
            keyed, 0, [96 * 25.4 / 72], 32 * 25.4 / 72, 0, 72, root / "color",
            icc_mode="Embed only", icc_profile_path=str(profile),
        )
        with fitz.open(result.output_paths[0]) as pdf:
            data = pdf.xref_stream(pdf[0].get_images()[0][0])
            colors = np.frombuffer(data, np.uint8).reshape(32, 96, 3)[16, [16, 48, 80]]
            if colors.tolist() != [[255, 255, 255], [72, 31, 161], [255, 0, 0]]:
                raise RuntimeError("Packaged Raster self-test changed PNG transparency.")

        lines = root / "lines.png"
        pattern = np.full((800, 300, 3), 255, np.uint8)
        pattern[[341, 685]] = 0
        Image.fromarray(pattern).save(lines)
        result = process_file(lines, 0, [25.4], 50.8, 0, 300, root / "lines", export_fmt="tiff")
        if np.flatnonzero(tifffile.imread(result.output_paths[0])[:, 150, 0] < 128).tolist() != [256, 514]:
            raise RuntimeError("Packaged TIFF self-test changed fine horizontal lines.")

        pixels16 = np.array([[[0, 1, 255], [256, 257, 258], [32768, 65534, 65535]]], dtype=np.uint16)
        for codec, order, tag in (("lzw", ">", None), ("deflate", "<", "unassalpha"), ("lzw", ">", "assocalpha")):
            source16 = root / f"lossless-16-{codec}-{tag}.tif"
            samples = pixels16
            if tag == "assocalpha":
                # The first strip uses workers. The short final strip is serial.
                opacity = np.arange(64 * 128, dtype=np.uint16).reshape(64, 128) * 8
                samples = np.stack((opacity, opacity // 2, opacity // 4, opacity), axis=2)
            elif tag:
                alpha = np.array([[[0], [32769], [65535]]], dtype=np.uint16)
                samples = np.concatenate([pixels16, alpha], axis=2)
            tifffile.imwrite(
                source16, samples, photometric="rgb", compression=codec, predictor=True,
                byteorder=order, extrasamples=tag, rowsperstrip=37, iccprofile=profile.read_bytes(),
            )
            result = process_file(source16, 0, [3], 1, 0, 72, root / "lossless-out", preserve_vectors=True)
            with fitz.open(result.output_paths[0]) as pdf:
                image, mask = pdf[0].get_images()[0][:2]
                original = original_image_xref(pdf, image)
                # The export verifier compares the embedded ICC profile. Decode
                # the tiny image stream too, since a pixmap discards the low byte.
                if (
                    pdf.xref_get_key(image, "BitsPerComponent") != ("int", "16")
                    or pdf.xref_stream(original) != samples[:, :, :3].astype(">u2").tobytes()
                ):
                    raise RuntimeError(f"Packaged Lossless PDF self-test changed 16-bit {codec} TIFF pixels.")
                if tag and (not mask or pdf.xref_stream(mask) != samples[:, :, 3].astype(">u2").tobytes()):
                    raise RuntimeError(f"Packaged Lossless PDF self-test changed 16-bit {tag} TIFF alpha.")
                if tag == "assocalpha":
                    original_mask = int(pdf.xref_get_key(original, "SMask")[1].split()[0])
                    display = np.empty_like(samples[:, :, :3])
                    display[:] = [65535, 32768, 16384]
                    display[0, 0] = 0
                    if (
                        pdf.xref_get_key(original, "DecodeParms/Predictor") != ("int", "15")
                        or pdf.xref_stream(original_mask) != pdf.xref_stream(mask)
                        or pdf.xref_stream(image) != display.astype(">u2").tobytes()
                    ):
                        raise RuntimeError("Packaged Lossless PDF self-test changed the transparency display copy.")

        layered = root / "layered.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            guide = doc.add_ocg("Guide", on=False)
            doc.xref_set_key(guide, "Usage/Print/PrintState", "/ON")
            doc.xref_set_key(
                doc.pdf_catalog(), "OCProperties/D/AS",
                f"[<< /Event /Print /Category [/Print] /OCGs [{guide} 0 R] >>]",
            )
            page.draw_rect((0, 0, 72, 72), color=None, fill=(1, 0, 0))
            page.draw_rect((72, 0, 144, 72), color=None, fill=(0, 0, 1), oc=guide)
            mark = page.add_rect_annot((12, 12, 24, 24))
            mark.set_colors(fill=(0, 1, 0))
            mark.set_flags(fitz.PDF_ANNOT_IS_PRINT)
            mark.update()
            page.set_rotation(90)
            doc.save(layered)
        result = process_file(layered, 0, [25.4], 50.8, 0, 72, root / "vector", preserve_vectors=True)
        with fitz.open(result.output_paths[0]) as pdf:
            pix = pdf[0].get_pixmap(alpha=False)
            if pix.pixel(36, 36) != (255, 0, 0) or pix.pixel(36, 108) != (255, 255, 255):
                raise RuntimeError("Packaged PDF self-test changed rotation or layer visibility.")
            if pix.pixel(54, 18) != (0, 255, 0):
                raise RuntimeError("Packaged PDF self-test lost a printable annotation.")
        result = process_file(layered, 0, [25.4], 50.8, 0, 72, root / "printed")
        with fitz.open(result.output_paths[0]) as pdf:
            if pdf[0].get_pixmap(alpha=False).pixel(36, 108) != (0, 0, 255):
                raise RuntimeError("Packaged Raster self-test omitted a print-only layer.")

        snapshot = new_snapshot_path(root / "session-recovery.artboard-job.json")
        lock = SnapshotLock(snapshot)
        try:
            save_job(snapshot, [ArtworkProfile(str(layered), output_status="Pending")])
            if load_job(snapshot)[0].output_status != "Pending":
                raise RuntimeError("Packaged recovery lost a pending job.")
            snapshot.unlink()
        finally:
            lock.close()


def main():
    try:
        get_logger("gui", filename="gui.log")
    except OSError as exc:
        _logger.warning("File logging unavailable: %s", exc)
    if "--self-test" in sys.argv:
        try:
            run_packaged_self_test()
        except Exception:
            _logger.exception("Packaged self-test failed")
            try:
                Path("packaged-self-test-error.log").write_text(traceback.format_exc(), encoding="utf-8")
            except OSError as exc:
                _logger.warning("Could not write self-test report: %s", exc)
            os._exit(1)
        os._exit(0)
    app = App(startup_job=startup_job_path(sys.argv[1:]))
    app.mainloop()


if __name__ == "__main__":
    main()
