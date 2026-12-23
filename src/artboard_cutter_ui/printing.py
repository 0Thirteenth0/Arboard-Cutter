"""Qt orchestration for source checks, approval, checkpointing and batch publication."""
from __future__ import annotations

import logging
from collections import Counter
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
from src.artboard_cutter_core.layout import artwork_scale
from src.artboard_cutter_core.source_state import inspect_sources

from .render_process import large_output, large_source


def listing(values):
    return "\n".join(values[:8]) + (f"\n…and {len(values)-8} more." if len(values) > 8 else "")


class PrintActions:
    def setup_printing(self):
        self._exporting = self._checkpointing = False
        self._cancel = Event()
        self._batch = ()
        self._plans = {}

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
            if state == "Done":
                self.profiles[key].source_changed = False
            self.tree.refresh(key)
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
            self._status("Wait for all artboards to load before exporting.", temporary=True)
            return False
        if self.canvas.editing_gesture:
            self._status("Release the mouse or press Esc before exporting.", temporary=True)
            return False
        return True

    def retry(self):
        if not self._export_ready():
            return
        keys = self.tree.retryable.copy()
        if not keys:
            self._status("There are no failed or interrupted jobs.", temporary=True)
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
            missing, changed, stretch = [], [], []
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
                        # Restore its layout even if the operator declines it.
                        self._refresh()
                if p.source_changed:
                    changed.append(f"{p.file_name}  ({p.original_size_label()})")
                v = job.values
                x, y, distorted = artwork_scale(v.widths_mm, v.height_mm, v.bleed_mm,
                                                 p.original_width_mm, p.original_height_mm)
                if distorted:
                    stretch.append(f"{job.output_name}   X {x:.1%} / Y {y:.1%}")
            self.schedule_recovery()
            if missing:
                paths = list(dict.fromkeys(missing))
                self.log("[ERROR] Missing artwork:\n" + "\n".join(paths))
                if not pages:
                    raise ValueError(f"Source file is missing: {paths[0]}\nRestore it and use Retry / Resume.")
                self._review("Missing source artwork", listing(paths) +
                             f"\n\nSkip {len(missing)} unavailable job(s) and continue with {len(pages)}?")
            if changed:
                self._review("Source artwork changed", listing(changed) +
                             "\n\nKeep the target dimensions and use the updated artwork? Choose No to review it first.")
            if stretch:
                self._review("Non-uniform artwork stretch", listing(stretch) +
                             "\n\nThese jobs scale differently on X and Y. Continue with the requested dimensions?")
            self._skipped = len(missing)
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
            details = preflight_summary(self._destination, estimates, self.log)
            labels = {"pdf": "Raster PDF", "tif": "TIFF", "jpg": "JPG"}
            formats = Counter("Lossless PDF" if job.values.preserve_vectors else labels[job.values.export_format]
                              for job in self._batch)
            details += "\nArtboards by format: " + ", ".join(f"{n} × {fmt}" for fmt, n in formats.items())
            flat = [job.output_name for job in self._batch if not self.profiles[job.iid].bleed_on]
            if flat:
                details = (f"Bleed and overlap are OFF for {len(flat)} of {len(self._batch)} artboard(s):\n"
                           f"{listing(flat)}\n\n{details}")
            self._review("Export preflight", details + "\n\nContinue with export?")
            changes = []
            for plan in plans.values():
                changes.extend(f"Replace  {rev.path.name}" for rev in plan.existing)
                changes.extend(f"Delete  {rev.path.name}" for rev in plan.stale)
            for start in range(0, len(changes), 12):
                subset = changes[start:start + 12]
                self._review(
                    "Approve file changes?",
                    f"Files {start+1}–{start+len(subset)} of {len(changes)} in {self._destination}\n\n"
                    + "\n".join(subset) + "\n\nExtra numbered files may be unrelated. Approve these changes?",
                )
            self._checkpointing = True
            self._status("Saving a recovery checkpoint…")
            write = self.snapshot(self._plans)
            self.workers.start(partial(self.session.checkpoint, write), self._checkpointed)
        except Exception as exc:
            logging.getLogger(__name__).debug("Output review interrupted", exc_info=True)
            self._stop_printing(exc)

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
            self._status(f"Exporting {len(self._batch)} job(s)…")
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
