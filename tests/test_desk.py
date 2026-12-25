"""The window on the big canvas, with rulers, guides and popups."""

import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pymupdf
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from src.artboard_cutter_desk import look
from src.artboard_cutter_desk.keys import AllKeys
from src.artboard_cutter_desk.window import Desk
from tests.qt_case import desktop_application

APP = desktop_application()

LEFT, NONE, CTRL = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier
ALONG, DOWN = "x", "y"


def drag(widget, start, end, keys=NONE, drop=True):
    start, end = QPoint(*start), QPoint(*end)
    QTest.mousePress(widget, LEFT, keys, start)
    for share in (0.3, 0.6, 1.0):
        QTest.mouseMove(widget, start + (end - start) * share)
    if drop:
        QTest.mouseRelease(widget, LEFT, keys, end)


class DeskTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(mock.patch.dict(os.environ, LOCALAPPDATA=str(self.root / "state")))
        self.enterContext(mock.patch("src.artboard_cutter_core.export.get_logger", return_value=logging.getLogger("isolated-export")))
        font = APP.font()
        self.addCleanup(APP.setFont, font)
        APP.setFont(look.font())
        for name, wide, high in (("Wall", 4000, 2000), ("Sign", 1000, 500)):
            with pymupdf.open() as doc:
                doc.new_page(width=wide * 72 / 25.4, height=high * 72 / 25.4).draw_rect((10, 10, 60, 40), fill=(0.1, 0.4, 0.6))
                doc.save(self.root / f"{name}.pdf")
        self.settings = QSettings(str(self.root / "s.ini"), QSettings.Format.IniFormat)
        self.page = self.make()

    def make(self):
        page = Desk(self.settings)
        self.addCleanup(self.shut_down, page)
        self.said = []
        page.message = lambda title, text, **options: self.said.append((title, text)) or options.get("question", False)
        page.ask_save_changes = lambda: QMessageBox.StandardButton.Discard
        page.set_directory(self.root / "prints")
        page.resize(1300, 850)
        page.show()
        return page

    def shut_down(self, page):
        page.close()
        self.wait(lambda: page._closed)

    def wait(self, done, seconds=60):
        until = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), until)
            APP.processEvents()
            time.sleep(0.01)
        for _ in range(5):
            APP.processEvents()

    def idle(self, page=None):
        page = page or self.page
        self.wait(lambda: not page.busy and not page.pending and not page.workers.pending)

    def add(self, *names):
        self.page.add_files([self.root / f"{name}.pdf" for name in names])
        self.wait(lambda: len(self.page.profiles) >= len(names) and not self.page.canvas.image.isNull())
        self.idle()

    def split(self, page):
        p = page.profile
        p.panel_widths, p.height_mm, p.bleed_mm, p.overlap_mm = "2000 2000", "2000", "20", "40"
        page._sync(edited=True)
        page._commit()

    def corner(self, key):
        """The top left corner of an artboard, as guides count."""
        scene = self.page.canvas.scene
        corner = scene.corners[key] + scene.shift
        return corner.x(), corner.y()

    def test_every_button_and_list_of_the_window_is_over_the_canvas(self):
        self.add("Wall", "Sign")
        page = self.page
        page.pick_boards({page.active})
        self.wait(page.nearby.isVisible)
        for widget in (page.run, page.mode, page.save_flat, page.files_button, page.crop_quick, page.size_quick, page.nearby):
            self.assertTrue(widget.isVisible(), widget)
        self.assertFalse(page.header.isVisible())
        self.assertFalse(page.windows.shown("files"))
        page.files_button.click()
        self.assertTrue(page.tree.isVisible())
        page.pieces_button.click()
        self.assertTrue(page.drawer.proofs.isVisible())
        page.drawer.toggle("log")  # it has the same place
        self.assertTrue(page.drawer.log.isVisible())
        self.assertFalse(page.drawer.proofs.isVisible())

    def test_the_artwork_fits_between_what_floats(self):
        self.add("Wall")
        page = self.page
        top, bottom = page.stage.covered()
        box = page.canvas.page_rect()
        self.assertGreater(box.top(), top)
        self.assertLess(box.bottom(), page.canvas.height() - bottom)
        page.files_button.click()
        self.assertGreater(page.canvas.page_rect().left(), page.windows.windows["files"].geometry().right())

    def test_the_settings_stay_clear_of_the_bars(self):
        self.add("Wall", "Sign")
        page = self.page
        page.pick_boards({page.active})
        self.assertTrue(page.inspector.isVisible())
        for point in (QPoint(0, 0), QPoint(5000, 5000)):
            page.inspector.park(point)
            for bar in (page.stage.left, page.stage.right, page.stage.low_left, page.stage.low_right):
                self.assertFalse(page.inspector.geometry().intersects(bar.geometry()))

    def test_the_folder_opens_its_window(self):
        self.page.edit_folder()
        self.assertTrue(self.page.folder.isVisible())
        self.assertTrue(self.page.output_button.isChecked())

    def test_guides_come_out_of_both_rulers(self):
        self.add("Wall")
        page, canvas = self.page, self.page.canvas
        box = canvas.page_rect()
        drag(canvas, (600, 6), (600, round(box.top() + 500 * canvas.scale)))
        drag(canvas, (6, 400), (round(box.left() + 1000 * canvas.scale), 400))
        self.assertEqual([axis for axis, _ in page.guides.rows], [DOWN, ALONG])
        zero = page._zero()
        self.assertAlmostEqual(page.guides.rows[0][1] - zero[1], 500, delta=3)
        self.assertAlmostEqual(page.guides.rows[1][1] - zero[0], 1000, delta=3)

    def test_the_rulers_count_from_the_finished_artwork(self):
        self.add("Wall")
        page, canvas = self.page, self.page.canvas
        self.split(page)
        self.idle()
        at = page._on_screen(*page._zero())
        self.assertAlmostEqual(at.x(), canvas.page_rect().left() + 20 * canvas.scale, delta=0.01)
        self.assertAlmostEqual(at.y(), canvas.page_rect().top() + 20 * canvas.scale, delta=0.01)

    def test_a_dragged_artboard_meets_a_guide_and_ctrl_leaves_it_out(self):
        self.add("Wall", "Sign")
        page, canvas = self.page, self.page.canvas
        key = next(k for k, p in page.profiles.items() if "Sign" in p.file_name)
        x, _ = self.corner(key)
        page.guides.set_rows([(ALONG, x + 300)])
        by = round(300 * canvas.scale) + 4
        for keys, met in ((CTRL, False), (NONE, True)):
            box = canvas.scene.rect(key, canvas.scale, canvas._center() + canvas.pan).center()
            start = round(box.x()), round(box.y())
            QTest.mousePress(canvas, LEFT, NONE, QPoint(*start))
            for share in (0.5, 1.0):
                canvas._drag_board(QPointF(start[0] + by * share, start[1] + 37 * share), keys)
            left = canvas.scene.rects[key].left() + canvas.scene.shift.x()
            self.assertEqual(abs(left - x - 300) < 0.01, met)
            canvas.cancel_drag()

    def test_a_guide_stays_where_it_is_when_an_artboard_is_moved(self):
        self.add("Wall", "Sign")
        page, canvas = self.page, self.page.canvas
        wall, sign = page.profiles
        page.guides.set_rows([(ALONG, self.corner(wall)[0] + 700)])
        before = page._on_screen(page.guides.rows[0][1], 0).x()
        box = canvas.scene.rect(sign, canvas.scale, canvas._center() + canvas.pan).center()
        drag(canvas, (round(box.x()), round(box.y())), (round(box.x()) + 90, round(box.y()) + 60))
        self.assertAlmostEqual(page.guides.rows[0][1], self.corner(wall)[0] + 700, delta=0.01)
        self.assertAlmostEqual(page._on_screen(page.guides.rows[0][1], 0).x(), before, delta=0.5)

    def test_a_guide_keeps_to_the_first_artboard_when_another_one_is_added(self):
        self.add("Wall")
        first, = self.page.profiles
        self.page.guides.set_rows([(ALONG, self.corner(first)[0] + 700)])
        self.add("Wall", "Sign")
        self.assertAlmostEqual(self.page.guides.rows[0][1], self.corner(first)[0] + 700, delta=0.01)

    def test_a_joint_between_panels_meets_a_guide(self):
        self.add("Wall")
        page, canvas = self.page, self.page.canvas
        self.split(page)
        self.idle()
        page.guides.set_rows([(ALONG, page._zero()[0] + 1500)])
        y = round(canvas.page_rect().center().y())
        seam = round(canvas.seam_x(0))
        drag(canvas, (seam, y), (seam - round(500 * canvas.scale) + 4, y))
        self.assertEqual([round(float(w), 1) for w in page.profile.panel_widths.split()], [1500, 2500])

    def test_guides_come_back_with_their_job(self):
        self.add("Wall", "Sign")
        page = self.page
        path = self.root / "Wall.artboard-job"
        first = next(iter(page.profiles))
        page.guides.set_rows([(ALONG, self.corner(first)[0] + 700), (DOWN, self.corner(first)[1] + 250)])
        page.save_job_path(path)
        self.idle()
        self.assertEqual(page._kept_guides(), {str(path): [["x", 700.0], ["y", 250.0]]})
        self.assertFalse(page.has_unsaved_changes())
        page.replace_queue([])
        self.assertEqual(page.guides.rows, [])
        page.load_job_path(path)
        self.wait(lambda: len(page.profiles) == 2)
        self.idle()
        first = next(iter(page.profiles))
        x, y = self.corner(first)
        self.assertEqual([axis for axis, _ in page.guides.rows], [ALONG, DOWN])
        self.assertAlmostEqual(page.guides.rows[0][1], x + 700, delta=0.01)
        self.assertAlmostEqual(page.guides.rows[1][1], y + 250, delta=0.01)
        page.guides.clear()
        self.assertEqual(page._kept_guides(), {})

    def test_only_the_canvas_has_no_bars(self):
        self.add("Wall")
        page = self.page
        page.files_button.click()
        page.canvas.setFocus()
        QTest.keyClick(page.canvas, Qt.Key.Key_Tab)
        APP.processEvents()
        for widget in (page.stage.left, page.stage.right, page.stage.tools, page.keys, page.windows.windows["files"], page.nearby):
            self.assertFalse(widget.isVisible() and widget.width() > 0, widget)
        QTest.keyClick(page.canvas, Qt.Key.Key_Tab)
        self.assertTrue(page.windows.windows["files"].isVisible())

    def test_the_menu_has_everything(self):
        self.add("Wall", "Sign")
        menu = self.page._menus()
        self.addCleanup(menu.close)
        said = {a.text().split("\t")[0] for part in menu.actions() if part.menu() for a in part.menu().actions()}
        for text in ("Open job…", "Save job as…", "Batch size…", "Crop…", "Rulers", "Guides", "Snapping", "Activity log", "Appearance"):
            self.assertIn(text, said)
        self.assertNotIn("Planned walls", said)

    def test_what_cannot_be_done_is_said_in_a_popup(self):
        self.add("Wall")
        self.page.select_artboard(False)
        self.page.export()
        self.assertTrue(self.page.popup.isVisible())
        self.assertEqual(self.page.popup.title.text(), "Select at least one artboard to export.")

    def test_a_length_box_works_out_sums(self):
        self.add("Wall")
        page = self.page
        page.pick_boards({page.active})
        page.height_edit.setFocus()
        page.height_edit.selectAll()
        QTest.keyClicks(page.height_edit, "3000/2")
        QTest.keyClick(page.height_edit, Qt.Key.Key_Return)
        self.assertEqual(float(page.profile.height_mm), 1500)

    def test_a_picture_with_few_dots_keeps_the_size_it_was_saved_with(self):
        Image.new("RGB", (400, 200)).save(self.root / "Banner.jpg", dpi=(10, 10))
        self.page.add_files([self.root / "Banner.jpg"])
        self.wait(lambda: self.page.profiles)
        self.idle()
        p = self.page.profile
        self.assertEqual((float(p.panel_widths), float(p.height_mm)), (1016, 508))

    def test_artwork_that_was_changed_elsewhere_is_shown_again(self):
        self.add("Wall")
        page = self.page
        page.look_again()
        self.assertFalse(page.next_preview or page.current_preview)
        with pymupdf.open() as doc:
            doc.new_page(width=4000 * 72 / 25.4, height=2000 * 72 / 25.4).draw_rect((0, 0, 9000, 9000), fill=(1, 0, 0))
            doc.save(self.root / "Wall.pdf")
        page.look_again()
        self.wait(lambda: not page.canvas.image.isNull() and page.canvas.image.pixelColor(20, 20).red() > 200)

    def test_the_list_of_all_keys_is_dark(self):
        self.page.all_keys()
        keys = self.page.findChild(AllKeys)
        self.addCleanup(keys.close)
        APP.processEvents()
        self.assertLess(keys.grab().toImage().pixelColor(keys.width() // 2, keys.height() - 40).lightness(), 60)

    def test_old_themes_are_dark_and_high_contrast_stays(self):
        for theme, dark in (("Soft Blue", True), ("Dark Pro", True), ("High Contrast", False)):
            self.page.set_theme(theme)
            self.assertEqual(self.page.colors["desk"] == look.CANVAS, dark)


if __name__ == "__main__":
    unittest.main()
