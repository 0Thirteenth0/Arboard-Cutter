"""The crop window: drawing and typing the frame, one undo, and what the export then makes."""

from unittest.mock import patch

import pymupdf as fitz
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_ui.cropping import WHOLE, CropDialog
from tests.qt_case import DesktopCase

LEFT = Qt.MouseButton.LeftButton
CONTROL = Qt.KeyboardModifier.ControlModifier


class CropWindowTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1300, 865)

    def poster(self, **changes):
        """1000 x 1500 mm at 1:10, with a white strip of 100 mm below it."""
        path = self.root / "Poster.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=450)
            page.draw_rect(fitz.Rect(0, 0, 300, 420), color=None, fill=(.9, .1, .2))
            page.insert_text((60, 200), "Seoul", fontsize=60)
            doc.save(path)
        self.source = path.read_bytes()
        values = dict(selected=False, panel_widths="1000", height_mm="1500", original_width_mm=105.83333,
                      original_height_mm=158.75, export_mode="Lossless PDF", preserve_vectors=True)
        self.key, = self.queue(self.row(path, **{**values, **changes}))
        self.wait()
        return self.w.profiles[self.key]

    def crop(self, act, start=None):
        seen = []

        def use(dialog):
            dialog.show()
            self.wait()
            seen.append(True)
            act(dialog)
            return dialog.result()
        with patch.object(CropDialog, "exec", use):
            (start or self.w.crop_button.click)()
        self.wait()
        return bool(seen)

    def drag(self, view, start, end):
        a, b = (view.place((x, y, x, y)).topLeft().toPoint() for x, y in (start, end))
        QTest.mousePress(view, LEFT, pos=a)
        QTest.mouseMove(view, (a + b) / 2)
        QTest.mouseMove(view, b)
        QTest.mouseRelease(view, LEFT, pos=b)

    def test_drag_a_side_then_undo_and_redo(self):
        p = self.poster()

        def act(dialog):
            self.drag(dialog.view, (.5, 1), (.5, .5))
            self.assertAlmostEqual(dialog.view.crop[3], .5, 2)
            dialog.apply.click()
        self.assertTrue(self.crop(act))
        self.assertAlmostEqual(float(p.height_mm), 750, delta=8)
        self.assertEqual(p.panel_widths, "1000")
        self.assertIn("The original file stays whole", self.w.status.toolTip())
        crop = p.crop
        self.w.activateWindow()
        self.wait()
        QTest.keyClick(self.w.canvas, Qt.Key.Key_Z, CONTROL)
        self.wait()
        self.assertEqual((self.w.profiles[self.key].crop, self.w.profiles[self.key].height_mm), (None, "1500"))
        QTest.keyClick(self.w.canvas, Qt.Key.Key_Y, CONTROL)
        self.wait()
        self.assertEqual(self.w.profiles[self.key].crop, crop)
        self.assertEqual((self.root / "Poster.pdf").read_bytes(), self.source)

    def test_the_canvas_shows_only_what_is_kept(self):
        self.poster()
        self.w.set_crop((0, 0, 1, .5))
        self.wait()
        image = self.w.canvas.image
        self.assertAlmostEqual(image.width() / image.height(), 300 / 225, 1)
        self.w.remove_crop(self.key)
        self.wait()
        image = self.w.canvas.image
        self.assertAlmostEqual(image.width() / image.height(), 300 / 450, 1)
        self.assertEqual(self.w.profile.height_mm, "1500")

    def test_white_edges_and_the_real_export(self):
        p = self.poster()

        def act(dialog):
            dialog.white.click()
            self.wait(lambda: dialog.white.isEnabled())
            self.assertAlmostEqual(float(dialog.fields["Bottom"].text()), 100, delta=2)
            self.assertEqual(dialog.fields["Top"].text(), "0")
            dialog.apply.click()
        self.crop(act)
        self.assertAlmostEqual(float(p.height_mm), 1400, delta=2)
        from src.artboard_cutter_core.batch import validate_profile  # noqa: PLC0415
        from src.artboard_cutter_core.export import ExportOptions, process_file  # noqa: PLC0415
        now = validate_profile(p, preview=True)
        made, = process_file(self.root / "Poster.pdf", ExportOptions(
            bleed_mm=0, widths_mm=list(now.widths_mm), height_mm=now.height_mm, overlap_mm=0, dpi=100,
            output_root=self.root / "out", preserve_vectors=True, crop=p.crop)).output_paths
        with fitz.open(made) as doc:
            self.assertIn("Seoul", doc[0].get_text())
            pix = doc[0].get_pixmap(dpi=10, alpha=False)
            self.assertLess(pix.pixel(pix.width // 2, pix.height - 2)[1], 60)  # red to the bottom, the last row is only partly on the page

    def test_numbers_set_the_frame(self):
        self.poster()

        def act(dialog):
            for name, value in (("Left", "100"), ("Width", "500"), ("Top", "150"), ("Height", "600")):
                field = dialog.fields[name]
                field.setFocus()
                field.selectAll()
                QTest.keyClicks(field, value)
            for got, wanted in zip(dialog.view.crop, (.1, .1, .6, .5), strict=True):
                self.assertAlmostEqual(got, wanted, 6)
            self.assertEqual(dialog.fields["Right"].text(), "400")
            before = dialog.view.crop
            for bad in ("0", "5000", "-3", "x"):
                field = dialog.fields["Width"]
                field.setFocus()
                field.selectAll()
                QTest.keyClicks(field, bad)
            self.assertLessEqual(dialog.view.crop[2], 1)
            self.assertGreater(dialog.view.crop[2], dialog.view.crop[0])
            self.assertEqual(before[1], dialog.view.crop[1])
            dialog.cancel.click()
        self.crop(act)
        self.assertIsNone(self.w.profile.crop)
        self.assertEqual(self.w.profile.height_mm, "1500")

    def test_move_draw_zoom_and_keys(self):
        self.poster()

        def act(dialog):
            view = dialog.view
            view.set_crop((.2, .2, .6, .6))
            self.drag(view, (.4, .4), (.5, .4))
            self.assertAlmostEqual(view.crop[0], .3, 2)
            self.assertAlmostEqual(view.crop[2] - view.crop[0], .4)
            self.drag(view, (.4, .4), (3, 3))  # stops at the edge
            self.assertAlmostEqual(view.crop[2], 1)
            self.assertAlmostEqual(view.crop[3] - view.crop[1], .4)
            self.drag(view, (.1, .1), (.3, .3))  # outside the frame draws a new one
            for got, wanted in zip(view.crop, (.1, .1, .3, .3), strict=True):
                self.assertAlmostEqual(got, wanted, 2)
            before = view.crop
            QTest.keyClick(view, Qt.Key.Key_Right)
            self.assertAlmostEqual(view.crop[0] - before[0], 1 / 1000)
            QTest.keyClick(view, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
            self.assertAlmostEqual(view.crop[1] - before[1], 10 / 1500)
            spot = QPointF(view.width() / 2 + 40, view.height() / 2 - 30)
            under = view.shares(spot)
            view.zoom_at(6, spot)
            for a, b in zip(under, view.shares(spot), strict=True):
                self.assertAlmostEqual(a, b)
            self.wait(lambda: view.closer is not None)
            self.assertGreater(view.closer.width() / (view.closer_at[2] - view.closer_at[0]), view.image.width() * 1.5)
            view.fit()
            QTest.mouseDClick(view, LEFT, pos=QPoint(3, 3))
            self.assertEqual(view.zoom, 1)
            dialog.whole.click()
            self.assertEqual(view.crop, WHOLE)
            dialog.apply.click()
        self.crop(act)
        self.assertIsNone(self.w.profile.crop)

    def test_open_again_shows_the_whole_artwork_and_the_frame(self):
        self.poster()
        self.w.set_crop((.1, .2, .9, .8))
        self.wait()

        def act(dialog):
            self.assertEqual(dialog.view.crop, (.1, .2, .9, .8))
            self.assertAlmostEqual(dialog.view.image.width() / dialog.view.image.height(), 300 / 450, 2)
            self.assertEqual((dialog.fields["Width"].text(), dialog.fields["Left"].text()), ("800", "100"))
        self.crop(act, lambda: self.w.crop_artboard(self.key))

    def test_led_and_manual_layouts_say_why_not(self):
        p = self.poster()
        p.cuts = Cuts(pieces=(Piece(0, 0, 500, 500),))
        self.w._sync()
        self.assertFalse(self.crop(lambda dialog: None, lambda: self.w.crop_artboard(self.key)))
        self.assertIn("Vertical", self.w.status.toolTip())
        self.assertIsNone(p.crop)
