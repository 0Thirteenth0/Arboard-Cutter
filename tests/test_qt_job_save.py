"""Document saves, keyboard focus, and safe handoff between jobs."""
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.jobs import load_job, save_job
from tests.qt_case import DesktopCase

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
DIALOG = "src.artboard_cutter_ui.session.QFileDialog.getSaveFileName"


class JobSaveTests(DesktopCase):
    def press(self, modifiers, control=None):
        widget = control or self.w.canvas
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key.Key_S, modifiers)
        self.wait()

    def test_first_save_uses_output_folder_and_save_as_retargets_subsequent_saves(self):
        w = self.w
        self.queue()
        original = self.out / "First.artboard-job"
        with patch(DIALOG, return_value=(str(original.with_suffix("")), "")) as dialog:
            self.press(SHIFT)
        self.assertEqual(Path(dialog.call_args.args[2]), self.out / "Artwork.artboard-job")
        self.assertTrue(original.is_file())
        self.assertIn(original.name, w.windowTitle())
        w.height_edit.setText("23")
        other = self.root / "New folder"
        w.set_directory(other)
        with patch(DIALOG) as dialog:
            self.press(SHIFT)
            dialog.assert_not_called()
        self.assertEqual(load_job(original)[0].height_mm, "23")
        copy = other / "Second.artboard-job"
        with patch(DIALOG, return_value=(str(copy), "")) as dialog:
            self.press(CTRL | SHIFT)
        self.assertEqual(Path(dialog.call_args.args[2]), other / original.name)
        w.height_edit.setText("32")
        self.press(CTRL)
        self.assertEqual(load_job(copy)[0].height_mm, "32")
        self.assertEqual(load_job(original)[0].height_mm, "23")

    def test_opened_legacy_file_survives_cancel_failed_save_as_and_declined_load(self):
        w = self.w
        job = self.root / "Legacy.artboard-job.json"
        save_job(job, [self.row()])
        w.startup(job)
        self.wait()
        with patch(DIALOG, return_value=("", "")):
            self.press(CTRL | SHIFT)
        with patch(DIALOG, return_value=(str(self.root / "Fail.artboard-job"), "")), \
                patch("src.artboard_cutter_ui.session.save_job", side_effect=OSError("Disk full")):
            self.press(CTRL | SHIFT)
        self.assertEqual(self.messages[-1][0], "Could not save job")
        other = self.root / "Other.artboard-job"
        save_job(other, [self.row(self.png("Hall"))])
        w.confirm = lambda *args: False
        w.load_job_path(other)
        self.wait()
        w.height_edit.setText("55")
        w.save_button.click()
        self.wait()
        self.assertEqual(load_job(job)[0].height_mm, "55")
        self.assertEqual(load_job(other)[0].height_mm, "18")

    def test_shift_s_types_in_text_fields_and_ctrl_shift_s_still_opens_save_as(self):
        self.queue()
        w = self.w
        with patch(DIALOG, return_value=("", "")) as dialog:
            w.folder.setText(str(self.root / "Print"))
            self.press(SHIFT, w.folder)
            self.assertTrue(w.folder.text().upper().endswith("PRINTS"))
            dialog.assert_not_called()
            self.press(CTRL | SHIFT, w.folder)
            dialog.assert_called_once()

    def test_external_change_is_not_overwritten(self):
        w = self.w
        path = self.root / "Shared.artboard-job"
        save_job(path, [self.row()])
        w.load_job_path(path)
        self.wait()
        save_job(path, [self.row(height_mm="44")])
        w.height_edit.setText("27")
        self.press(SHIFT)
        self.assertEqual(load_job(path)[0].height_mm, "44")
        self.assertIn("Save As", self.messages[-1][1])
        self.assertEqual(w.profile.height_mm, "27")

    def test_clearing_or_removing_last_row_forgets_old_destination(self):
        w = self.w
        self.queue()
        for clear in (w.clear, w.remove_selected):
            source = w.profile.file_path
            path = self.root / f"{clear.__name__}.artboard-job"
            w.save_job_path(path)
            self.wait()
            clear()
            self.wait()
            self.assertFalse(w.profiles)
            w.add_files([self.png(clear.__name__)])
            self.wait()
            with patch(DIALOG, return_value=("", "")) as dialog:
                self.press(SHIFT)
                dialog.assert_called_once()
            self.assertEqual(load_job(path)[0].file_path, source)

    def test_save_as_during_import_keeps_requested_action(self):
        w = self.w
        self.queue()
        original = self.root / "Single.artboard-job"
        copy = self.out / "Pair.artboard-job"
        w.save_job_path(original)
        self.wait()
        w.add_files([self.png("Second")])
        with patch(DIALOG, return_value=(str(copy), "")) as dialog:
            w.save_job_as()
            self.wait()
            dialog.assert_called_once()
        self.assertEqual(len(load_job(original)), 1)
        self.assertEqual(len(load_job(copy)), 2)

    def test_recovery_is_never_a_regular_save_destination(self):
        w = self.w
        save_job(w.session.legacy, [self.row()])
        w.startup()
        self.wait()
        self.assertTrue(w.profiles)
        with patch(DIALOG, return_value=("", "")) as dialog:
            self.press(SHIFT)
            dialog.assert_called_once()
