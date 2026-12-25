"""Qt orchestration for source checks, approval, checkpointing and batch publication."""
from __future__ import annotations

import logging
from dataclasses import replace
from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtCore import QTimer

from src.artboard_cutter_core.batch import (
    freeze_job,
    inspect_outputs,
    preflight_summary,
    run_batch,
)
from src.artboard_cutter_core.errors import ExportCancelled, error_message
from src.artboard_cutter_core.preflight import combined_disk_space_warning
from src.artboard_cutter_core.source_state import inspect_sources

from .render_process import large_output, large_source


def count_text(count, noun="artboard"):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def listing(values, limit=8):
    return "\n".join(values[:limit]) + (f"\n…and {len(values) - limit} more, see Activity log." if len(values) > limit else "")


class PrintActions:
    def setup_printing(self):
        self._exporting = self._checkpointing = False
        self._cancel = Event()
        self._batch = ()
        self._plans = {}
        self._short_of_space = ""
        self._updated = 0  # files that were saved again since they were added

    def worker_event(self, event):
        kind, *args = event
        if kind == "log":
            self.log(args[0])
        elif kind == "status":
            if not self._cancel.is_set():
                self._status(args[0])
        elif kind == "progress":
            self.progress.setValue(args[0])
        elif kind == "state":
            key, state, validation = args
            self.profiles[key].output_status = state
            self.profiles[key].validation_state = validation
            if state == "Error":
                self.profiles[key].warn_again("failed")
            if state == "Done":
                self.profiles[key].source_changed = False
            self.tree.refresh(key)
            self.check_issues()  # its glow turns green as soon as it is exported
            self.schedule_recovery()

    def _run(self):
        if self._exporting:
            self.cancel_export()
        else:
            self.export()

    def cancel_export(self):
        if self._exporting:
            self._cancel.set()
            self.run.setEnabled(False)
            self._status("Cancelling safely after the current operation…")

    def _export_ready(self):
        if self.busy:
            return False
        if self.select_after_imports:
            self._status("Wait for all artboards to load before exporting.", True, temporary=True)
            return False
        if self.canvas.editing_gesture:
            self._status("Release the mouse or press Esc before exporting.", True, temporary=True)
            return False
        return True

    def retry(self):
        if not self._export_ready():
            return
        keys = self.tree.retryable.copy()
        if not keys:
            self._status("There are no failed or interrupted jobs.", True, temporary=True)
            return
        if self.drafts_ready(keys, counts=True):
            self.tree.replace_checked(keys)
            self.export()

    def export(self):
        if not self._export_ready():
            return
        self._commit()
        keys = [k for k, p in self.profiles.items() if p.selected]
        if not keys:
            self._status("Select at least one artboard to export.", True)
            return
        if not self.drafts_ready(keys, counts=True):
            return
        jobs = []
        for key in keys:
            try:
                jobs.append(freeze_job(key, self.profiles[key]))
            except (ValueError, OverflowError, OSError) as exc:
                self.tree.select_key(key)
                self.warn("Invalid parameters", f"{self.profiles[key].file_name}\n\n{error_message(exc)}")
                return
        if not self.directory and not self.select_folder():
            return
        try:
            destination = Path(self.directory).expanduser().absolute()
        except (OSError, RuntimeError, ValueError) as exc:
            self.warn("Invalid output folder", str(exc))
            return
        self.set_directory(destination)
        self._batch = tuple(jobs)
        self._destination = destination
        self._sources = {Path(p.file_path) for p in self.profiles.values()} | set(self.pending)
        self._plans = {}
        self._exporting = True
        self._cancel.clear()
        self.names_pending.clear()
        self.canvas._end_drag()
        self.progress.setRange(0, 0)
        self._enable()
        self._status("Checking artwork and existing outputs…")
        self.workers.start(partial(self._inspect, self._batch), self._inspected)

    def _inspect(self, jobs):
        for source in dict.fromkeys(job.source_path for job in jobs):
            self._check_cancelled()
            if large_source(source):
                return self.workers.renderer.call("inspect", jobs, cancelled=self._cancel.is_set), True
        return inspect_sources(jobs, self._check_cancelled), False

    def _check_cancelled(self):
        if self._cancel.is_set():
            raise ExportCancelled("Export cancelled during preflight.")

    def _review(self, title, message):
        self._check_cancelled()
        if not self.confirm(title, message):
            raise ExportCancelled("Export cancelled. No files were changed.")
        self._check_cancelled()

    def _inspected(self, result, error):
        if error:
            self._stop_printing(error)
            return
        try:
            self._check_cancelled()
            pages, self._large_print = result
            missing, changed = [], 0
            for job in self._batch:
                key = job.iid
                p = self.profiles[key]
                if key not in pages:
                    p.output_status, p.validation_state = "Error", "error"
                    self.canvas.cache.fail(key)
                    if key == self.active:
                        self._cancel_preview()
                        self.canvas.clear_image("Source missing · Restore the artwork and retry")
                    self.tree.refresh(key)
                    missing.append(str(job.source_path))
                    continue
                if p.refresh_source(pages[key]) or key in self.canvas.cache.failed:
                    self.canvas.cache.invalidate(key)
                    self.tree.refresh(key)
                    if key == self.active:
                        self._title()
                        self.preview(key)
                        # The preview may carry the revision just inspected.
                        # Restore its layout.
                        self._refresh()
                self.canvas.cache.pictures[key] = pages[key].pictures
                changed += p.source_changed
            self.schedule_recovery()
            if missing:
                paths = list(dict.fromkeys(missing))
                self.log("[ERROR] Missing artwork:\n" + "\n".join(paths))
                if not pages:
                    raise ValueError(f"Source file is missing: {paths[0]}\nRestore it and use Retry / Resume.")
            self._skipped, self._updated = len(missing), changed
            self._batch = tuple(job for job in self._batch if job.iid in pages)
            self.workers.start(
                partial(inspect_outputs, self._destination, self._batch, self._sources, self._check_cancelled),
                partial(self._planned, pages),
            )
        except Exception as exc:
            logging.getLogger(__name__).debug("Source review interrupted", exc_info=True)
            self._stop_printing(exc)

    def _planned(self, pages, result, error):
        if error:
            self._stop_printing(error)
            return
        try:
            self._check_cancelled()
            plans, estimates = result
            self._large_print |= any(large_output(estimate) for _, estimate in estimates)
            self._plans = {job.iid: replace(plans[job.iid], source=(job.source_path, pages[job.iid].revision))
                           for job in self._batch}
            preflight_summary(self._destination, estimates, self.log)
            self._approve_changes(plans.values())
            self._short_of_space = combined_disk_space_warning([estimate for _, estimate in estimates])
            self._checkpointing = True
            self._status("Saving a recovery checkpoint…")
            write = self.snapshot(self._plans)
            self.workers.start(partial(self.session.checkpoint, write), self._checkpointed)
        except Exception as exc:
            logging.getLogger(__name__).debug("Output review interrupted", exc_info=True)
            self._stop_printing(exc)

    def _approve_changes(self, plans):
        """The only question of an export, and it comes once for all files."""
        replaced = [rev.path.name for plan in plans for rev in plan.existing]
        deleted = [rev.path.name for plan in plans for rev in plan.stale]
        if not replaced and not deleted:
            return
        self.log("\n".join([*(f"[REPLACE] {name}" for name in replaced), *(f"[DELETE] {name}" for name in deleted)]))
        parts = [f"In {self._destination}"]
        if replaced:
            parts.append(f"{count_text(len(replaced), 'file')} will be replaced:\n{listing(replaced)}")
        if deleted:
            parts.append(f"{count_text(len(deleted), 'extra numbered file')} will be deleted. "
                         f"Check that you don't need {'it' if len(deleted) == 1 else 'them'}:\n{listing(deleted, 20)}")
        parts.append("Continue?")
        self._review("Replace existing files?" if replaced else "Delete extra files?", "\n\n".join(parts))

    def _checkpointed(self, result, error):
        self._checkpointing = False
        if error:
            self._stop_printing(RuntimeError(f"Could not save session recovery.\n\n{error_message(error)}"))
            return
        try:
            for job in self._batch:
                self.worker_event(("state", job.iid, "Pending", "valid"))
            self._check_cancelled()
            self.persist()
            self.progress.setRange(0, len(self._batch))
            self.progress.setValue(0)
            self._status(self._short_of_space or f"Exporting {len(self._batch)} job(s)…", bool(self._short_of_space))
            args = self._batch, self._plans, self._destination
            if self._large_print:
                operation = partial(self.workers.renderer.call, "export", *args,
                                    cancelled=self._cancel.is_set, publish=self.workers.publish)
            else:
                operation = partial(run_batch, *args, self._cancel.is_set, self.workers.publish)
            self.workers.start(operation, self._printed)
        except Exception as exc:
            logging.getLogger(__name__).debug("Batch start interrupted", exc_info=True)
            self._stop_printing(exc)

    def _printed(self, result, error):
        if error:
            self._stop_printing(error)
            return
        failed = result.failed + self._skipped
        if result.cancelled:
            text = f"Cancelled · {result.completed} completed · {failed} failed. Use Retry / Resume."
        elif failed:
            text = f"{result.completed} completed · {failed} failed. See Activity log."
        else:
            text = f"Verified and exported {result.completed} job{'s' if result.completed != 1 else ''}."
        if self._skipped:
            text += f" {count_text(self._skipped)} skipped because the file is missing."
        if self._updated:
            text += f" {count_text(self._updated)} had a changed file and used the new one."
        self.log(f"{text}  {self._destination}")
        self._finish_printing()
        self._status(text, bool(failed) or result.cancelled)

    def _stop_printing(self, error):
        for job in self._batch:
            if self.profiles[job.iid].output_status in {"Pending", "Processing"}:
                self.worker_event(("state", job.iid, "Interrupted", "pending"))
        message = error_message(error)
        self._finish_printing()
        if isinstance(error, ExportCancelled):
            self._status(message, temporary=True)
        else:
            self.warn("Cannot export", message)

    def _finish_printing(self):
        self._plans.clear()
        self._batch = ()
        self._checkpointing = self._exporting = False
        self.progress.hide()
        self._enable()
        self.flush_imports()
        if self.active and self.deferred_preview:
            self.accept_preview(*self.deferred_preview)
        self.deferred_preview = None
        self.schedule_recovery()
        if self._keep_snapshot and not self._closing:
            QTimer.singleShot(0, self.close)
