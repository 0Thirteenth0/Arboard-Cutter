"""Exercise the real Qt widgets with the bundled Harbor artwork."""

import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest

from src.artboard_cutter_ui.backend import SAMPLE_PATH, load_document, validate
from tests.qt_case import DesktopCase


class StudioInteractions(DesktopCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.document = load_document(SAMPLE_PATH)

    def setUp(self):
        super().setUp()
        self.window = self.w
        self.window.message = lambda title, text, **kw: self.messages.append((title, text)) or False
        self.window.resize(1300, 865)
        self.window.set_document(self.document)
        self.app.processEvents()
        self.canvas = self.window.canvas
        QTest.mouseClick(self.canvas, Qt.MouseButton.LeftButton, pos=self.canvas.page_rect().center().toPoint())
        self.app.processEvents()

    def test_drag_edits_only_the_adjacent_pair_and_undoes_in_one_step(self):
        w, canvas = self.window, self.canvas
        seam = canvas.seam_x(0)
        left = Qt.MouseButton.LeftButton
        none = Qt.MouseButton.NoButton
        for event, delta, button, held in (
            (QEvent.Type.MouseButtonPress, 0, left, left),
            (QEvent.Type.MouseMove, 8, none, left),
            (QEvent.Type.MouseMove, 20, none, left),
            (QEvent.Type.MouseButtonRelease, 20, left, none),
        ):
            pos = QPointF(seam + delta, canvas.height() / 2)
            self.app.sendEvent(canvas, QMouseEvent(
                event, pos, canvas.mapToGlobal(pos), button, held, Qt.KeyboardModifier.NoModifier))
        changed = validate(w.profile).widths_mm
        self.assertAlmostEqual(changed[0], 1000 + 20 / canvas.scale)
        self.assertAlmostEqual(changed[0] + changed[1], 2000)
        self.assertEqual(changed[2], 1000)
        self.assertAlmostEqual(canvas.seam_x(0), seam + 20)
        w.undo.click()
        self.assertEqual(canvas.options.widths_mm, [1000] * 3)
        self.assertFalse(w.undo.isEnabled())
        w.redo.click()
        self.assertEqual(canvas.options.widths_mm, changed)

    def test_undo_right_after_typing_takes_back_the_change_once(self):
        """Ctrl+Z after Enter is the window's undo. The box's own undo would count as one more change."""
        w = self.window
        w.activateWindow()
        for field in (w.total, w.widths.fields[0]):
            before = validate(w.profile).widths_mm
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, "2400")
            QTest.keyClick(field, Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertNotEqual(validate(w.profile).widths_mm, before)
            for _ in range(2):
                QTest.keyClick(w.focusWidget(), Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
                self.app.processEvents()
                self.assertEqual(validate(w.profile).widths_mm, before)

    def test_a_refresh_while_typing_widths_leaves_the_cursor(self):
        """Such as when a picture has loaded in the meantime."""
        w = self.window
        w.activateWindow()
        w._toggle_list()
        field, = w.widths.fields
        field.setFocus()
        field.selectAll()
        with patch.object(field, "hasFocus", return_value=True):
            for part in ("300 ", "+", " 300"):
                QTest.keyClicks(field, part)
                w._sync()
        self.assertEqual(field.text(), "300 + 300")

    def test_wheel_keeps_the_same_artwork_point_under_the_pointer(self):
        canvas = self.canvas
        page = canvas.page_rect()
        anchor = page.topLeft() + QPointF(page.width() * .27, page.height() * .38)
        self.app.sendEvent(canvas, QWheelEvent(
            anchor, canvas.mapToGlobal(anchor), QPoint(), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        enlarged = canvas.page_rect()
        self.assertGreater(enlarged.width(), page.width())
        self.assertAlmostEqual((anchor.x() - enlarged.left()) / enlarged.width(), .27)
        self.assertAlmostEqual((anchor.y() - enlarged.top()) / enlarged.height(), .38)
        canvas.fit()
        self.assertEqual(canvas.page_rect(), page)

    def test_width_edits_preserve_other_panels_hidden_precision(self):
        w = self.window
        w.total.setText("1000")
        before = validate(w.profile).widths_mm
        self.assertEqual(sum(before), 1000)
        self.assertEqual([field.text() for field in w.widths.fields], ["333.333"] * 3)
        self.assertNotEqual(before[0], 333.333)
        middle = w.widths.fields[1]
        middle.clear()
        self.assertFalse(w.run.isEnabled())
        middle.setText("350.25")
        self.assertTrue(w.run.isEnabled())
        self.assertEqual(validate(w.profile).widths_mm, [before[0], 350.25, before[2]])

    def test_panel_count_preserves_total_across_both_width_editors(self):
        w = self.window
        w.count.setValue(7)
        self.assertEqual(len(w.widths.fields), 1)
        self.assertEqual(len(self.canvas.panels), 7)
        widths = validate(w.profile).widths_mm
        self.assertEqual(sum(widths), 3000)
        field = w.widths.fields[0]
        field.setText("410 " + field.text().split(" ", 1)[1])
        self.assertEqual(validate(w.profile).widths_mm, [410, *widths[1:]])
        total = sum(validate(w.profile).widths_mm)
        w.count.setValue(2)
        self.assertEqual(len(w.widths.fields), 2)
        self.assertEqual(validate(w.profile).widths_mm, [total / 2] * 2)
        self.assertEqual(len(self.canvas.seams), 1)

    def test_format_switch_updates_controls_and_export_options(self):
        w = self.window
        for name, fmt, lossless in (("Raster PDF", "pdf", False), ("TIFF", "tif", False),
                                    ("JPG", "jpg", False), ("Lossless PDF", "pdf", True)):
            with self.subTest(mode=name):
                w.mode.setCurrentText(name)
                self.app.processEvents()
                options = validate(w.profile)
                self.assertEqual((options.export_fmt, options.preserve_vectors), (fmt, lossless))
                self.assertEqual(w.raster.isVisible(), not lossless)
                self.assertEqual(options.widths_mm, [1000] * 3)
                self.assertTrue(options.overlap_marks)

    def test_guides_toggle_changes_seam_pixels_without_changing_print_settings(self):
        w, canvas = self.window, self.canvas
        options = validate(w.profile)
        x, y = round(canvas.seam_x(0)), canvas.height() // 2

        def sample(offset):
            image = canvas.grab().toImage()
            scale = image.devicePixelRatio()
            return image.copy(round((x + offset - 2) * scale), round(y * scale), round(5 * scale), 8)

        seam, artwork = sample(0), sample(55)
        w.show_guides.click()
        self.assertNotEqual(sample(0), seam)
        self.assertEqual(sample(55), artwork)
        self.assertEqual(validate(w.profile), options)
        w.show_guides.click()
        self.assertEqual(sample(0), seam)

    def test_resize_keeps_artwork_and_export_action_inside_window(self):
        w = self.window
        w.resize(w.minimumSize())
        self.app.processEvents()
        small = self.canvas.width()
        self.assertGreater(small, 200)
        for width, height in [(w.width(), w.height()), (1340, 870), (1600, 930)]:
            with self.subTest(width=width, height=height):
                w.resize(width, height)
                self.app.processEvents()
                self.assertTrue(self.canvas.rect().contains(self.canvas.page_rect().toAlignedRect()))
                for widget in (w.run, self.canvas, w.inspector, w.show_guides):
                    self.assertTrue(widget.isVisible())
                    self.assertTrue(w.rect().contains(widget.mapTo(w, widget.rect().bottomRight())))
                    self.assertTrue(w.rect().contains(widget.mapTo(w, widget.rect().topLeft())))
                self.assertTrue(w.run.isEnabled())
        self.assertGreater(self.canvas.width(), small)

    def test_total_and_count_follow_widths_even_when_overlap_is_invalid(self):
        w = self.window
        w.widths.fields[0].setText("1")
        self.assertFalse(w.run.isEnabled())
        w.overlap.setText("0")
        self.assertTrue(w.run.isEnabled())
        self.assertEqual(w.total.text(), "2001")
        w.widths.fields[0].clear()
        w.total.setText("900")
        w.mode.setCurrentText("TIFF")
        self.assertFalse(w.run.isEnabled())
        self.assertEqual(len(w.widths.fields), 3)
        w.widths.fields[0].setText("730")
        self.assertEqual(validate(w.profile).widths_mm, [730, 1000, 1000])
        self.assertEqual(w.total.text(), "2730")
        self.assertTrue(w.run.isEnabled())

    def test_invalid_edit_is_recoverable_after_format_change(self):
        w = self.window
        w.height_edit.setText(".")
        w.mode.setCurrentText("JPG")
        self.assertFalse(w.run.isEnabled())
        self.assertEqual(w.height_edit.text(), ".")
        w.height_edit.setText("1500")
        self.assertEqual(validate(w.profile).export_fmt, "jpg")
        self.assertTrue(w.run.isEnabled())

    def test_return_to_the_previous_width_keeps_its_exact_value(self):
        w = self.window
        w.total.setText("1000")
        original = validate(w.profile).widths_mm
        field = w.widths.fields[1]
        field.selectAll()
        field.insert("675.3")
        field.undo()
        self.assertEqual(validate(w.profile).widths_mm, original)

    def test_typed_count_is_saved_but_export_does_not_silently_redistribute(self):
        w = self.window
        w.count.setFocus()
        w.count.selectAll()
        QTest.keyClicks(w.count, "5")
        self.assertEqual(w.count.text(), "5")
        w.export()
        self.assertEqual(w.profile.pending_panel_count, "5")
        self.assertEqual(w.profile.panel_widths, "1000 1000 1000")
        self.assertEqual(self.messages[-1][0], "Check panel count")
        QTest.keyClick(w.count, Qt.Key_Return)
        self.assertEqual(validate(w.profile).widths_mm, [600] * 5)

    def test_scroll_over_inspector_does_not_edit_job(self):
        w = self.window
        before = validate(w.profile)
        for widget in [w.count, w.opacity, w.mode]:
            pos = QPointF(widget.rect().center())
            self.app.sendEvent(widget, QWheelEvent(
                pos, widget.mapToGlobal(pos), QPoint(), QPoint(0, -120),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertEqual(validate(w.profile), before)
        self.assertTrue(w.percent.isVisible())
        self.assertTrue(w.opacity_row.rect().contains(w.percent.geometry()))

    def test_inspector_can_be_hidden_and_shown_without_losing_edits(self):
        w = self.window
        w.percent.setText("38")
        size = w.canvas.width()
        w.toggle_inspector.click()
        self.app.processEvents()
        self.assertFalse(w.inspector.isVisible())
        self.assertEqual(w.canvas.width(), size)
        w.toggle_inspector.click()
        self.app.processEvents()
        self.assertEqual(w.canvas.width(), size)
        self.assertTrue(w.inspector.isVisible())
        self.assertEqual(w.canvas.options.overlap_mark_opacity, 38)

    def test_background_import_and_export_through_window(self):
        w = self.window

        def wait_for_result():
            deadline = time.monotonic() + 15
            while w.workers.pending and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.005)
            self.assertFalse(w.workers.pending)
            self.assertTrue(w.run.isEnabled())

        with tempfile.TemporaryDirectory() as out, patch("src.artboard_cutter_core.export.get_logger"):
            w.replace_queue([])
            w.add_files([SAMPLE_PATH], sample=True)
            self.assertFalse(w.run.isEnabled())
            wait_for_result()
            w.set_directory(Path(out))
            w.confirm = lambda title, text: self.messages.append((title, text))
            w.run.click()
            self.assertFalse(w.inspector.isEnabled())
            wait_for_result()
            self.assertEqual(sorted(p.name for p in Path(out).iterdir()),
                             [f"Harbor_{i}.pdf" for i in range(1, 4)])
            self.assertIn("Verified", w.status.toolTip())
            self.assertFalse(self.messages)
            files = {p: p.read_bytes() for p in Path(out).iterdir()}
            w.run.click()
            wait_for_result()
            self.assertEqual(self.messages[-1][0], "Replace existing files?")
            self.assertEqual(files, {p: p.read_bytes() for p in Path(out).iterdir()})
