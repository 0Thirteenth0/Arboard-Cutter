"""Saved jobs, per-window recovery and merge-on-save preferences."""
from __future__ import annotations

from dataclasses import replace
from functools import partial
from operator import attrgetter
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QInputDialog

from src.artboard_cutter_core.color_management import ICC_MODES, RENDERING_INTENTS
from src.artboard_cutter_core.jobs import (
    JOB_FILE_EXTENSION,
    default_recovery_job_path,
    is_job_file_path,
    load_job_document,
    load_recovery_job,
    save_job,
)
from src.artboard_cutter_core.modes import normalize_export_mode
from src.artboard_cutter_core.output_io import FileRevision
from src.artboard_cutter_core.recovery import (
    RecoveryWriter,
    SnapshotLock,
    is_snapshot_path,
    new_snapshot_path,
    snapshot_candidates,
)
from src.artboard_cutter_core.settings import (
    EXPORT_PRESET_FIELDS,
    SWITCHES,
    AppSettings,
    default_output_dir,
    load_settings,
    save_settings,
)

from .editor import EDIT_FIELDS

RECOVER = "Recover previous session?"
JOB_FILTER = "Artboard Cutter jobs (*.artboard-job *.artboard-job.json);;Legacy jobs (*.artboard-job.json)"

# All values here are immutable. Ignore probe metadata, preview and batch status.
_row_state = attrgetter("file_path", "source_page_index", "output_name", "selected", "canvas_position", "dismissed",
                        *EDIT_FIELDS)


def _job_state(rows, directory):
    return directory, tuple(map(_row_state, rows))


def defaults(source):
    """Use exactly the reusable fields, never artwork sizes, names or destinations."""
    values = {key: getattr(source, key) for key in EXPORT_PRESET_FIELDS}
    values["export_mode"] = normalize_export_mode(values["export_mode"])
    values["overlap_mode"] = "Left" if values["overlap_mode"].lower().startswith("left") else "Shared"
    values["export_format"] = {"JPEG": "JPG", "TIF": "TIFF"}.get(
        values["export_format"].upper(), values["export_format"].upper())
    for key, options in (("icc_mode", ICC_MODES), ("rendering_intent", RENDERING_INTENTS),
                         ("export_format", ("PDF", "JPG", "TIFF")), ("color_mode", ("RGB", "CMYK"))):
        if values[key] not in options:
            values[key] = options[0]
    return values


def read_job(path, *, recovery=False):
    profiles, folder = load_recovery_job(path) if recovery else load_job_document(path)
    legacy = recovery and any(p.output_status == "Processing" for p in profiles)
    present = {name: Path(name).is_file() for name in {p.file_path for p in profiles}}
    for p in profiles:
        if recovery and (p.output_status in {"Pending", "Processing"} or
                         (legacy and p.selected and p.output_status == "Ready")):
            p.output_status, p.validation_state = "Interrupted", "pending"
        # An offline source says nothing about whether the job needs printing.
        if not present[p.file_path]:
            p.validation_state = "missing"
        elif p.validation_state == "missing":
            p.validation_state = "pending"
    return profiles, folder


def _open_document(path, legacy):
    # A recovery file or arbitrary JSON opened via "All files" must never
    # become the implicit destination of a later keyboard save.
    named = is_job_file_path(path) and not is_snapshot_path(path, legacy) and not path.is_symlink()
    revision = FileRevision.read(path) if named else None
    rows, folder = read_job(path)
    if revision and not revision.matches(path):
        raise ValueError("The job changed while it was opening. Please open it again.")
    return rows, revision, folder if named else None


def _write_document(path, rows, expected, folder):
    save_job(path, rows, expected_revision=expected, output_dir=folder)
    return FileRevision.read(path)


