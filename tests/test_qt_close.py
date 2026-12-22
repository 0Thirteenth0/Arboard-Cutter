"""Close an isolated Studio through the same close events used by the title bar."""
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from src.artboard_cutter_core.jobs import load_job, load_job_document, save_job
from src.artboard_cutter_ui.window import Studio
from tests.qt_case import DesktopCase

Button = QMessageBox.StandardButton
PICKER = "src.artboard_cutter_ui.session.QFileDialog.getSaveFileName"


class CloseTests(DesktopCase):
    def load(self):
        job = self.root / "Show.artboard-job"
        save_job(job, [self.row()], output_dir=self.out)
        self.w.load_job_path(job)
        self.wait()
        return job

    def test_untitled_cancel_keeps_work_and_discard_cleans_recovery(self):
        w = self.w
        self.queue()
        w.session.checkpoint(w.snapshot())
        with patch.object(w, "ask_save_changes", return_value=Button.Cancel) as prompt:
            self.assertFalse(w.close())
            prompt.assert_called_once()
        self.assertTrue(w.isVisible() and w.session.path.exists())
        self.assertEqual(w.profile.height_mm, "18")
        with patch.object(w, "ask_save_changes", return_value=Button.Discard) as prompt, patch(PICKER) as picker:
            w.close()
            self.wait(lambda: w._closed)
            prompt.assert_called_once()
            picker.assert_not_called()
        self.assertFalse(w.session.path.exists())

    def test_unchanged_new_window_and_loaded_job_close_quietly(self):
        empty = self.open_window()
        self.load()
        self.w.height_edit.setText("36")
        self.w.height_edit.setText("18")
        self.w.profile.output_status = "Done"
        self.w.profile.validation_state = "valid"
        self.w.profile.source_revision = "refreshed"
        self.w.canvas.fit()
        for window in (empty, self.w):
            with patch.object(window, "ask_save_changes") as prompt:
                window.close()
                self.wait(lambda window=window: window._closed, window)
                prompt.assert_not_called()

    def test_save_on_close_updates_named_job_and_output_folder_once(self):
        w = self.w
        job = self.load()
        w.height_edit.setText("29")
        w.set_directory(self.root / "New prints")
        with patch.object(w, "ask_save_changes", return_value=Button.Save) as prompt, \
                patch(PICKER) as picker:
            self.assertFalse(w.close())
            self.wait(lambda: w._closed)
            prompt.assert_called_once()
            picker.assert_not_called()
        profiles, folder = load_job_document(job)
        self.assertEqual(profiles[0].height_mm, "29")
        self.assertEqual(Path(folder), self.root / "New prints")

    def test_discard_on_named_job_never_rewrites_it(self):
        job = self.load()
        before = job.read_bytes()
        self.w.height_edit.setText("44")
        with patch.object(self.w, "ask_save_changes", return_value=Button.Discard) as prompt:
            self.w.close()
            self.wait(lambda: self.w._closed)
            prompt.assert_called_once()
        self.assertEqual(job.read_bytes(), before)

    def test_cancel_first_save_keeps_window_open_even_after_later_save(self):
        w = self.w
        self.queue()
        with patch.object(w, "ask_save_changes", return_value=Button.Save), \
                patch(PICKER, return_value=("", "")) as picker:
            self.assertFalse(w.close())
            self.assertEqual(Path(picker.call_args.args[2]).parent, self.out)
        w.save_job_path(self.root / "Later.artboard-job")
        self.wait()
        self.assertTrue(w.isVisible())
        self.assertFalse(w.has_unsaved_changes())

    def test_close_waits_for_every_import_before_first_save(self):
        w = self.w
        job = self.out / "Together.artboard-job"
        w.add_files([self.source, self.png("Second")])
        with patch.object(w, "ask_save_changes", return_value=Button.Save) as prompt, \
                patch(PICKER, return_value=(str(job), "")) as picker:
            self.assertFalse(w.close())
            self.wait(lambda: w._closed)
            prompt.assert_called_once()
            picker.assert_called_once()
        self.assertEqual(len(load_job(job)), 2)

    def test_validation_failure_and_external_edit_do_not_exit(self):
        w = self.w
        job = self.load()
        with patch.object(w, "ask_save_changes", return_value=Button.Save):
            w.total.setText("bad")
            self.assertFalse(w.close())
            self.assertEqual(self.messages[-1][0], "Check dimensions")
            w.total.setText("72")
            save_job(job, [self.row(height_mm="50")])
            self.assertFalse(w.close())
            self.wait()
            self.assertIn("Save As", self.messages[-1][1])
        self.assertTrue(w.isVisible() and w.has_unsaved_changes())
        self.assertEqual(load_job(job)[0].height_mm, "50")

    def test_close_respects_save_as_already_waiting_for_imports(self):
        w = self.w
        job = self.load()
        original = job.read_bytes()
        w.add_files([self.png("Another")])
        with patch(PICKER, return_value=("", "")) as picker:
            w.save_job_as()
            self.assertFalse(w.close())
            self.wait()
            picker.assert_called_once()
        self.assertTrue(w.isVisible() and w.has_unsaved_changes())
        other = self.root / "New.artboard-job"
        w.save_job_path(other)
        self.wait()
        self.assertEqual(len(load_job(other)), 2)
        self.assertEqual(job.read_bytes(), original)
        self.assertTrue(w.isVisible())

    def test_cancel_after_stopping_export_keeps_the_job_open(self):
        w = self.w
        self.queue()
        with patch.object(w, "ask_save_changes", return_value=Button.Cancel) as prompt:
            w.export()
            self.assertFalse(w.close())
            self.wait()
            prompt.assert_called_once()
        self.assertTrue(w.isVisible() and w.has_unsaved_changes())
        self.assertFalse(w.busy or w._keep_snapshot)

    def test_close_during_failed_save_does_not_arm_a_later_close(self):
        w = self.w
        job = self.load()
        w.height_edit.setText("39")
        with patch("src.artboard_cutter_ui.session.save_job", side_effect=OSError("disk full")):
            w.save_job_dialog()
            self.assertFalse(w.close())
            self.wait()
        self.assertTrue(w.isVisible() and w.has_unsaved_changes())
        self.assertEqual(load_job(job)[0].height_mm, "18")
        w.save_job_dialog()
        self.wait()
        self.assertTrue(w.isVisible())
        self.assertFalse(w.has_unsaved_changes())

    def test_save_in_flight_compares_against_written_rows_before_exiting(self):
        w = self.w
        job = self.load()
        w.height_edit.setText("42")
        with patch.object(w, "ask_save_changes", return_value=Button.Cancel) as prompt:
            w.save_job_dialog()
            self.assertFalse(w.close())
            w.profile.output_name = "Late edit"
            self.wait()
            prompt.assert_called_once()
        self.assertTrue(w.isVisible() and w.has_unsaved_changes())
        self.assertEqual(load_job(job)[0].height_mm, "42")
        self.assertNotEqual(load_job(job)[0].output_name, w.profile.output_name)

    def test_recovery_needs_a_new_filename(self):
        w = self.w
        save_job(w.session.legacy, [self.row()])
        w.startup()
        self.wait()
        job = self.root / "Recovered.artboard-job"
        with patch.object(w, "ask_save_changes", return_value=Button.Save), \
                patch(PICKER, return_value=(str(job), "")) as picker:
            w.close()
            self.wait(lambda: w._closed)
            picker.assert_called_once()
        self.assertEqual(load_job(job)[0].height_mm, "18")
        self.assertFalse(w.session.path.exists())

    def test_only_job_changes_prompt_across_many_artboards(self):
        w = self.w
        self.queue(*(self.row(output_name=f"Wall {i}", selected=False) for i in range(100)))
        w.save_job_path(self.root / "Queue.artboard-job")
        self.wait()
        for p in w.profiles.values():
            for field, new_value in (("selected", True), ("canvas_position", (123., -11.)),
                                     ("output_name", "Renamed"), ("overlap_marks", not p.overlap_marks)):
                old = getattr(p, field)
                setattr(p, field, new_value)
                self.assertTrue(w.has_unsaved_changes(), field)
                setattr(p, field, old)
                self.assertFalse(w.has_unsaved_changes(), field)
        w.set_directory(None)
        self.assertTrue(w.has_unsaved_changes())

    def test_real_dialog_names_file_defaults_to_save_and_esc_cancels(self):
        w = self.w
        job = self.load()
        w.height_edit.setText("33")
        observed = []

        def escape():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                observed.append((dialog.text(), dialog.defaultButton() == dialog.button(Button.Save),
                                 dialog.button(Button.Discard).text(), dialog.escapeButton() == dialog.button(Button.Cancel)))
                QTest.keyClick(dialog, Qt.Key.Key_Escape)

        with patch.object(w, "ask_save_changes", Studio.ask_save_changes.__get__(w)):
            QTimer.singleShot(0, escape)
            self.assertFalse(w.close())
        self.assertIn(job.name, observed[0][0])
        self.assertEqual(observed[0][1:], (True, "Don't Save", True))
        self.assertTrue(w.isVisible() and w.has_unsaved_changes())
