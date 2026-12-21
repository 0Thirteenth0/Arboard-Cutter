"""Selection, gesture and file safety at the boundary between preview and printing."""
from threading import Event
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_core.profiles import create_artwork_profiles
from tests.qt_case import DesktopCase

LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


class SelectionSafetyTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1200, 820)
        self.canvas = self.w.canvas
        self.app.processEvents()

    def test_mixed_preserves_formats_until_choice_then_only_changes_selection(self):
        w = self.w
        a, b, c = self.queue(self.row(export_mode="PDF Preserve"),
                             self.row(self.png("Hall"), export_format="JPG"),
                             self.row(self.png("Other"), selected=False))
        self.assertEqual(w.mode.currentIndex(), -1)
        self.assertEqual(w.mode.placeholderText(), "Mixed formats")
        w.export()
        self.wait()
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ["Hall_1.jpg", "Hall_2.jpg", "Wall_1.pdf", "Wall_2.pdf"])
        self.assertIn("1 × Lossless PDF", self.messages[-1][1])
        self.assertIn("1 × JPG", self.messages[-1][1])
        w.tree.select_key(c)
        self.wait()
        w.mode.setCurrentText("TIFF")
        self.assertEqual(w.active, c)
        self.assertEqual([p.export_format for p in w.profiles.values()], ["TIFF", "TIFF", "PDF"])
        self.assertEqual(w.output_format.currentText(), "Raster PDF")
        w.set_directory(self.root / "tiffs")
        w.export()
        self.wait()
        self.assertEqual(sorted(p.name for p in w.directory.iterdir()),
                         ["Hall_1.tif", "Hall_2.tif", "Wall_1.tif", "Wall_2.tif"])
        for path in w.directory.iterdir():
            with Image.open(path) as im:
                self.assertEqual(im.format, "TIFF")
                self.assertEqual(im.convert("RGB").getpixel((10, 10)), (111, 83, 202))
        w.tree.select_key(b)
        self.wait()
        w.undo.click()
        self.assertEqual(w.profiles[b].export_format, "JPG")
        self.assertEqual(w.mode.currentIndex(), -1)
        w.tree.check([a], False)
        self.assertEqual(w.mode.currentText(), "JPG")

    def test_ctrl_a_during_import_waits_for_every_artboard(self):
        w = self.w
        slow = self.png("Slow")
        ready, resume = Event(), Event()

        def read(path, **kw):
            # Import expands Windows short names such as RUNNER~1 in TEMP.
            if slow.samefile(path):
                ready.set()
                resume.wait(6)
            return create_artwork_profiles(path, **kw)

        with patch("src.artboard_cutter_ui.library.create_artwork_profiles", side_effect=read):
            try:
                w.add_files([self.source, slow])
                self.wait(ready.is_set)
                self.assertEqual(len(w.profiles), 1)
                self.canvas.setFocus()
                QTest.keyClick(self.canvas, Qt.Key.Key_A, CTRL)
                QTest.keyClick(self.canvas, Qt.Key.Key_Return, CTRL)
                self.assertFalse(w.run.isEnabled())
                self.assertFalse(w.busy)
            finally:
                resume.set()
            self.wait()
        self.assertEqual(len(w.profiles), 2)
        self.assertEqual(self.canvas.selected_boards, set(w.profiles))
        w.run.click()
        self.wait()
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["Slow_1.pdf", "Wall_1.pdf"])

    def test_escape_cancels_pending_select_all(self):
        self.queue()
        self.w.add_files([self.png("Slow")])
        self.w.select_all_boards()
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.wait()
        self.assertFalse(self.w.tree.checked)
        self.assertFalse(self.w.run.isEnabled())

    def test_shortcut_during_marquee_cannot_print_old_selection(self):
        a, b = self.queue(self.row(), self.row(self.png("Hall"), selected=False))
        c = self.canvas
        bounds = c.scene.visible(c)[b]
        QTest.mousePress(c, LEFT, SHIFT, bounds.topLeft().toPoint() - QPoint(4, 4))
        QTest.mouseMove(c, bounds.center().toPoint())
        self.assertEqual(c.highlighted_boards, {a, b})
        QTest.keyClick(c, Qt.Key.Key_Return, CTRL)
        QTest.mouseRelease(c, LEFT, pos=bounds.center().toPoint())
        self.wait()
        self.assertFalse(self.out.exists())
        self.assertEqual(c.selected_boards, {a, b})

    def test_escape_restores_layout_and_done_state_without_an_undo_entry(self):
        c = self.canvas
        piece = Piece(9, 4, 18, 10)
        for cuts in (None, Cuts(screen=piece), Cuts(pieces=(piece,))):
            with self.subTest(cuts=cuts):
                p = self.row(cuts=cuts, output_status="Done", panel_widths="18.0000 18")
                a, _ = self.queue(p, self.row(self.png("Hall"), selected=False))
                self.w.pick_board(a)
                start = c.page_rect().center().toPoint()
                QTest.mousePress(c, LEFT, pos=start)
                QTest.mouseMove(c, start + QPoint(25, 0))
                self.assertNotEqual((p.cuts, p.panel_widths), (cuts, "18.0000 18"))
                QTest.keyClick(c, Qt.Key.Key_Escape)
                QTest.mouseRelease(c, LEFT, pos=start + QPoint(65, 0))
                self.assertEqual((p.cuts, p.panel_widths, p.output_status), (cuts, "18.0000 18", "Done"))
                self.assertEqual(c.selected_boards, {a})
                self.assertFalse(self.w.history[a].undo)

    def test_missing_artwork_clears_proof_and_retry_reloads_same_revision(self):
        a, _ = self.queue(self.row(), self.row(self.png("Hall"), selected=False))
        c = self.canvas
        self.assertFalse(c.image.isNull())
        moved = self.source.rename(self.root / "moved.png")
        self.w.export()
        self.wait()
        self.assertTrue(c.image.isNull())
        self.assertIn(a, c.cache.failed)
        self.assertFalse(self.out.exists())
        moved.rename(self.source)
        self.w.retry()
        self.wait()
        self.assertNotIn(a, c.cache.failed)
        self.assertFalse(c.image.isNull())
        self.assertTrue((self.out / "Wall_1.pdf").exists())
