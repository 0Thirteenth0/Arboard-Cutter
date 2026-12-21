"""Checks for the tabbed print workspace, previews and outside-only marks."""

from unittest.mock import patch

from PIL import Image, ImageDraw
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_ui.rulers import ticks
from tests.qt_case import DesktopCase


class PrintWorkspaceTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1340, 872)

    def start(self, **overrides):
        values = {"panel_widths": "1000 1000 1000", "height_mm": "1500", "bleed_mm": "10",
                  "overlap_mm": "40", "overlap_marks": True, "export_mode": "PDF Preserve"}
        self.queue(self.row(**(values | overrides)))
        self.w.toggle_inspector.click()
        self.w.piece_editor.modes.button(1).click()
        self.wait()

    def test_thumbnails_show_the_correct_regions_and_real_sheet_sizes(self):
        image = Image.new("RGB", (302, 152), "#ff00ff")
        draw = ImageDraw.Draw(image)
        colors = ["#bb2130", "#23aa10", "#0155ff", "#11ccee"]
        for rect, color in zip(((0, 0, 75, 151), (76, 0, 225, 38), (76, 113, 225, 151), (226, 0, 301, 151)),
                               colors, strict=True):
            draw.rectangle(rect, fill=color)
        image.save(self.source)
        self.start()
        w = self.w
        strip = w.drawer.proofs
        if w.drawer.short:
            self.assertTrue(strip.parentWidget().isHidden())
            w.drawer.proof_tab.click()
            self.wait()
        self.assertTrue(strip.isVisible())
        self.assertEqual([strip.dimensions(i) for i in range(4)],
                         ["780 × 1520 mm", "1540 × 395 mm", "1540 × 395 mm", "780 × 1520 mm"])
        self.assertTrue(w.mark_rule.isVisible())
        # Make the continuation wider than a single display pixel, even on
        # a short proof strip. This also catches the former 10 mm white mask.
        w.overlap.setText("240")
        self.wait()
        preview = strip.viewport().grab().toImage()
        for i, expected in enumerate(colors):
            left = round(strip.cell * i * preview.devicePixelRatio())
            right = round(strip.cell * (i + 1) * preview.devicePixelRatio())
            row = {preview.pixelColor(x, preview.height() // 2).name() for x in range(left, right)}
            self.assertIn(expected, row)
            # The side sheets extend into the magenta opening across their
            # entire height. The middle of the top and bottom sheets does not.
            self.assertEqual("#ff00ff" in row, i in (0, 3))
        w.overlap.setText("40")
        w.methods.buttons()[1].click()
        self.assertEqual(strip.dimensions(3), "800 × 1520 mm")

    def test_print_piece_selection_tracks_canvas_and_nested_rows(self):
        self.start()
        w, e = self.w, self.w.piece_editor
        strip = w.drawer.proofs
        point = QPoint(strip.cell + 43, 31)
        QTest.mouseClick(strip.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(w.canvas.proof_index, 1)
        self.assertEqual(e.title.text(), "LED opening")
        e.modes.button(2).click()
        self.wait()
        QTest.mouseClick(strip.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual((e.index, w.canvas.selected, w.canvas.proof_index), (1, 1, 1))
        self.assertIs(e.tree.currentItem(), e.items[1])
        e.tree.setCurrentItem(e.items[2])
        self.assertEqual((w.canvas.selected, w.canvas.proof_index), (2, 2))
        page = w.canvas.page_rect()
        pos = QPoint(round(page.right() - page.width() / 8), round(page.center().y()))
        QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=pos)
        self.assertEqual((e.index, w.canvas.proof_index), (3, 3))
        self.assertEqual(w.profile.cuts.count, 4)
        w.undo.click()
        self.assertIsNotNone(w.profile.cuts.screen)

    def test_outside_preview_and_inset_warning(self):
        self.start()
        w = self.w
        for mode in (1, 2):
            w.piece_editor.modes.button(mode).click()
            self.wait()
            w.canvas.grab()
            self.assertEqual(len(w.canvas._ticks), 8)
            for tick in w.canvas._ticks:
                self.assertIn(tick.y1(), (0, 1520))
                self.assertEqual(tick.length(), 5)
        cuts = Cuts(pieces=(Piece(10, 20, 1500, 660),)).split(0, 2, horizontal=True)
        self.queue(self.row(panel_widths="3000", height_mm="1500", bleed_mm="10", overlap_mm="40",
                            cuts=cuts, overlap_marks=True))
        self.assertIn("No joins reach the outside bleed", w._feedback)
        self.assertFalse(w.canvas.show_marks)

    def test_jpeg_preview_hides_marks_that_would_cross_trim_blocks(self):
        self.start()
        w = self.w
        w.mode.setCurrentText("JPG")
        w.bleed.setText("1")
        w.dpi.setText("150")
        self.wait()
        w.canvas.grab()
        # A six-pixel final JPEG block needs 1.016 mm even if the
        # assembled trim coordinate rounds to six pixels at 1 mm bleed.
        self.assertIn("Marks skipped (8 of 8)", w._feedback)
        self.assertFalse(w.canvas.show_marks)
        w.bleed.setText("1.05")
        self.assertIn("Marks skipped (6 of 8)", w._feedback)
        self.assertTrue(w.canvas.show_marks)
        self.assertEqual([tick.y1() for tick in w.canvas._ticks], [1502.1, 1502.1])
        w.bleed.setText("0.01")
        self.assertFalse(w.canvas.show_marks)
        self.assertIn("Marks skipped (8 of 8)", w._feedback)
        w.mode.setCurrentText("Lossless PDF")
        self.wait()
        w.canvas.grab()
        self.assertEqual(len(w.canvas._ticks), 8)

    def test_format_tabs_and_footer_stay_in_sync_and_fit(self):
        self.start()
        w = self.w
        w.page_tabs.button(1).click()
        self.assertTrue(w.output_format.isVisible())
        w.output_format.setCurrentText("TIFF")
        self.assertEqual(w.mode.currentText(), "TIFF")
        w.page_tabs.button(0).click()
        self.assertTrue(w.piece_editor.isVisible())
        w.mode.setCurrentText("JPG")
        self.assertTrue(w.raster.isVisible())
        self.assertEqual(w.output_format.currentText(), "JPG")
        w.undo.click()
        self.assertEqual(w.mode.currentText(), w.output_format.currentText())
        w.page_tabs.button(0).click()
        for width, height in ((720, 450), (900, 640), (1280, 800), (1586, 992)):
            w.resize(width, height)
            self.wait()
            self.assertLess(w.mode.geometry().right(), w.run.geometry().left())
            self.assertTrue(w.footer.rect().contains(w.mode.geometry()))
            self.assertTrue(w.footer.rect().contains(w.run.geometry()))
            self.assertGreater(w.folder.width(), 100)
            self.assertTrue(w.preview_area.rect().contains(w.canvas.geometry()))
            self.assertTrue(w.zoom.isVisible())
            self.assertEqual(w.piece_editor.modes.checkedId(), 1)

    def test_large_strip_scrolls_and_keyboard_selection_resets_for_next_source(self):
        self.queue(self.row(panel_widths=" ".join(["100"] * 999), height_mm="100", overlap_mm="4"))
        w = self.w
        strip = w.drawer.proofs
        QTest.keyClick(strip, Qt.Key.Key_End)
        self.assertEqual(w.canvas.proof_index, 998)
        self.assertGreater(strip.horizontalScrollBar().value(), 0)
        self.queue(self.row(self.png("Other")))
        self.assertEqual(w.canvas.proof_index, -1)
        self.assertEqual(strip.horizontalScrollBar().value(), 0)

    def test_rulers_and_motion_do_not_modify_export(self):
        self.start()
        c = self.w.canvas
        before = c.options
        steps = dict(ticks(50, 3000, .25, 900, 88))
        self.assertEqual((steps[50], steps[175], steps[800]), ("0", "500", "3000"))
        self.assertLess(len(list(ticks(-200000, 100000, 4, 800, 88))), 60)
        with patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=True):
            c.smooth_zoom(1.2)
            c.smooth_zoom(1.2)
            self.wait(lambda: c.motion.state() == c.motion.State.Stopped)
            self.assertAlmostEqual(c.zoom, 1.44)
            c.smooth_zoom(1.2)
            c.fit()
            self.assertEqual(c.zoom, 1)
            self.assertEqual(c.motion.state(), c.motion.State.Stopped)
        self.assertEqual(c.options, before)