class Session:
    def __init__(self, on_error):
        self.settings = load_settings()
        self.legacy = default_recovery_job_path()
        self.path = new_snapshot_path(self.legacy)
        self.lock = None
        self.writer = RecoveryWriter(on_error)

    def claim(self, path):
        lock = SnapshotLock(path)
        try:
            profiles, folder = read_job(path, recovery=True)
        except Exception:
            lock.close()
            raise
        return lock, profiles, folder

    def snapshot(self, profiles, pending_sources, folder, pending_keys=()):
        """Freeze all mutable fields on the UI thread before any filesystem work."""
        if not profiles:
            if self.lock:
                return partial(self.path.unlink, missing_ok=True)
            return None
        if self.lock is None:
            self.lock = SnapshotLock(self.path)
        rows = [replace(p, output_status="Pending") if k in pending_keys else replace(p)
                for k, p in profiles.items()]
        return partial(save_job, self.path, rows, pending_sources=tuple(pending_sources),
                       recovery_output_dir=str(folder or ""))

    def checkpoint(self, write):
        self.writer.flush()
        if write:
            write()

    def release(self, *, keep):
        self.writer.flush()
        if self.lock is not None:
            try:
                if not keep:
                    self.path.unlink(missing_ok=True)
            finally:
                self.lock.close()
                self.lock = None


