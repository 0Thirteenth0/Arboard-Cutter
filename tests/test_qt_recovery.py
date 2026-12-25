"""Job, preset, checkpoint and cancellation regressions against the production Qt window."""
from dataclasses import replace
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from src.artboard_cutter_core.errors import ExportCancelled
from src.artboard_cutter_core.export import process_file
from src.artboard_cutter_core.jobs import (
    default_recovery_job_path,
    load_job,
    load_recovery_job,
    save_job,
)
from src.artboard_cutter_core.recovery import SnapshotLock, new_snapshot_path
from src.artboard_cutter_core.settings import load_settings
from src.artboard_cutter_ui.session import RECOVER
from tests.qt_case import DesktopCase


class RecoveryTests(DesktopCase):
    def test_offline_snapshot_never_retries_done_or_unchecked_ready_jobs(self):
        old = default_recovery_job_path()
        ready = self.png("Unchecked")
        save_job(old, [self.row(output_status="Done"), self.row(ready, selected=False),
                       self.row(self.png("InFlight"), output_status="Processing")],
                 recovery_output_dir=str(self.out))
        offline = [(p, p.with_suffix(".offline")) for p in (ready, self.source)]
        for path, temp in offline:
            path.rename(temp)
        self.w.startup()
        self.wait()
        self.assertEqual([p.output_status for p in self.w.profiles.values()], ["Done", "Ready", "Interrupted"])
        self.assertEqual(len(self.w.tree.retryable), 1)
        for path, temp in offline:
            temp.rename(path)
        self.w.retry()
        self.wait()
        self.assertEqual(sorted(p.name for p in self.out.glob("*.pdf")), ["InFlight_1.pdf", "InFlight_2.pdf"])

    def test_slow_startup_recovery_does_not_block_or_claim_on_close(self):
        w = self.w
        previous = new_snapshot_path(default_recovery_job_path())
        save_job(previous, [self.row()])
        claim = w.session.claim
        entered, resume = Event(), Event()

        def slow_read(path):
            owned = claim(path)
            entered.set()
            resume.wait(3)
            return owned

        with patch.object(w.session, "claim", side_effect=slow_read):
            w.startup()
            try:
                self.wait(entered.is_set)
                self.assertTrue(w.job_busy)
                self.assertFalse(w.open_button.isEnabled())
                self.assertFalse(w.close())
            finally:
                resume.set()
            self.wait(lambda: w._closed)
        self.assertFalse(self.messages)
        self.assertTrue(previous.exists())
        SnapshotLock(previous).close()

    def test_enter_keeps_unsaved_work(self):
        chosen = []
        with patch.object(QMessageBox, "exec", lambda dialog: chosen.append(dialog.standardButton(dialog.defaultButton()))):
            for title in (RECOVER, "Replace current queue?"):
                type(self.w).message(self.w, title, "Text", question=True)
        self.assertEqual(chosen, [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No])

    def test_recovery_distinguishes_declined_startup_artwork_from_discard(self):
        w = self.w
        old = default_recovery_job_path()
        save_job(old, [self.row()])
        w.confirm = lambda title, text: False
        w.startup(files=[self.png("Requested")])
        self.wait()
        self.assertTrue(old.exists())
        self.assertEqual(w.profile.file_name, "Requested")

    def test_long_batch_progress_does_not_postpone_all_recovery_until_completion(self):
        w = self.w
        self.queue()
        w.recover_timer.stop()
        w._exporting = True
        try:
            w.schedule_recovery()
            running = w.recover_timer.timerId()
            self.assertTrue(w.recover_timer.isActive())
            w.schedule_recovery()
            self.assertEqual(w.recover_timer.timerId(), running)
        finally:
            w._exporting = False

    def test_checkpoint_precedes_worker_and_contains_all_pending_selections(self):
        w = self.w
        items = self.row(), self.row(self.png("Hall")), self.row(self.png("Skip"), selected=False)
        self.queue(*items)
        observed = []

        def record(path, options, log_cb=None):
            if not observed:
                snapshot, folder = load_recovery_job(w.session.path)
                observed.append(([p.output_status for p in snapshot], folder))
            return process_file(path, options, log_cb=log_cb)

        with patch("src.artboard_cutter_core.batch.process_file", side_effect=record):
            w.export()
            self.wait()
        self.assertEqual(observed, [(["Pending", "Pending", "Ready"], str(self.out))])
        self.assertEqual([p.output_status for p in items], ["Done", "Done", "Ready"])
        w.close()
        self.wait(lambda: w._closed)  # closing waits for work that is still running
        self.assertFalse(w.session.path.exists())

    def test_initial_checkpoint_failure_blocks_all_writes_and_leaves_queue_editable(self):
        w = self.w
        self.queue()
        with patch.object(w.session, "checkpoint", side_effect=OSError("disk full")):
            w.export()
            self.wait()
        self.assertFalse(list(self.out.glob("*")))
        self.assertTrue(w.inspector.isEnabled())
        self.assertTrue(w.run.isEnabled())
        self.assertEqual(w.profile.output_status, "Ready")
        self.assertIn("disk full", self.messages[-1][1])

    def test_invalid_unchecked_dimensions_do_not_disable_required_recovery(self):
        w = self.w
        invalid = self.row(self.png("Too many"), selected=False, panel_widths="10 " * 1000)
        self.queue(self.row(), invalid)
        w.export()
        self.wait()
        self.assertFalse(list(self.out.glob("*")))
        self.assertIn("999", self.messages[-1][1])

    def test_cancel_during_export_then_close_keeps_only_unfinished_jobs_for_retry(self):
        w = self.w
        self.queue(self.row(), self.row(self.png("Hall")), self.row(self.png("Cafe")))
        entered, resume = Event(), Event()

        def process(path, options, log_cb=None):
            if path.stem == "Hall":
                entered.set()
                resume.wait(5)
                if options.cancel_check():
                    raise ExportCancelled("Cancelled")
            return process_file(path, options, log_cb=log_cb)

        with patch("src.artboard_cutter_core.batch.process_file", side_effect=process):
            w.export()
            self.wait(entered.is_set)
            original = (self.out / "Wall_1.pdf").read_bytes()
            self.assertFalse(w.close())
            resume.set()
            self.wait(lambda: w._closed)
        self.assertTrue(w.session.path.is_file())
        restored = self.open_window()
        restored.startup()
        self.wait(window=restored)
        self.assertEqual(restored.directory, self.out)
        self.assertEqual([p.output_status for p in restored.profiles.values()], ["Done", "Cancelled", "Interrupted"])
        restored.retry()
        self.wait(window=restored)
        self.assertEqual([p.selected for p in restored.profiles.values()], [False, True, True])
        self.assertEqual((self.out / "Wall_1.pdf").read_bytes(), original)
        self.assertTrue(all(p.output_status == "Done" for p in restored.profiles.values()))
        restored.close()
        self.wait(lambda: restored._closed)  # closing waits for work that is still running
        self.assertFalse(w.session.path.exists())

    def test_failed_close_checkpoint_keeps_window_and_previous_snapshot(self):
        w = self.w
        self.queue()
        w.session.checkpoint(w.snapshot())
        previous = w.session.path.read_bytes()
        w._keep_snapshot = True
        with patch.object(w.session, "checkpoint", side_effect=OSError("denied")):
            self.assertFalse(w.close())
        self.assertFalse(w.busy)
        self.assertTrue(w.isVisible())
        self.assertTrue(w.inspector.isEnabled())
        self.assertEqual(previous, w.session.path.read_bytes())
        self.assertIn("denied", self.messages[-1][1])

    def test_active_window_excludes_recovery_and_undeclared_snapshots_survive(self):
        w = self.w
        self.queue()
        w.session.checkpoint(w.snapshot())
        second = self.open_window()
        second.startup()
        self.wait(window=second)
        self.assertFalse(second.profiles)
        second.close()
        self.assertTrue(w.session.path.exists())
        third = self.open_window()
        old = new_snapshot_path(default_recovery_job_path())
        save_job(old, [self.row(self.png("Old"), output_status="Pending")])
        manual = self.root / "Requested.artboard-job"
        save_job(manual, [self.row(self.png("Chosen"))])
        third.confirm = lambda title, text: False
        third.startup(manual)
        self.wait(window=third)
        self.assertEqual(third.profile.file_name, "Chosen")
        third.close()
        self.assertTrue(old.exists())
        self.assertTrue(w.session.path.exists())

    def test_legacy_snapshot_without_folder_does_not_reuse_active_destination(self):
        w = self.w
        save_job(default_recovery_job_path(), [self.row(output_status="Processing"),
                                              self.row(self.png("Second")), self.row(self.png("Skip"), selected=False)])
        w.startup()
        self.wait()
        self.assertEqual([p.output_status for p in w.profiles.values()], ["Interrupted", "Interrupted", "Ready"])
        self.assertIsNone(w.directory)
        with patch.object(w, "select_folder", return_value=False) as choose:
            w.retry()
        choose.assert_called_once()
        self.assertFalse(self.out.exists())

    def test_selection_while_printing_is_read_only_and_pending_import_is_deferred(self):
        w = self.w
        a, b = self.queue(self.row(), self.row(self.png("Hall"), selected=False))
        wait_import, wait_export = Event(), Event()
        active = Event()
        imported = self.row(self.png("Delayed"), selected=False)

        def hold_import(*args, **kwargs):
            wait_import.wait(5)
            return [imported]

        def hold_output(path, options, log_cb=None):
            active.set()
            wait_export.wait(5)
            return process_file(path, options, log_cb=log_cb)

        with patch("src.artboard_cutter_ui.library.create_artwork_profiles", side_effect=hold_import), \
                patch("src.artboard_cutter_core.batch.process_file", side_effect=hold_output):
            w.add_files([imported.file_path])
            w.export()
            self.wait(active.is_set)
            wait_import.set()
            self.wait(lambda: bool(w.deferred_imports))
            self.assertEqual(len(w.profiles), 2)
            self.assertFalse(w.inspector.isEnabled())
            w.tree.select_key(b)
            QTest.keyClick(w.canvas, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(w.canvas, Qt.Key.Key_Escape)
            self.assertEqual(w.canvas.selected_boards, {a})
            QTest.keyClick(w.tree, Qt.Key_Space)
            w.tree.items[a].setCheckState(0, Qt.CheckState.Unchecked)
            self.assertEqual(w.tree.checked, {a})
            self.assertEqual(w.active, b)
            self.assertFalse(w.canvas.editable)
            self.assertTrue(w.run.isEnabled())
            w.remove_selected()
            w.tree.rename(b, "Changed")
            w.add_files([self.png("While printing")])
            self.assertEqual(w.profiles[b].file_name, "Hall")
            wait_export.set()
            self.wait()
        self.assertEqual(len(w.profiles), 3)
        self.assertEqual(w.profiles[a].output_status, "Done")
        self.assertTrue(w.inspector.isEnabled())
        self.assertFalse(w.pending)

    def test_pending_count_and_profile_survive_recovery_and_rename(self):
        w = self.w
        key, = self.queue()
        w.tree.rename(key, "Renamed")
        w.count.setText("8")
        w.height_edit.setText("71.000004")
        w.save_recovery()
        w.session.writer.flush()
        row, = load_job(w.session.path)
        self.assertEqual((row.file_name, row.pending_panel_count, row.height_mm),
                         ("Renamed", "8", "71.000004"))

    def test_preset_merge_keeps_other_windows_changes_and_rejects_conflicts(self):
        w = self.w
        self.queue()
        second = self.open_window()
        self.assertTrue(w.persist({"Wide": {"bleed_mm": "10"}}))
        self.assertTrue(second.persist({"Print": {"dpi": "220"}}))
        self.assertEqual(set(load_settings().presets), {"Print", "Wide"})
        self.assertFalse(w.persist({"Wide": {"bleed_mm": "12"}, "Print": {"dpi": "100"}}))
        self.assertEqual(load_settings().presets["Print"]["dpi"], "220")
        self.assertEqual(w.session.settings.presets["Print"]["dpi"], "220")

    def test_preset_round_trip_keeps_name_dimensions_destination_and_precision(self):
        w = self.w
        row = replace(self.row(), height_mm="42.00001", panel_widths="18.500001 17.499999")
        self.queue(row)
        w.mode.setCurrentText("TIFF")
        w.color.setCurrentText("CMYK")
        w.bleed.setText("10")
        w.mark_toggle.click()
        w.percent.setText("37")
        w.icc.setCurrentText("Convert")
        w.icc_path.setText("sample.icc")
        w.intent.setCurrentText("Saturation")
        with patch("src.artboard_cutter_ui.session.QInputDialog.getText", return_value=("Wallpaper", True)):
            w.save_preset()
        w.icc.setCurrentText("Off")
        w.mark_toggle.click()
        w.mode.setCurrentText("Lossless PDF")
        w.height_edit.setText("52.000013")
        w.apply_preset()
        self.assertEqual((row.height_mm, row.panel_widths, row.file_name, w.directory),
                         ("52.000013", "18.500001 17.499999", "Wall", self.out))
        self.assertEqual((row.overlap_marks, row.overlap_mark_opacity, row.export_format), (True, "37", "TIFF"))
        self.assertEqual((row.icc_mode, row.icc_profile_path, row.rendering_intent, row.color_mode),
                         ("Convert", "sample.icc", "Saturation", "CMYK"))
        w.delete_preset()
        self.assertFalse(load_settings().presets)
