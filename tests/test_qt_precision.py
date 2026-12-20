"""Measurement precision, keyboard navigation and preview-to-print feedback."""
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.jobs import load_job
from src.artboard_cutter_core.layout import parse_widths_list
from src.artboard_cutter_ui.backend import validate
from tests.qt_case import DesktopCase


class PrecisionTests(DesktopCase):
    def width_list(self, values="25.44224 25.44242 30"):
        self.w.list_mode = True
        self.queue(self.row(panel_widths=values))
        field, = self.w.widths.fields
        field.setFocus()
        return field

    def test_word_backspace_keeps_unedited_measurements_exact(self):
        field = self.width_list("127.44224 25.44242 30")
        field.setCursorPosition(7)
        QTest.keyClick(field, Qt.Key_Backspace, Qt.ControlModifier)
        self.assertTrue(self.w.profile.panel_widths.endswith(" 25.44242 30"))
        QTest.keyClick(field, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(self.w.profile.panel_widths, "127.44224 25.44242 30")

    def test_remove_any_one_of_three_identical_labels(self):
        for start, length, expected in (
            (0, 7, "25.44242 25.44212"),
            (7, 7, "25.44224 25.44212"),
            (13, 7, "25.44224 25.44242"),
        ):
            with self.subTest(start=start):
                field = self.width_list("25.44224 25.44242 25.44212")
                field.setSelection(start, length)
                QTest.keyClick(field, Qt.Key_Delete)
                self.assertEqual(self.w.profile.panel_widths, expected)
                QTest.keyClick(field, Qt.Key_Z, Qt.ControlModifier)
                self.assertEqual(self.w.profile.panel_widths, "25.44224 25.44242 25.44212")
                QTest.keyClick(field, Qt.Key_Y, Qt.ControlModifier)
                self.assertEqual(self.w.profile.panel_widths, expected)

    def test_replacing_separator_and_undo_keeps_both_precise_values(self):
        field = self.width_list()
        field.setSelection(6, 1)
        QTest.keyClick(field, Qt.Key_Backspace)
        self.assertEqual(self.w.profile.panel_widths, "25.44225.442 30")
        QTest.keyClicks(field, ", ")
        self.assertEqual(self.w.profile.panel_widths, "25.44224, 25.44242 30")
        field.setCursorPosition(2)
        QTest.keyClicks(field, "1")
        self.assertEqual(self.w.profile.panel_widths, "251.442, 25.44242 30")

    def test_pasting_identical_labels_changes_actual_values_and_is_undoable(self):
        field = self.width_list("25.44242 30")
        field.selectAll()
        field.replace_selection("25.442 30")
        self.assertEqual(self.w.profile.panel_widths, "25.442 30")
        self.assertEqual(field.text(), "25.442 30")
        field.undo()
        self.assertEqual(self.w.profile.panel_widths, "25.44242 30")
        field.redo()
        self.assertEqual(self.w.profile.panel_widths, "25.442 30")

    def test_clipboard_transfers_measurements_without_showing_extra_digits(self):
        field = self.width_list()
        with patch("src.artboard_cutter_ui.controls.QApplication.clipboard") as clipboard:
            field.setSelection(2, 11)
            field.copy()
            clipboard.return_value.setText.assert_called_once_with(".442 25.44242")
            field.selectAll()
            field.cut()
            clipboard.return_value.setText.assert_called_with("25.44224 25.44242 30")
            self.assertFalse(self.w.run.isEnabled())
            clipboard.return_value.text.return_value = "25.44224 25.44242 30"
            field.paste()
        self.assertEqual(field.text(), "25.442 25.442 30")
        self.assertEqual(self.w.profile.panel_widths, "25.44224 25.44242 30")
        field.undo()
        self.assertEqual(field.text(), "")
        field.redo()
        self.assertEqual(self.w.profile.panel_widths, "25.44224 25.44242 30")

    def test_undo_and_precision_cannot_leak_to_another_row_with_same_label(self):
        w = self.w
        w.list_mode = True
        keys = self.queue(self.row(panel_widths="33 30"), self.row(self.png("Other"), panel_widths="25.44242 30"))
        field, = w.widths.fields
        field.selectAll()
        field.replace_selection("25.44224 30")
        w.tree.select_key(keys[1])
        field.undo()
        self.assertEqual(w.profile.panel_widths, "25.44242 30")
        w.tree.select_key(keys[0])
        self.assertEqual(w.profile.panel_widths, "25.44224 30")
        w.undo.click()
        self.assertEqual(w.profile.panel_widths, "33 30")

    def test_even_split_roundtrip_and_large_count_limit(self):
        w = self.w
        self.queue(self.row(panel_widths="5000"))
        w.count.setValue(303)
        self.assertAlmostEqual(sum(parse_widths_list(w.profile.panel_widths)), 5000, places=9)
        path = self.root / "Split.artboard-job"
        w.save_job_path(path)
        self.wait()
        row, = load_job(path)
        self.assertEqual(row.panel_widths, w.profile.panel_widths)
        w.count.setValue(999)
        self.assertEqual(len(validate(w.profile).widths_mm), 999)
        previous = w.profile.panel_widths
        w.count.setValue(1000)
        self.assertEqual(w.profile.panel_widths, previous)

    def test_shortcut_preflights_applied_counts_without_redividing_unequal_widths(self):
        w = self.w
        self.queue(self.row(panel_widths="12 24"))
        w.activateWindow()
        self.app.processEvents()
        w.count.setFocus()
        w.count.setText("3")
        QTest.keyClick(w.count, Qt.Key_Return, Qt.ControlModifier)
        self.wait()
        self.assertEqual(w.profile.panel_widths, "12 24")
        self.assertIn("Check panel count", [title for title, text in self.messages])
        w.count.setText("2")
        QTest.keyClick(w.count, Qt.Key_Return, Qt.ControlModifier)
        self.wait()
        self.assertEqual(w.profile.panel_widths, "12 24")
        self.assertEqual(w.profile.output_status, "Done")

    def test_invalid_total_cannot_export_stale_widths_after_switch_or_save(self):
        w = self.w
        a, b = self.queue(self.row(), self.row(self.png("Next")))
        w.total.setText(".")
        w.tree.select_key(b)
        w.export()
        self.assertEqual(w.active, a)
        self.assertEqual(w.total.text(), ".")
        self.assertFalse(w.run.isEnabled())
        w.save_job_path(self.root / "invalid.artboard-job")
        self.assertFalse((self.root / "invalid.artboard-job").exists())
        w.total.setText("26.6666666667")
        self.assertTrue(w.run.isEnabled())
        self.assertEqual(sum(parse_widths_list(w.profile.panel_widths)), 26.6666666667)

    def test_zero_opacity_and_small_jpeg_bleed_never_show_unprintable_marks(self):
        w = self.w
        self.queue(self.row(overlap_marks=True, overlap_mm="4", bleed_mm="0.1", export_format="JPG"))
        self.assertIn("skipped", w.status.toolTip())
        self.assertFalse(w.canvas.show_marks)
        w.mode.setCurrentText("Lossless PDF")
        self.assertTrue(w.canvas.show_marks)
        w.percent.setText("0")
        self.assertFalse(w.canvas.show_marks)
        self.assertIn("0%", w.status.toolTip())

    def test_nonfinite_and_subnormal_dimensions_cannot_start(self):
        w = self.w
        self.queue()
        for invalid in ("nan", "inf", "1e-312", "1e308", "-5"):
            with self.subTest(invalid=invalid):
                w.height_edit.setText(invalid)
                self.assertFalse(w.run.isEnabled())
                w.export()
                self.assertFalse(w.busy)
        self.assertFalse(self.out.exists())