class JobActions:
    """User-facing actions for saving jobs, presets and interrupted work."""

    job_folder = None  # where job dialogs start, when a booth is open in Boothworks

    def setup_session(self):
        self.session = Session(lambda text: self.workers.publish("log", text))
        self.recover_timer = QTimer(self, singleShot=True, interval=500)
        self.recover_timer.timeout.connect(self.save_recovery)
        self.save_after_imports = None
        self.job_revision = None
        self._saved_state = None
        self._saving = self._close_after_save = False
        self.job_busy = False

    def schedule_recovery(self):
        self.check_issues()
        if self._closing or self._checkpointing:
            return
        # Debounce typing. During a sustained import or print, record progress
        # periodically rather than moving the deadline on every completed row.
        if self.recover_timer.isActive() and (self._exporting or self.pending):
            return
        self.recover_timer.start()

    def snapshot(self, pending_keys=()):
        self.recover_timer.stop()
        return self.session.snapshot(self.profiles, self.pending, self.directory, pending_keys)

    def save_recovery(self):
        try:
            write = self.snapshot()
            if write:
                self.session.writer.submit(write)
        except (ValueError, RuntimeError, OSError) as exc:
            self.log(f"[WARN] Could not save session recovery: {exc}")

    def startup(self, job=None, files=()):
        """Read interrupted queues off the GUI thread, including network file checks."""
        if self._closing or self.profiles or self.pending or self.busy:
            return
        files = tuple(files)
        requested = job or (Path(files[0]) if files else None)
        self.job_busy = True
        self._enable()
        self._status("Checking for interrupted work…")

        def candidates():
            yield from snapshot_candidates(self.session.legacy)

        remaining = candidates()

        def find():
            for path in remaining:
                try:
                    return self.session.claim(path)
                except (BlockingIOError, PermissionError):
                    continue
                except (ValueError, OSError) as exc:
                    self.workers.publish("log", f"[WARN] Could not restore {path.name}: {exc}")
            return None

        def finish():
            self.job_busy = False
            self._enable()
            if self._closing:
                return
            if job:
                self.load_job_path(job)
            elif files:
                self.add_files(files)
            else:
                self._restore_status()

        def found(result, error):
            if error:
                self.log(f"[WARN] Cannot check for interrupted work: {error}")
            if not result:
                finish()
                return
            lock, profiles, folder = result
            if self._closing:
                lock.close()
                finish()
                return
            first, more = profiles[0].source_file_name, len(profiles) - 1
            what = f"{first} and {more} more were" if more else f"{first} was"
            message = (f"{what} open when Artboard Cutter stopped without saving. Bring {'them' if more else 'it'} back?\n\n"
                       + (f"Output folder: {folder}" if folder else "No output folder was chosen yet."))
            message += (f"\n\nNo opens {requested.name} and keeps this work for later." if requested else
                        "\n\nNo deletes this unsaved work.")
            try:
                if self.confirm(RECOVER, message):
                    self.session.lock, self.session.path = lock, lock.path
                elif not requested:
                    lock.path.unlink(missing_ok=True)
            except OSError as exc:
                self.log(f"[WARN] Could not discard recovery: {exc}")
            finally:
                if self.session.lock is not lock:
                    lock.close()
            if self.session.lock is not lock:
                if requested:
                    finish()
                else:
                    self.workers.start(find, found)
                return
            self.job_busy = False
            self.set_directory(Path(folder) if folder else None)
            self.replace_queue(profiles)
            self._status("Your unsaved work is back. Exports that stopped can go on with Retry / Resume.", temporary=True)

        self.workers.start(find, found)

    def _set_job_revision(self, revision, state=None):
        self.job_revision = revision
        self._saved_state = state
        self.setWindowTitle(f"{revision.path.name} — Artboard Cutter" if revision else "Artboard Cutter")

    def has_unsaved_changes(self):
        if self.pending or self.invalid_totals:
            return True
        if not self.profiles:
            return False
        return not self.job_revision or self._saved_state != _job_state(self.profiles.values(), self.directory)

    def save_before_close(self):
        self.save_job_dialog()
        # Cancelling the picker or failing validation must never arm a later save.
        self._close_after_save = self._saving or self.save_after_imports is not None

    def save_job_as(self):
        self.save_job_dialog(save_as=True)

    def save_job_dialog(self, *, save_as=False):
        if self.busy:
            return
        if self.canvas.editing_gesture:
            self._status("Release the mouse or press Esc before saving.", True, temporary=True)
            return
        if self.pending:
            self.save_after_imports = partial(self.save_job_dialog, save_as=save_as)
            self._status("Waiting for imports before saving…")
            return
        if not self.profiles:
            self.warn("Empty queue", "Add artwork before saving a job.")
            return
        current = self.job_revision
        if current and not save_as:
            self.save_job_path(current.path, expected=current)
            return
        name = current.path.name if current else "Artwork.artboard-job"
        try:
            folder = (self.job_folder or self.directory or default_output_dir()).expanduser().absolute()
            # A native Windows dialog falls back to the process directory
            # when the proposed parent does not exist yet.
            folder.mkdir(parents=True, exist_ok=True)
        except (OSError, RuntimeError, ValueError):
            folder = Path.home()
        title = "Save job as" if save_as else "Save job"
        filename, _ = QFileDialog.getSaveFileName(self, title, str(folder / name), JOB_FILTER)
        if filename:
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(JOB_FILE_EXTENSION)
                if path.exists() and not self.confirm("Replace job?", f"Replace {path}?"):
                    return
            self.save_job_path(path)

    def save_job_path(self, path, *, expected=None):
        if self.busy:
            return
        if self.pending:
            self.warn("Imports in progress", "Wait for the current imports before saving this job.")
            return
        if not is_job_file_path(path) or is_snapshot_path(path, self.session.legacy):
            self.warn("Cannot save job", "Choose an .artboard-job file outside the reserved recovery names.")
            return
        if not self.drafts_ready():
            return
        self._commit()
        rows = [replace(p) for p in self.profiles.values()]
        path = Path(path).absolute()
        self._job_operation(partial(_write_document, path, rows, expected, self.directory or ""), "save", path,
                            saved_state=_job_state(rows, self.directory))

    def load_job_dialog(self):
        if not self.busy:
            name, _ = QFileDialog.getOpenFileName(self, "Load job", str(self.job_folder or ""), JOB_FILTER + ";;All files (*.*)")
            if name:
                self.load_job_path(Path(name))

    def load_job_path(self, path):
        if not self.busy:
            path = Path(path).absolute()
            self._job_operation(partial(_open_document, path, self.session.legacy), "load", path)

    def loaded_output(self, path, folder):
        """Where a loaded job prints. Boothworks keeps it inside the open booth."""
        return folder

    def _job_operation(self, fn, verb, path, *, saved_state=None):
        self.job_busy = True
        self._saving = verb == "save"
        self._enable()
        self._status("Saving job…" if verb == "save" else "Reading job…")

        def finished(result, error):
            close_after_save = self._close_after_save
            self._saving = self._close_after_save = False
            try:
                if error:
                    self._keep_snapshot = False
                    self._restore_status()
                    self.warn(f"Could not {verb} job", str(error))
                elif verb == "save":
                    self._set_job_revision(result, saved_state)
                    self._status(f"Saved {path.name}", temporary=True)
                elif not (self.profiles or self.pending) or self.confirm(
                    "Replace current queue?", "Replace this queue and any pending imports with the saved job?"
                ):
                    rows, revision, folder = result
                    self.replace_queue(rows)
                    if folder is not None:
                        self.set_directory(self.loaded_output(path, Path(folder) if folder else None))
                    self._set_job_revision(revision, _job_state(self.profiles.values(), self.directory))
                    if folder == "":
                        self._status(f"Loaded {path.name}. Choose an output folder before exporting.",
                                     warning=True, temporary=True)
                    else:
                        self._status(f"Loaded {path.name}", temporary=True)
                else:
                    self._restore_status()
            finally:
                self.job_busy = False
                self._enable()
                self.flush_imports()
            if close_after_save and not error:
                # Recheck the live job against exactly what was written.
                QTimer.singleShot(0, self.close)
        self.workers.start(fn, finished)

    def persist(self, presets=None):
        old = self.session.settings
        source = self.profile or old
        files = list(dict.fromkeys([p.file_path for p in self.profiles.values()] + (old.recent_files or [])))[:10]
        folder = str(self.directory or "")
        folders = list(dict.fromkeys(([folder] if folder else []) + (old.recent_output_dirs or [])))[:10]
        # resize() takes the client size, move() takes the outer frame position.
        # Saving the client origin instead adds one title bar on every launch.
        normal = not (self.isMaximized() or self.isMinimized() or self.isFullScreen())
        rect = self.geometry() if normal else self.normalGeometry()
        origin = self.pos() if normal else self._normal_position
        geometry = f"{rect.width()}x{rect.height()}+{origin.x()}+{origin.y()}"
        settings = AppSettings(
            **defaults(source), last_input_path=self.profile.file_path if self.profile else old.last_input_path,
            last_output_dir=folder, recent_files=files, recent_output_dirs=folders, theme=self.theme,
            window_geometry=geometry, keep_shape=self.keep_shape, glow_effects=self.canvas.effects.on, presets=dict(old.presets or {}) if presets is None else presets,
        )
        try:
            save_settings(settings, previous_presets=old.presets or {})
        except (OSError, ValueError) as exc:
            self.log(f"[WARN] Cannot save settings: {exc}")
            if presets is not None:
                self.session.settings.presets = load_settings().presets
                self.refresh_presets()
                self.warn("Preset was not saved", str(exc))
            return False
        self.session.settings = settings
        self.refresh_presets()
        return True

    def refresh_presets(self, current=None):
        name = self.presets.currentText() if current is None else current
        self.presets.clear()
        self.presets.addItems(sorted(self.session.settings.presets or {}, key=str.casefold))
        if self.presets.findText(name) >= 0:
            self.presets.setCurrentText(name)
        self.apply_button.setEnabled(bool(self.presets.count()))
        self.delete_preset_button.setEnabled(bool(self.presets.count()))

    def save_preset(self):
        if self.busy or not self.profile:
            return
        name, ok = QInputDialog.getText(self, "Save export preset", "Preset name")
        name = name.strip()
        if not ok or not name:
            return
        presets = dict(self.session.settings.presets or {})
        if name in presets and not self.confirm("Replace preset?", f"Replace “{name}”?"):
            return
        presets[name] = defaults(self.profile)
        if self.persist(presets):
            self.refresh_presets(name)
            self._status(f"Saved preset “{name}”", temporary=True)

    def apply_preset(self):
        name = self.presets.currentText()
        preset = (self.session.settings.presets or {}).get(name)
        if self.busy or not preset or not self.profile:
            return
        values = defaults(AppSettings(**preset))
        for key in SWITCHES:
            values[key] = str(values[key]).casefold() == "true"
        for key, value in values.items():
            setattr(self.profile, key, value)
        self.profile.raster_export_format = values["export_format"]
        self.profile.apply_export_mode_rules()
        self._sync(edited=True)
        self._commit()
        self._status(f"Applied “{name}”. Artwork dimensions unchanged.", temporary=True)

    def delete_preset(self):
        name = self.presets.currentText()
        presets = dict(self.session.settings.presets or {})
        if not self.busy and name in presets and self.confirm("Delete preset?", f"Delete “{name}”?"):
            del presets[name]
            if self.persist(presets):
                self._status(f"Deleted “{name}”", temporary=True)
