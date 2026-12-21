"""Native workspace regressions: gestures, compact screens, palettes and printed guides."""
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit

from src.artboard_cutter_core.themes import THEMES
from tests.qt_case import DesktopCase


class WorkspaceTests(DesktopCase):
    def test_manual_destination_used_for_export_and_recovery(self):
        from src.artboard_cutter_core.jobs import load_recovery_job

        self.queue()
        w = self.w
        folder = self.root / "New print folder"
        w.edit_folder()
        self.assertEqual(w.folder.selectedText(), str(self.out))
        w.folder.insert(f'"{folder}"')
        QTest.keyClick(w.folder, Qt.Key.Key_Return)
        self.assertEqual(w.directory, folder)
        self.assertEqual(w.folder.text(), str(folder))
        w.save_recovery()
        w.session.writer.flush()
        self.assertEqual(load_recovery_job(w.session.path)[1], str(folder))
        w.run.click()
        self.assertTrue(w.folder.isReadOnly())
        self.wait()
        self.assertFalse(w.folder.isReadOnly())
        self.assertFalse(self.out.exists())
        self.assertEqual({p.name for p in folder.iterdir()}, {"Wall_1.pdf", "Wall_2.pdf"})
        w.folder.clear()
        with patch.object(w, "select_folder", return_value=False) as choose:
            w.run.click()
            choose.assert_called_once()
        self.assertIsNone(w.directory)

    def test_footer_retry_only_appears_for_unfinished_work(self):
        w = self.w
        self.queue(self.row(output_status="Done"), self.row(self.png("Continue"), output_status="Interrupted"))
        w.resize(720, 450)
        self.app.processEvents()
        self.assertTrue(w.retry_button.isVisible())
        self.assertTrue(w.rect().contains(QRect(w.run.mapTo(w, QPoint()), w.run.size())))
        w.retry_button.click()
        self.wait()
        self.assertFalse(w.retry_button.isVisible())
        self.assertFalse((self.out / "Wall_1.pdf").exists())
        self.assertTrue((self.out / "Continue_1.pdf").exists())
        self.assertFalse(w.tree.retryable)

    def test_reveal_is_limited_to_an_existing_output_directory(self):
        w = self.w
        with patch("src.artboard_cutter_ui.window.QDesktopServices.openUrl", return_value=True) as show:
            for path in (self.source, self.out):
                w.set_directory(path)
                w.reveal()
                self.wait()
                show.assert_not_called()
            self.out.mkdir()
            w.reveal()
            self.wait()
            self.assertEqual(Path(show.call_args.args[0].toLocalFile()), self.out)

    def test_shrink_keeps_visible_selection_without_undoing_manual_scroll(self):
        w = self.w
        keys = self.queue(*(self.row(self.png(f"Page {i}")) for i in range(12)))
        w.drawer.expand()
        w.resize(900, 580)
        self.app.processEvents()
        tree = w.tree
        tree.select_key(keys[9])
        self.app.processEvents()
        w.resize(900, 450)
        self.app.processEvents()
        box = tree.visualItemRect(tree.currentItem())
        self.assertGreaterEqual(box.top(), 0)
        self.assertLessEqual(box.bottom(), tree.viewport().height())
        tree.verticalScrollBar().setValue(0)
        w.resize(900, 500)
        self.app.processEvents()
        self.assertEqual(tree.verticalScrollBar().value(), 0)

    def test_compact_frame_origin_survives_reopen_and_maximized_exit(self):
        w = self.w
        area = w.screen().availableGeometry()
        w.resize(720, 450)
        w.move(area.x() + 10, area.y() + 10)
        self.app.processEvents()
        # Offscreen Qt can expose a 400 x 400 logical desktop at 200%.
        # The original size and position must be restored wherever they fit.
        size = w.size()
        size.setWidth(min(size.width(), area.width() - 18))
        size.setHeight(min(size.height(), area.height() - 44))
        origin = QPoint(min(w.x(), area.x() + area.width() - 18 - size.width()),
                        min(w.y(), area.y() + area.height() - 44 - size.height()))
        for maximize in (False, True):
            if maximize:
                w.showMaximized()
                self.app.processEvents()
            w.close()
            w = self.open_window()
            self.assertEqual(w.size(), size)
            self.assertLessEqual((w.pos() - origin).manhattanLength(), 1)

    def test_at_panel_limit_reuse_tick_locations_until_layout_changes(self):
        w = self.w
        self.queue(self.row(panel_widths="10 " * 999, height_mm="4000", bleed_mm="20",
                            overlap_mm="2", overlap_marks=True))
        c = w.canvas
        c.grab()
        ticks = c._ticks
        self.assertEqual(len(ticks), 4 * 998)
        c.zoom_by(1.02)
        c.grab()
        self.assertIs(c._ticks, ticks)
        w.methods.buttons()[1].click()
        c.grab()
        self.assertEqual(len(c._ticks), 2 * 998)
        w.mark_toggle.click()
        c.grab()
        self.assertIsNone(c._ticks)

    def drag(self, kind, delta=0):
        canvas = self.w.canvas
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        if kind == QEvent.Type.MouseButtonPress:
            self.origin = QPointF(canvas.seam_x(0), canvas.page_rect().top() - 4)
        point = self.origin + QPointF(delta, 0)
        self.app.sendEvent(canvas, QMouseEvent(
            kind, point, canvas.mapToGlobal(point), none if kind == QEvent.Type.MouseMove else left,
            none if kind == QEvent.Type.MouseButtonRelease else left, Qt.KeyboardModifier.NoModifier,
        ))

    def test_keyboard_change_supersedes_a_drag_above_the_image(self):
        self.queue()
        w = self.w
        self.drag(QEvent.Type.MouseButtonPress)
        self.drag(QEvent.Type.MouseMove, 7)
        self.assertNotEqual(w.profile.panel_widths, "18 18")
        w.count.setValue(3)
        self.drag(QEvent.Type.MouseMove, 23)
        self.drag(QEvent.Type.MouseButtonRelease, 25)
        self.assertEqual(w.profile.panel_widths, "12 12 12")
        self.assertIsNone(w.canvas._drag)

    def test_drag_does_not_follow_another_row_or_overwrite_a_pending_edit(self):
        a, b = self.queue(self.row(), self.row(self.png("Lobby"), panel_widths="20 26"))
        w = self.w
        self.drag(QEvent.Type.MouseButtonPress)
        w.tree.select_key(b)
        self.drag(QEvent.Type.MouseButtonRelease, 5)
        self.wait()
        self.assertEqual(w.profile.panel_widths, "20 26")
        w.tree.select_key(a)
        self.wait()
        self.drag(QEvent.Type.MouseButtonPress)
        w.count.setText("9")
        self.drag(QEvent.Type.MouseButtonRelease, 5)
        self.assertEqual(w.profile.panel_widths, "18 18")
        self.assertEqual(w.profile.pending_panel_count, "9")

    def test_fit_resize_and_hiding_guides_stop_a_drag(self):
        self.queue()
        w = self.w
        for action in (w.canvas.fit, lambda: w.resize(980, 678), w.show_guides.click):
            self.drag(QEvent.Type.MouseButtonPress)
            self.assertIsNotNone(w.canvas._drag)
            w.canvas.zoom_by(1.2)
            self.assertEqual(w.canvas.zoom, 1)
            action()
            self.app.processEvents()
            self.drag(QEvent.Type.MouseButtonRelease, 12)
            self.assertEqual(w.profile.panel_widths, "18 18")
            self.assertIsNone(w.canvas._drag)

    def test_settings_inputs_do_not_swallow_artwork_file_drops(self):
        self.queue()
        fields = self.w.inspector.findChildren(QLineEdit)
        self.assertGreaterEqual(len(fields), 9)
        self.assertFalse([f.accessibleName() for f in fields if f.acceptDrops()])

    def test_themes_do_not_change_layout_values_or_placements(self):
        w = self.w
        self.queue(self.row(panel_widths="17.999999 18.000001", overlap_marks=True))
        before = w.profile.panel_widths, w.canvas.page_rect()
        for theme in THEMES:
            with self.subTest(theme=theme):
                w.set_theme(theme)
                self.app.processEvents()
                self.assertFalse(w.grab().isNull())
                self.assertEqual(w.theme, theme)
                self.assertEqual(before, (w.profile.panel_widths, w.canvas.page_rect()))
                self.assertTrue(w.mark_toggle.isChecked())
                self.assertEqual(w.count.text(), "2")
        w.close()
        other = self.open_window()
        self.assertEqual(other.theme, w.theme)

    def test_long_paths_and_queue_controls_fit_on_small_work_areas(self):
        w = self.w
        self.queue(self.row(output_name="Mural " * 24))
        w.toggle_inspector.click()
        w.set_directory(Path("C:/") / ("Long output directory " * 14))
        area = w.screen().availableGeometry()
        for width, height in ((720, 450), (760, 540), (850, 660), (1136, 690), (1280, 880)):
            width = max(720, min(width, area.width() - 30))
            height = max(450, min(height, area.height() - 60))
            with self.subTest(size=(width, height)):
                w.resize(width, height)
                w.drawer.explicit = None
                w.drawer._fit()
                self.app.processEvents()
                self.assertEqual((w.width(), w.height()), (width, height))
                self.assertTrue(w.canvas.isVisible())
                self.assertGreater(w.canvas.height(), 100)
                for control in (w.run, w.browse, w.menu_button, w.apply_count, w.folder, w.status):
                    bounds = QRect(control.mapTo(w, QPoint()), control.size())
                    self.assertTrue(w.rect().contains(bounds), (control.objectName(), bounds))
                self.assertEqual(w.folder.toolTip(), str(w.directory))
                w.drawer.show_panel("queue")
                self.app.processEvents()
                self.assertTrue(w.tree.isVisible())
                self.assertTrue(w.run.isVisible())
                self.assertGreater(w.tree.viewport().height(), 26)
                self.assertEqual(w.preview_area.isVisible(), height >= 605)
                w.drawer.toggle("queue")
                self.assertTrue(w.preview_area.isVisible())

    def test_changed_default_output_and_reset_are_written_to_recovery(self):
        from src.artboard_cutter_core.jobs import load_recovery_job

        w = self.w
        self.queue()
        w.reset()
        w.set_directory(self.root / "Finish")
        w.save_recovery()
        w.session.writer.flush()
        restored, directory = load_recovery_job(w.session.path)
        self.assertEqual(str(w.directory), directory)
        self.assertEqual(float(restored[0].panel_widths), w.profile.original_width_mm)
        self.assertEqual(float(restored[0].height_mm), w.profile.original_height_mm)

    def test_raster_pdf_preset_overrides_remembered_raster_format_in_preserve_mode(self):
        w = self.w
        self.queue(self.row(export_format="TIFF", raster_export_format="TIFF"))
        w.toggle_inspector.click()
        w.mode.setCurrentText("Raster PDF")
        with patch("src.artboard_cutter_ui.session.QInputDialog.getText", return_value=("PDF", True)):
            w.save_preset()
        w.mode.setCurrentText("JPG")
        w.mode.setCurrentText("Lossless PDF")
        w.apply_preset()
        self.assertEqual(w.mode.currentText(), "Raster PDF")
        self.assertEqual((w.profile.export_format, w.profile.raster_export_format), ("PDF", "PDF"))
        self.assertTrue(w.raster.isVisible())

    def test_mark_pixels_in_both_bleeds_follow_direction_length_and_opacity(self):
        Image.new("RGB", (480, 240), "white").save(self.source)
        self.queue(self.row(panel_widths="100 100", height_mm="80", bleed_mm="20", overlap_mm="20",
                            overlap_marks=True, overlap_mark_opacity="37"))
        w, c = self.w, self.w.canvas
        w.show_guides.click()

        def proof():
            self.app.processEvents()
            img = c.grab().toImage()
            box, ratio, scale = c.page_rect(), img.devicePixelRatio(), c.scale

            def gray(x_mm, y_mm):
                x = round((box.left() + x_mm * scale) * ratio)
                y = round((box.top() + y_mm * scale) * ratio)
                return min(img.pixelColor(i, y).red() for i in range(x-3, x+4))
            return gray

        shared = proof()
        for x in (110, 130):
            for y in (1, 9, 111, 119):
                self.assertAlmostEqual(shared(x, y), 161, delta=3)
            for y in (11, 15, 60, 105, 109):
                self.assertEqual(shared(x, y), 255)
        w.methods.buttons()[1].click()
        w.percent.setText("100")
        left = proof()
        self.assertEqual(c.options.overlap_mark_opacity, 100)
        # Qt can round a one-pixel stroke to gray 1 at fractional preview scales.
        for y in (5, 115):
            self.assertAlmostEqual(left(100, y), 0, delta=1)
        self.assertEqual(left(110, 5), 255)
        self.assertEqual(left(130, 115), 255)
        w.mark_toggle.click()
        self.assertEqual(proof()(100, 5), 255)
