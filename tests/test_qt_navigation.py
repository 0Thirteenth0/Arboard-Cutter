"""Exercise workspace input on real widgets and keep page data immutable."""
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from src.artboard_cutter_core.batch import freeze_job
from src.artboard_cutter_ui.workspace import Alignment
from tests.qt_case import DesktopCase

LEFT = Qt.MouseButton.LeftButton
NONE = Qt.KeyboardModifier.NoModifier
KEY = Qt.Key


class NavigationTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1300, 865)
        self.c = self.w.canvas
        self.a, self.b = self.queue(self.row(), self.row(self.png("Next"), selected=False))
        self.c.setFocus()

    def wheel(self, angle=0, pixels=None, mods=NONE, phase=Qt.ScrollPhase.NoScrollPhase):
        pos = self.c._center() + QPointF(91, -54)
        event = QWheelEvent(pos, self.c.mapToGlobal(pos), pixels or QPoint(), QPoint(0, angle),
                            Qt.MouseButton.NoButton, mods, phase, False)
        self.app.sendEvent(self.c, event)
        self.assertTrue(event.isAccepted())

    def test_wheel_burst_tracks_cursor_and_fit_interrupts_motion(self):
        c = self.c
        delta = QPointF(91, -54)
        with patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=True):
            self.wheel(120)
            self.assertGreater(c.zoom, 1.)
            self.wheel(120)
            self.wait(lambda: c.motion.state() == c.motion.State.Stopped)
            self.assertAlmostEqual(c.zoom, 1.12**2)
            self.assertLess(((delta-c.pan) / c.zoom - delta).manhattanLength(), .0001)
            self.wheel(-120)
            c.fit()
            self.assertEqual(c.zoom, 1.)
            self.assertTrue(c.pan.isNull())
            self.assertFalse(c.settle.isActive())
            self.w.set_theme("High Contrast")
            self.wheel(120)
            self.assertAlmostEqual(c.zoom, 1.12)
            self.assertEqual(c.motion.state(), c.motion.State.Stopped)

    def test_pixel_scroll_wins_over_notches_and_ctrl_zooms(self):
        self.wheel(120, QPoint(4, -20))
        self.assertEqual(self.c.pan, QPointF(4, -20))
        self.assertEqual(self.c.zoom, 1)
        self.wheel(120, QPoint(0, 60), Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(self.c.zoom, 1.12**.5)

    def test_space_drag_over_seam_never_edits_and_escape_rolls_back(self):
        c = self.c
        self.w.pick_board(self.a)
        before = c.options
        start = QPoint(round(c.seam_x(0)), round(c.page_rect().center().y()))
        c.setFocus()
        QTest.keyPress(c, KEY.Key_Space)
        QTest.mousePress(c, LEFT, pos=start)
        QTest.mouseMove(c, start + QPoint(22, -10))
        self.assertEqual(c.pan, QPointF(22, -10))
        QTest.keyClick(c, KEY.Key_Escape)
        QTest.mouseRelease(c, LEFT, pos=start)
        QTest.keyRelease(c, KEY.Key_Space)
        self.assertTrue(c.pan.isNull())
        self.assertFalse(c.hand)
        self.assertEqual(c.options, before)
        self.assertEqual(self.w.tree.checked, {self.a})

    def test_canvas_only_keys_focus_and_restore_inspector(self):
        c, w = self.c, self.w
        w.pick_board(self.a)
        c.setFocus()
        QTest.keyClick(c, KEY.Key_Tab)
        self.wait(lambda: w.focus_mode)
        self.assertFalse(w.inspector.isVisible() or w.top.isVisible() or w.drawer.isVisible())
        self.assertTrue(w.run.isVisible() and w.exit_focus.isVisible())
        QTest.keyClick(c, KEY.Key_Tab)
        self.assertTrue(w.inspector.isVisible() and w.top.isVisible())
        self.assertEqual(w.tree.checked, {self.a})
        w.folder.setFocus()
        w.folder.selectAll()
        QTest.keyClick(w.folder, KEY.Key_F)
        self.assertEqual(w.folder.text(), "f")
        self.assertEqual(c.zoom, 1.)
        QTest.keyClick(w.folder, KEY.Key_Tab)
        self.assertFalse(w.focus_mode)

    def test_hand_click_keeps_selected_set_even_when_space_is_released_first(self):
        c = self.c
        self.w.select_all_boards()
        QTest.keyPress(c, KEY.Key_Space)
        QTest.mousePress(c, LEFT, pos=QPoint(4, 5))
        QTest.keyRelease(c, KEY.Key_Space)
        QTest.mouseRelease(c, LEFT, pos=QPoint(4, 5))
        self.assertEqual(self.w.tree.checked, {self.a, self.b})

    def test_empty_selection_fits_all_and_clear_stops_a_wheel_flight(self):
        c = self.c
        self.w.select_artboard(False)
        c.zoom_by(2)
        with patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=False):
            QTest.keyClick(c, KEY.Key_F)
        self.assertEqual(c.zoom, 1)
        with patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=True):
            self.wheel(120)
            c.clear_image("Changing preview")
            self.assertEqual(c.motion.state(), c.motion.State.Stopped)

    def test_momentum_is_opt_in_and_interrupted_by_a_pointer_press(self):
        c = self.c
        self.wheel(pixels=QPoint(10, 7), phase=Qt.ScrollPhase.ScrollUpdate)
        self.wheel(phase=Qt.ScrollPhase.ScrollEnd)
        self.assertEqual(c.pan, QPointF(10, 7))
        c.glide = True
        with patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=False):
            self.wheel(pixels=QPoint(10, 7), phase=Qt.ScrollPhase.ScrollUpdate)
            QTest.mouseClick(c, Qt.MouseButton.MiddleButton, pos=QPoint(4, 5))
            self.wheel(phase=Qt.ScrollPhase.ScrollEnd)
            self.assertEqual(c.pan, QPointF(20, 14))
            self.wheel(pixels=QPoint(10, 7), phase=Qt.ScrollPhase.ScrollUpdate)
            self.wheel(phase=Qt.ScrollPhase.ScrollEnd)
            self.assertEqual(c.pan, QPointF(50, 35))

    def test_nudge_group_and_focus_keep_selection_and_exports_unchanged(self):
        c, w = self.c, self.w
        w.select_all_boards()
        jobs = [freeze_job(k, p) for k, p in w.profiles.items()]
        starts = c.scene.visible(c)
        self.assertIn("2 artboards", w.summary.text())
        self.assertIn("4 panels", w.summary.text())
        for key, mod in [(KEY.Key_Right, NONE), (KEY.Key_Down, Qt.KeyboardModifier.ShiftModifier)]:
            QTest.keyClick(c, key, mod)
        for k, after in c.scene.visible(c).items():
            change = (after.center() - starts[k].center()) / c.scale
            self.assertLess((change-QPointF(1, 10)).manhattanLength(), .0001)
        self.assertEqual(jobs, [freeze_job(k, p) for k, p in w.profiles.items()])
        w.pick_board(self.b)
        with patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=False):
            QTest.keyClick(c, KEY.Key_F)
            self.assertGreater(c.zoom, 1)
            self.assertLess((c.page_rect().center()-c._center()).manhattanLength(), .01)
            QTest.mouseDClick(c, LEFT, pos=QPoint(2, 2))
            self.assertEqual(c.zoom, 1)
            self.assertEqual(w.tree.checked, {self.b})

    def test_move_snaps_at_eight_screen_pixels_and_ctrl_leaves_it_out(self):
        c = self.c
        positions = c.scene.visible(c)
        a, b = positions[self.a], positions[self.b]
        stacked = abs(a.left() - b.left()) < 1
        pos = c.scene.header(b, c.scale).center().toPoint()
        delta = QPoint(3, -22) if stacked else QPoint(-22, 3)
        for modifier, expected in [(NONE, 0.), (Qt.KeyboardModifier.ControlModifier, 3.)]:
            QTest.mousePress(c, LEFT, NONE, pos)  # Ctrl counts once the drag is going
            QTest.mouseRelease(c, LEFT, modifier, pos + delta)
            change = c.scene.visible(c)[self.b].topLeft() - b.topLeft()
            self.assertAlmostEqual(change.x() if stacked else change.y(), expected)
        self.assertEqual(self.w.tree.checked, {self.a})
        align = Alignment({"x": QRectF(0, 0, 10, 10), "y": QRectF(50, 50, 8, 8)}, {"x"})
        self.assertEqual(align.move(QPointF(39, 50), 2., True), QPointF(40, 50))
        self.assertEqual(align.move(QPointF(39, 50), 9., True), QPointF(39, 50))

    def test_real_double_click_sequence_on_empty_canvas_keeps_export_selection(self):
        c = self.c
        self.w.select_all_boards()
        c.zoom_by(1.25)
        point = QPoint(4, 5)
        # Native Qt sends a press and release before the double-click event.
        QTest.mouseClick(c, LEFT, pos=point)
        self.assertFalse(self.w.tree.checked)
        QTest.mouseDClick(c, LEFT, pos=point)
        QTest.mouseRelease(c, LEFT, pos=point)
        self.wait(lambda: c.motion.state() == c.motion.State.Stopped)
        self.assertEqual(self.w.tree.checked, {self.a, self.b})
        self.assertEqual(c.zoom, 1.)

    def test_inspector_shortcut_leaves_focus_mode(self):
        c = self.c
        self.w.pick_board(self.a)
        QTest.keyClick(c, KEY.Key_Tab)
        QTest.keyClick(c, KEY.Key_I, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(self.w.focus_mode)
        self.assertTrue(self.w.inspector.isVisible())
        self.assertEqual(self.w.tree.checked, {self.a})

    def test_navigator_changes_camera_only_and_rebuilds_after_nudge(self):
        c = self.c
        self.w.map_button.click()
        self.w.grid_button.click()
        c.zoom_by(2.)
        c.grab()
        frame = c.map.frame(c)
        before = c.map.snapshot
        start = frame.center().toPoint()
        QTest.mousePress(c, LEFT, pos=start)
        QTest.mouseMove(c, start + QPoint(24, 0))
        QTest.mouseRelease(c, LEFT, pos=start + QPoint(24, 0))
        self.assertLess(c.pan.x(), 0)
        self.assertEqual(self.w.tree.checked, {self.a})
        self.assertTrue(all(p.canvas_position is None for p in self.w.profiles.values()))
        QTest.keyClick(c, KEY.Key_Down)
        c.grab()
        self.assertNotEqual(before, c.map.snapshot)

    def test_section_toggles_preserve_fields_and_print_job(self):
        w = self.w
        w.pick_board(self.a)
        before = freeze_job(self.a, w.profile)
        for i, field in enumerate((w.bleed, w.output_format)):
            w.pages.setCurrentIndex(i)
            button = w.pages.currentWidget().findChild(QPushButton, "section")
            if i == 0:
                self.assertIn("Bleed && overlap", button.text())
            self.assertTrue(field.isVisible())
            button.click()
            self.assertFalse(field.isVisible())
            button.click()
            self.assertTrue(field.isVisible())
        self.assertEqual(before, freeze_job(self.a, w.profile))

    def test_motion_surface_reused_then_dropped_at_rest_and_on_clear(self):
        c = self.c
        self.queue(*(self.row(self.png(f"Art{i}")) for i in range(30)))
        self.wait(lambda: len(c.cache.thumbs) == 30)
        before = c.grab().toImage()
        c.zoom_by(1.05)
        c.grab()
        layer = c.background.pixmap
        self.assertIsNotNone(layer)
        c.zoom_by(1.01)
        c.grab()
        self.assertIs(layer, c.background.pixmap)
        self.wait(lambda: not c.settle.isActive())
        self.assertIsNone(c.background.pixmap)
        c.fit()
        self.assertEqual(c.grab().toImage(), before)
        self.w.replace_queue([])
        self.assertIsNone(c.background.pixmap)
        self.assertFalse(c.cache.refined)

    def test_idle_refinement_is_bounded_and_drops_invalidated_previews(self):
        c = self.c
        boards = self.queue(*(self.row(self.png(f"Board{i}"), canvas_position=(i, 0))
                              for i in range(6)))
        self.wait(lambda: len(c.cache.refined) == 3)
        self.assertNotIn(self.w.active, c.cache.refined)
        for key, image in c.cache.refined.items():
            self.assertIn(key, boards)
            self.assertLessEqual(max(image.width(), image.height()), 1025)
        key = next(iter(c.cache.refined))
        c.cache.invalidate(key)
        self.assertNotIn(key, c.cache.refined)
        self.assertNotIn(key, c.cache.thumbs)
        c.zoom_by(.1)
        self.wait(lambda: not c.cache.refined)

    def test_group_camera_stress_and_cancel_preserve_jobs_and_positions(self):
        c, w = self.c, self.w
        keys = self.queue(*(self.row(self.png(f"Art{i}")) for i in range(36)))
        self.wait(lambda: len(c.cache.thumbs) == len(keys))
        w.select_all_boards()
        before = [freeze_job(k, w.profiles[k]) for k in keys]
        positions = {k: r.topLeft() for k, r in c.scene.rects.items()}
        for i in range(12):
            c.zoom_by(1.02, c._center())
            key, box = next(iter(c.scene.visible(c).items()))
            start = box.center().toPoint()
            QTest.mousePress(c, LEFT, pos=start)
            for delta in (QPoint(9, 11), QPoint(22, 22)):
                QTest.mouseMove(c, start + delta)
                c.grab()
                self.assertIsNotNone(c.group.pixmap)
                self.assertLessEqual(c.group.pixmap.width()*c.group.pixmap.height(), 8_000_000)
            self.assertNotEqual(c.scene.rects[key].topLeft(), positions[key])
            self.assertTrue(c.cancel_drag())
            QTest.mouseRelease(c, LEFT, pos=start)
            self.assertIsNone(c.group.pixmap)
            self.assertEqual(positions, {k: r.topLeft() for k, r in c.scene.rects.items()})
        self.assertEqual(before, [freeze_job(k, w.profiles[k]) for k in keys])
        self.assertEqual(w.tree.checked, set(keys))

    def test_cached_marquee_removes_old_outlines_and_only_commits_on_release(self):
        c, w = self.c, self.w
        keys = self.queue(*(self.row(self.png(f"Image{i}"), selected=i == 0) for i in range(28)))
        self.wait(lambda: len(c.cache.thumbs) == len(keys))
        start = QPoint(2, 2)
        corner = c.rect().bottomRight() - start
        shift = Qt.KeyboardModifier.ShiftModifier
        QTest.mousePress(c, LEFT, shift, start)
        QTest.mouseMove(c, corner)
        c.grab()
        layer = c.background.pixmap
        self.assertIsNotNone(layer)
        self.assertEqual(c.highlighted_boards, set(keys))
        QTest.mouseMove(c, QPoint(12, 10))
        c.grab()
        self.assertIs(layer, c.background.pixmap)
        self.assertEqual(c.highlighted_boards, {keys[0]})
        self.assertEqual(w.tree.checked, {keys[0]})
        QTest.mouseRelease(c, LEFT, shift, corner)
        self.assertEqual(w.tree.checked, set(keys))
        self.assertIsNone(c.background.pixmap)
