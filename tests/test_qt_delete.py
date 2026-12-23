"""The Delete key removes what is selected, and undo brings artboards back as they were."""

import pymupdf as fitz
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_core.jobs import save_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from tests.qt_case import DesktopCase

LEFT = Qt.MouseButton.LeftButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
CONTROL = Qt.KeyboardModifier.ControlModifier


class DeleteKeyTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1300, 865)
        self.c = self.w.canvas

    def open(self, count=3, **changes):
        # Adding a file stores its full path. Windows can hand out the temporary folder in short form (RUNNER~1).
        files = [self.png(f"Wall{n}").resolve() for n in range(count)]
        self.keys = self.queue(*(self.row(file, selected=False, **changes) for file in files))
        self.wait(lambda: len(self.c.cache.thumbs) == count)
        return self.keys

    def click(self, key, modifier=Qt.KeyboardModifier.NoModifier):
        QTest.mouseClick(self.c, LEFT, modifier, self.c.scene.visible(self.c)[key].center().toPoint())
        self.wait()

    def press(self, key, modifier=Qt.KeyboardModifier.NoModifier, widget=None):
        QTest.keyClick(widget or self.c, key, modifier)
        self.wait()

    def gaps(self, first, *rest):
        rects = self.c.scene.rects
        return [(round(rects[k].x() - rects[first].x(), 6), round(rects[k].y() - rects[first].y(), 6)) for k in rest]

    def names(self):
        tree = self.w.tree
        self.assertEqual(list(tree.items), list(tree.profiles))
        self.assertEqual(self.c.scene.boards.keys(), tree.profiles.keys())
        return [p.file_name for p in tree.profiles.values()]

    def test_delete_undo_and_redo_on_the_canvas(self):
        a, b, c = self.open()
        w = self.w
        self.click(b)
        w.height_edit.setText("25")
        w.height_edit.editingFinished.emit()
        w.canvas.scene.rects[b].translate(7, 60)
        w.canvas._moved()
        gaps = self.gaps(a, b, c)
        self.press(Qt.Key.Key_Delete)
        self.assertEqual(self.names(), ["Wall0", "Wall2"])
        self.assertIn("Removed Wall1. Ctrl+Z", w.status.toolTip())
        self.assertTrue((self.root / "Wall1.png").exists())
        # Nothing is selected now, so a second press leaves the rest alone.
        self.press(Qt.Key.Key_Delete)
        self.assertEqual(self.names(), ["Wall0", "Wall2"])
        self.press(Qt.Key.Key_Z, CONTROL)
        self.assertEqual(self.names(), ["Wall0", "Wall1", "Wall2"])
        self.assertEqual((w.active, w.profile.height_mm, w.tree.checked), (b, "25", {b}))
        self.assertEqual(self.gaps(a, b, c), gaps)  # the arrangement is the same
        self.press(Qt.Key.Key_Y, CONTROL)
        self.assertEqual(self.names(), ["Wall0", "Wall2"])
        self.press(Qt.Key.Key_Z, CONTROL)
        self.press(Qt.Key.Key_Z, CONTROL)  # then the height
        self.assertEqual(w.profiles[b].height_mm, "18")
        self.press(Qt.Key.Key_Y, CONTROL)
        self.assertEqual(w.profiles[b].height_mm, "25")
        self.press(Qt.Key.Key_Y, CONTROL)
        self.assertEqual(self.names(), ["Wall0", "Wall2"])

    def test_undo_takes_back_the_newest_change_first(self):
        a, b, _ = self.open()
        w = self.w
        self.click(b)
        self.press(Qt.Key.Key_Delete)
        self.click(a)
        w.height_edit.setText("30")
        w.height_edit.editingFinished.emit()
        w.undo.click()
        self.assertEqual((w.profile.height_mm, len(w.profiles)), ("18", 2))
        w.undo.click()
        self.wait()
        self.assertEqual(len(w.profiles), 3)
        self.click(a)
        w.height_edit.setText("31")
        w.height_edit.editingFinished.emit()
        w.undo.click()
        w.redo.click()
        self.assertEqual((w.profile.height_mm, len(w.profiles)), ("31", 3))
        self.assertFalse(w.redo.isEnabled())  # a new change ends what could be redone

    def test_several_or_all_artboards(self):
        a, _, c = self.open()
        w = self.w
        self.click(a)
        self.click(c, SHIFT)
        self.press(Qt.Key.Key_Delete)
        self.assertEqual(self.names(), ["Wall1"])
        self.assertIn("2 artboards", w.status.toolTip())
        self.press(Qt.Key.Key_A, CONTROL)
        self.press(Qt.Key.Key_Delete)
        self.assertFalse(w.profiles)
        self.assertTrue(w.welcome.isVisible())
        self.press(Qt.Key.Key_Z, CONTROL, w)
        self.press(Qt.Key.Key_Z, CONTROL)
        self.assertEqual(self.names(), ["Wall0", "Wall1", "Wall2"])
        self.assertFalse(w.welcome.isVisible())
        self.assertFalse(w.undo.isEnabled())

    def test_emptied_job_keeps_its_file_after_undo(self):
        self.open(2)
        w = self.w
        path = self.root / "Booth.artboard-job"
        save_job(path, list(w.profiles.values()), output_dir=self.out)
        w.load_job_path(path)
        self.wait()
        self.assertFalse(w.has_unsaved_changes())
        w.select_all_boards()
        self.press(Qt.Key.Key_Delete)
        self.assertIsNone(w.job_revision)
        w.undo.click()
        self.wait()
        self.assertEqual(w.job_revision.path, path)
        w.replace_queue([])
        self.assertFalse(w.undo.isEnabled())  # another job starts without it

    def test_typing_keeps_the_key(self):
        _, b, _ = self.open()
        self.click(b)
        field = self.w.height_edit
        field.setFocus()
        field.setCursorPosition(0)
        self.press(Qt.Key.Key_Delete, widget=field)
        self.assertEqual(field.text(), "8")
        self.assertEqual(len(self.w.profiles), 3)
        self.w.folder.setFocus()
        self.w.folder.selectAll()
        self.press(Qt.Key.Key_Delete, widget=self.w.folder)
        self.assertEqual((self.w.folder.text(), len(self.w.profiles)), ("", 3))

    def test_file_list_deletes_highlighted_pages_and_undo_rebuilds_the_group(self):
        path = self.root / "Pages.ai"
        with fitz.open() as doc:
            for index in range(3):
                doc.new_page(width=90 + index, height=100)
            doc.save(path)
        w = self.w
        keys = self.queue(self.row(selected=False), *create_artwork_profiles(path), self.row(self.png("Last"), selected=False))
        before = self.names()
        w.drawer.queue_tab.click()
        w.tree.setFocus()
        for key in (keys[2], keys[1], keys[3]):  # the last one takes the group with it
            w.tree.select_key(key)
            self.press(Qt.Key.Key_Delete, widget=w.tree)
        self.assertEqual((len(w.profiles), w.tree.topLevelItemCount()), (2, 2))
        for _ in range(3):
            self.press(Qt.Key.Key_Z, CONTROL, w.tree)
        self.assertEqual(self.names(), before)
        group = w.tree.topLevelItem(1)
        self.assertEqual([group.child(i).data(0, Qt.ItemDataRole.UserRole) for i in range(3)], keys[1:4])
        self.assertEqual((group.text(3), group.text(4)), (f"{len(w.tree.checked)}/3 selected", "Get names"))

    def test_file_added_again_is_not_doubled_by_undo(self):
        a, *_ = self.open(2)
        self.click(a)
        self.press(Qt.Key.Key_Delete)
        self.w.add_files([self.root / "Wall0.png"])
        self.wait()
        self.w.undo.click()
        self.wait()
        self.assertEqual(sorted(self.names()), ["Wall0", "Wall1"])

    def test_manual_piece_only_after_it_was_clicked(self):
        cuts = Cuts(pieces=(Piece(0, 0, 18, 18, group=1), Piece(18, 0, 18, 18, group=2)))
        a, b = self.open(2, cuts=cuts, bleed_mm="0")
        w = self.w
        self.click(a)
        self.assertTrue(self.c.inspector_open)
        box = self.c.page_rect()
        QTest.mouseClick(self.c, LEFT, pos=(box.topLeft() + (box.center() - box.topLeft()) / 2).toPoint())
        self.wait()
        self.press(Qt.Key.Key_Delete)
        self.assertEqual((len(w.profiles), w.profile.cuts.count), (2, 1))
        self.press(Qt.Key.Key_Delete)  # the only piece stays
        self.assertEqual((len(w.profiles), w.profile.cuts.count), (2, 1))
        self.press(Qt.Key.Key_Z, CONTROL)
        self.assertEqual(w.profile.cuts.count, 2)
        QTest.mouseClick(self.c, LEFT, pos=QPoint(3, 3))
        self.wait()
        self.click(b)
        self.press(Qt.Key.Key_Delete)
        self.assertEqual(list(w.profiles), [a])
