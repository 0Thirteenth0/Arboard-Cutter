"""Canvas selection controls export. Opening a preview or closing the inspector does not."""
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_ui.backend import SAMPLE_PATH
from tests.qt_case import DesktopCase

LEFT = Qt.MouseButton.LeftButton
MIDDLE = Qt.MouseButton.MiddleButton


class ArtboardSelectionTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1340, 872)
        self.c = self.w.canvas

    def expect_selected(self, selected):
        self.app.processEvents()
        self.assertEqual(self.c.inspector_open, selected)
        self.assertEqual(self.w.toggle_inspector.isChecked(), selected)
        self.assertEqual(self.w.inspector.isVisible(), selected)
        self.assertEqual(self.w.separator.isVisible(), selected)

    def click(self, pos, button=LEFT):
        QTest.mouseClick(self.c, button, pos=pos)
        self.app.processEvents()

    def inside(self):
        box = self.c.page_rect()
        return (box.center() - QPointF(box.width() * .25, 0)).toPoint()

    def test_sample_starts_checked_and_deselecting_keeps_preview_and_edits(self):
        w = self.w
        w.add_files([SAMPLE_PATH], sample=True)
        self.wait()
        self.expect_selected(False)
        before = self.c.width()
        key, image = w.active, self.c.image.cacheKey()
        self.assertEqual(self.c.selected_boards, {key})
        self.click(self.inside())
        self.expect_selected(True)
        self.assertEqual(self.c.width(), before)
        self.assertTrue(self.c.rect().contains(w.inspector.geometry()))
        self.assertEqual(self.c.proof_index, 0)
        w.height_edit.setText("1600")
        w.page_tabs.button(1).click()
        self.click(QPoint(4, 4))
        self.expect_selected(False)
        self.assertEqual(self.c.proof_index, -1)
        self.assertEqual(self.c.width(), before)
        self.assertEqual(w.active, key)
        self.assertEqual(self.c.image.cacheKey(), image)
        self.assertFalse(w.tree.checked)
        self.assertFalse(w.run.isEnabled())
        self.click(self.inside())
        self.expect_selected(True)
        self.assertEqual(w.tree.checked, {key})
        self.assertTrue(w.run.isEnabled())
        self.assertEqual(w.pages.currentIndex(), 1)
        self.assertEqual(w.profile.height_mm, "1600")
        self.assertEqual(self.c.image.cacheKey(), image)

    def test_panning_and_non_left_clicks_preserve_selection(self):
        self.queue()
        self.click(self.inside())
        index = self.c.proof_index
        start = QPoint(7, 6)
        for button in (MIDDLE, Qt.MouseButton.RightButton):
            self.click(start, button)
            self.expect_selected(True)
        for button in (LEFT, MIDDLE):
            QTest.mousePress(self.c, button, pos=start)
            QTest.mouseMove(self.c, start + QPoint(30, 0))
            QTest.mouseRelease(self.c, button, pos=start)
            self.expect_selected(True)
            self.assertEqual(self.c.proof_index, index)
        self.click(start)
        self.expect_selected(False)
        self.click(self.inside(), MIDDLE)
        self.expect_selected(False)
        QTest.mousePress(self.c, LEFT, pos=self.inside())
        QTest.mouseRelease(self.c, LEFT, pos=self.inside() + QPoint(14, 0))
        self.expect_selected(False)
        self.assertEqual(self.c.pan.x(), 14)

    def test_selection_works_with_hidden_guides_and_responds_to_shortcuts(self):
        self.queue()
        self.w.show_guides.click()
        self.click(self.inside())
        self.expect_selected(True)
        self.assertEqual(self.c.proof_index, -1)
        QTest.keyClick(self.c, Qt.Key.Key_Escape)
        self.expect_selected(False)
        QTest.keyClick(self.c, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier)
        self.expect_selected(True)
        self.click(QPoint(3, 3))
        self.expect_selected(False)

    def test_dragging_a_seam_does_not_reposition_the_canvas(self):
        self.queue()
        before = self.c.page_rect()
        seam = self.c.seam_x(0)
        pos = QPoint(round(seam), round(before.center().y()))
        QTest.mousePress(self.c, LEFT, pos=pos)
        QTest.mouseRelease(self.c, LEFT, pos=pos + QPoint(23, 0))
        self.expect_selected(False)
        self.assertEqual(before, self.c.page_rect())
        self.assertAlmostEqual(self.c.seam_x(0), seam + 23)
        self.w.undo.click()
        self.assertAlmostEqual(self.c.seam_x(0), seam)
        self.click(pos)
        self.expect_selected(True)

    def test_unapplied_count_blocks_export_without_forcing_selection(self):
        self.queue()
        self.click(self.inside())
        self.w.count.setText("7")
        self.w.page_tabs.button(1).click()
        self.w.inspector.dismiss.click()
        self.expect_selected(False)
        self.w.run.click()
        self.wait()
        self.expect_selected(False)
        self.assertEqual(self.messages[-1][0], "Check panel count")
        self.click(self.inside())
        self.expect_selected(True)
        self.assertTrue(self.w.count.isVisible())
        self.assertEqual(self.w.count.text(), "7")
        self.assertFalse(self.out.exists())

    def test_manually_zoomed_view_keeps_clicked_coordinate_when_inspector_docks(self):
        self.queue()
        self.c.zoom_by(1.4)
        pos = self.inside()

        def point():
            return (QPointF(pos) - self.c.page_rect().topLeft()) / self.c.scale

        before = point()
        self.click(pos)
        self.expect_selected(True)
        self.assertLess((point() - before).manhattanLength(), .001)
        self.assertEqual(self.c.zoom, 1.4)

    def test_preview_switch_preserves_selection_and_canvas_click_replaces_it(self):
        w = self.w
        a, b = self.queue(self.row(), self.row(self.png("Next"), selected=False))
        self.click(self.inside())
        self.expect_selected(True)
        w.tree.select_key(b)
        self.wait()
        self.expect_selected(False)
        self.assertEqual(self.c.selected_boards, {a})
        self.click(self.inside())
        self.expect_selected(True)
        self.assertEqual(w.tree.checked, {b})
        w.replace_queue([])
        self.expect_selected(False)
        self.assertTrue(w.welcome.isVisible())

    def test_unavailable_preview_has_no_hidden_click_target(self):
        self.queue()
        self.c.clear_image("Preview unavailable")
        self.click(self.c.rect().center())
        self.expect_selected(False)
        self.w.toggle_inspector.click()
        self.expect_selected(True)
        self.click(self.c.rect().center())
        self.expect_selected(False)

    def test_opening_and_manual_gaps_are_part_of_the_artboard(self):
        self.queue(self.row(panel_widths="3000", height_mm="1500"))
        w = self.w
        self.click(self.inside())
        for mode in (1, 2):
            w.piece_editor.modes.button(mode).click()
            self.wait()
            cuts = w.profile.cuts
            self.click(QPoint(3, 3))
            self.expect_selected(False)
            self.assertEqual(self.c.proof_index, -1)
            self.click(self.c.page_rect().center().toPoint())
            self.expect_selected(True)
            self.assertEqual(w.profile.cuts, cuts)

    def test_export_writes_only_the_selected_artboard_and_empty_selection_prints_nothing(self):
        w = self.w
        self.queue(self.row(selected=False), self.row(self.png("Other")))
        self.click(self.inside())
        self.click(QPoint(2, 2))
        self.expect_selected(False)
        self.assertFalse(w.run.isEnabled())
        QTest.keyClick(self.c, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.wait()
        self.assertFalse(self.out.exists())
        self.click(self.inside())
        w.inspector.dismiss.click()
        w.run.click()
        self.wait()
        self.expect_selected(False)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"Wall_1.pdf", "Wall_2.pdf"})
