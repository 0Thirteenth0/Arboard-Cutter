"""Shared canvas, floating settings and exact print isolation."""

import json

import pymupdf as fitz
from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest

from src.artboard_cutter_core.batch import freeze_job
from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_core.jobs import load_job, load_recovery_job, save_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from tests.qt_case import DesktopCase
from tools.compare_outputs import without_id

LEFT = Qt.MouseButton.LeftButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
CONTROL = Qt.KeyboardModifier.ControlModifier


class CanvasTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1300, 865)
        self.c = self.w.canvas
        self.other = self.png("Second")
        self.led = Cuts(screen=Piece(9, 4, 18, 10))

    def open_pair(self):
        def row(path, **kw):
            return self.row(path, selected=False, bleed_mm="1", overlap_mm="3", export_mode="PDF Preserve", **kw)
        self.a, self.b = self.queue(row(self.source), row(self.other, cuts=self.led))
        self.wait(lambda: len(self.c.cache.thumbs) == 2)

    def box(self, key):
        return self.c.scene.visible(self.c)[key]

    def heading(self, key):
        return self.c.scene.header(self.box(key), self.c.scale)

    def drag(self, pos, delta, modifier=Qt.KeyboardModifier.NoModifier):
        QTest.mousePress(self.c, LEFT, modifier, pos)
        QTest.mouseMove(self.c, pos + delta)
        QTest.mouseRelease(self.c, LEFT, modifier, pos + delta)
        self.app.processEvents()

    def test_full_title_selects_including_old_checkbox_area_and_closing_inspector_keeps_selection(self):
        self.open_pair()
        w, c, panel = self.w, self.c, self.w.inspector
        before = self.box(self.b)
        self.assertFalse(panel.isVisible())
        title = self.heading(self.b)
        pos = QPoint(round(title.left()) + 7, round(title.center().y()))
        self.assertEqual(c.scene.hit(c, QPointF(pos)), (self.b, "name"))
        QTest.mouseClick(c, LEFT, pos=pos)
        self.wait()
        self.assertEqual(w.active, self.b)
        self.assertEqual(w.tree.checked, {self.b})
        panel.dismiss.click()
        self.assertFalse(panel.isVisible())
        self.assertEqual(c.selected_boards, {self.b})
        self.assertTrue(w.run.isEnabled())
        QTest.mouseClick(c, LEFT, pos=before.center().toPoint())
        self.wait()
        self.assertTrue(panel.isVisible())
        self.assertEqual(w.active, self.b)
        self.assertEqual(w.tree.checked, {self.b})
        self.assertEqual(before, self.box(self.b))
        w.pages.setCurrentIndex(2)
        self.assertEqual(w.piece_list.count(), 4)
        w.piece_list.setCurrentRow(2)
        self.assertEqual(c.proof_index, 2)
        panel.fold.click()
        self.assertTrue(panel.contents.isHidden())
        self.assertLess(panel.height(), 50)
        panel.fold.click()
        panel.park(QPoint(180, 140))
        # On small Windows desktops the bottom margin limits the requested Y.
        y = min(140, c.height() - panel.height() - 6)
        self.assertEqual(panel.pos(), QPoint(180, y))
        self.assertTrue(c.rect().contains(panel.geometry()))
        QTest.keyClick(panel.handle, Qt.Key.Key_Right)
        self.assertEqual(panel.pos(), QPoint(190, y))
        QTest.keyClick(c, Qt.Key.Key_1, CONTROL)
        self.assertGreater(c.zoom, 1)
        self.assertEqual(c.page_rect().center(), c._center())
        self.assertEqual(panel.pos(), QPoint(190, y))
        w.resize(720, 450)
        self.app.processEvents()
        self.assertTrue(c.rect().contains(panel.geometry()))
        QTest.keyClick(c, Qt.Key.Key_0, CONTROL)
        self.assertEqual(c.zoom, 1)
        QTest.mouseClick(c, LEFT, pos=QPoint(3, 3))
        self.assertFalse(panel.isVisible())
        self.assertFalse(w.tree.checked)
        self.assertFalse(w.run.isEnabled())

    def test_shift_click_adds_once_and_an_ordinary_click_returns_to_editing(self):
        self.open_pair()
        w, c = self.w, self.c
        a, b = self.box(self.a).center().toPoint(), self.box(self.b).center().toPoint()
        # A loaded preview alone is not a selection.
        QTest.mouseClick(c, LEFT, SHIFT, b)
        self.wait()
        self.assertEqual(c.selected_boards, {self.b})
        self.assertTrue(w.inspector.isVisible())
        for point in (a, a, b):
            QTest.mouseClick(c, LEFT, SHIFT, point)
            self.assertEqual(c.selected_boards, {self.a, self.b})
            self.assertEqual(set(w.tree.selected_keys()), c.selected_boards)
            self.assertEqual(w.active, self.b)
            self.assertEqual(w.tree.checked, {self.a, self.b})
            self.assertFalse(w.inspector.isVisible())
            self.assertEqual(w.name.full_text, "2 artboards selected")
        QTest.mouseClick(c, LEFT, pos=b)
        self.assertEqual(c.selected_boards, {self.b})
        self.assertEqual(w.tree.checked, {self.b})
        self.assertEqual(w.tree.selected_keys(), [self.b])
        self.assertTrue(w.inspector.isVisible())
        QTest.mouseClick(c, LEFT, SHIFT, a)
        QTest.mouseClick(c, LEFT, pos=QPoint(3, 3))
        self.assertFalse(c.selected_boards)
        self.assertFalse(w.tree.selected_keys())
        self.assertFalse(w.tree.checked)

    def test_select_all_includes_offscreen_boards_and_ctrl_click_can_exclude_one(self):
        self.open_pair()
        w, c = self.w, self.c
        self.assertEqual(w.run.text().strip(), "Export selected")
        self.assertFalse(w.run.isEnabled())
        c.focus_artboard()
        c.zoom_by(2)
        self.assertNotIn(self.b, c.scene.visible(c))
        c.setFocus()
        QTest.keyClick(c, Qt.Key.Key_A, CONTROL)
        self.assertEqual(c.selected_boards, {self.a, self.b})
        self.assertEqual(w.tree.checked, c.selected_boards)
        self.assertTrue(all(p.selected for p in w.profiles.values()))
        self.assertIn("2/2", w.drawer.queue_tab.text())
        self.assertTrue(w.run.isEnabled())
        c.fit()
        QTest.mouseClick(c, LEFT, CONTROL, self.box(self.a).center().toPoint())
        self.wait()
        self.assertEqual(w.tree.checked, {self.b})
        self.assertEqual(c.selected_boards, {self.b})
        self.assertIn("1/2", w.drawer.queue_tab.text())
        w.run.click()
        self.wait()
        self.assertEqual({p.name for p in self.out.iterdir()}, {f"Second_{i}.pdf" for i in range(1, 5)})

    def test_ctrl_a_respects_text_selection_and_works_from_the_file_list(self):
        self.open_pair()
        w, c = self.w, self.c
        w.pick_board(self.a)
        for field in (w.height_edit, w.folder):
            field.setFocus()
            field.deselect()
            QTest.keyClick(field, Qt.Key.Key_A, CONTROL)
            self.assertEqual(field.selectedText(), field.text())
            self.assertEqual(c.selected_boards, {self.a})
        w.drawer.show_panel("queue")
        w.tree.setFocus()
        QTest.keyClick(w.tree, Qt.Key.Key_A, CONTROL)
        self.assertEqual(w.tree.checked, {self.a, self.b})
        self.assertEqual(c.highlighted_boards, w.tree.checked)
        w.tree.items[self.a].setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(c.highlighted_boards, {self.b})
        w.drawer.none_button.click()
        self.assertFalse(c.selected_boards)
        self.assertFalse(w.run.isEnabled())

    def test_shift_box_live_highlight_in_reverse_cancel_and_release(self):
        self.open_pair()
        c, w = self.c, self.w
        c.zoom_by(.8)
        c.pan = QPointF(26, -14)
        start = self.box(self.b).bottomRight().toPoint() + QPoint(12, 12)
        end = self.box(self.a).center().toPoint()
        sample = start - QPoint(5, 5)

        def pixel():
            image = c.grab().toImage()
            return image.pixelColor((QPointF(sample) * image.devicePixelRatio()).toPoint())

        before = pixel()
        QTest.mousePress(c, LEFT, SHIFT, start)
        QTest.mouseMove(c, end)
        self.assertEqual(c.highlighted_boards, {self.a, self.b})
        self.assertFalse(c.selected_boards)
        self.assertFalse(w.tree.checked)
        self.assertNotEqual(pixel(), before)
        QTest.keyClick(c, Qt.Key.Key_Escape)
        QTest.mouseRelease(c, LEFT, pos=end)
        self.assertFalse(c.highlighted_boards)
        self.assertEqual(pixel(), before)
        # Releasing Shift first or skipping intermediate move events still selects.
        QTest.mousePress(c, LEFT, SHIFT, start)
        QTest.mouseRelease(c, LEFT, pos=end)
        self.assertEqual(c.selected_boards, {self.a, self.b})
        self.assertEqual(w.tree.checked, {self.a, self.b})
        self.assertEqual(c.pan, QPointF(26, -14))
        self.assertTrue(all(p.canvas_position is None for p in w.profiles.values()))
        QTest.keyClick(c, Qt.Key.Key_Escape)
        self.assertFalse(c.selected_boards)
        self.assertFalse(w.tree.selected_keys())
        self.assertFalse(w.run.isEnabled())

    def test_box_adds_only_intersected_artwork_and_group_drag_is_reversible(self):
        a, b, other = self.queue(self.row(), self.row(self.other), self.row(self.png("Third")))
        c, w = self.c, self.w
        original = {k: self.box(k).center() for k in w.profiles}
        QTest.mouseClick(c, LEFT, pos=original[a].toPoint())
        self.drag(QPoint(2, 2), QPoint(8, 8), SHIFT)
        self.assertEqual(c.selected_boards, {a})
        self.drag(original[b].toPoint(), QPoint(-10, 0), SHIFT)
        self.assertEqual(c.selected_boards, {a, b})
        self.assertEqual(set(w.tree.selected_keys()), {a, b})
        start = self.heading(a).center().toPoint()
        delta = QPoint(15, 14)
        QTest.mousePress(c, LEFT, pos=start)
        QTest.mouseMove(c, start + delta)
        QTest.keyClick(c, Qt.Key.Key_Escape)
        QTest.mouseRelease(c, LEFT, pos=start + delta)
        self.assertEqual(c.selected_boards, {a, b})
        self.assertEqual({k: self.box(k).center() for k in w.profiles}, original)
        self.drag(start, delta)
        for key in (a, b, other):
            expected = original[key] + (QPointF() if key == other else QPointF(delta))
            self.assertLess((self.box(key).center() - expected).manhattanLength(), .01)
        w.tree.select_key(other)
        self.wait()
        self.assertEqual(c.selected_boards, {a, b})
        self.assertEqual(w.tree.checked, {a, b})
        self.assertEqual(w.tree.selected_keys(), [other])

    def test_plain_box_from_empty_canvas_replaces_the_selection(self):
        a, b = self.queue(self.row(), self.row(self.other, selected=False))
        c, w = self.c, self.w
        for key, other in ((b, a), (a, b), (b, a)):
            art = self.box(key)
            start = art.bottomLeft().toPoint() + QPoint(6, 6)
            QTest.mousePress(c, LEFT, pos=start)
            QTest.mouseMove(c, start + QPoint(20, -14))
            self.assertEqual(c.highlighted_boards, {key})
            self.assertEqual(w.tree.checked, {other})
            QTest.mouseRelease(c, LEFT, pos=start + QPoint(20, -14))
            self.assertEqual(w.tree.checked, {key})
        self.drag(QPoint(2, 2), c.rect().bottomRight() - QPoint(4, 4))
        self.assertEqual(w.tree.checked, {a, b})
        self.drag(QPoint(2, 2), QPoint(8, 8))
        self.assertFalse(w.tree.checked)
        self.assertEqual(c.pan, QPointF())
        self.assertTrue(all(p.canvas_position is None for p in w.profiles.values()))

    def test_plain_box_on_many_artboards_shows_only_what_it_touches(self):
        keys = self.queue(*(self.row(self.png(f"Many{i}"), selected=i == 27) for i in range(28)))
        c = self.c
        self.wait(lambda: len(c.cache.thumbs) == len(keys))
        start = QPoint(2, 2)
        QTest.mousePress(c, LEFT, pos=start)
        QTest.mouseMove(c, self.box(keys[0]).center().toPoint())
        c.grab()
        self.assertFalse(c.kept_boards)
        self.assertEqual(c.highlighted_boards, {keys[0]})
        self.assertTrue(c.cancel_drag())
        QTest.mouseRelease(c, LEFT, pos=start)
        self.assertEqual(self.w.tree.checked, {keys[27]})

    def test_dragging_open_artwork_moves_its_artboard_and_a_click_still_picks_a_panel(self):
        self.open_pair()
        c, w = self.c, self.w
        w.pick_board(self.a)
        self.wait()
        before, other, job = self.box(self.a), self.box(self.b), freeze_job(self.a, w.profile)
        spot = QPoint(round((before.left() + c.seam_x(0)) / 2), round(before.center().y()))
        # Not QTest.mouseMove: it moves the real pointer, which may not reach the window on a small screen.
        self.app.sendEvent(c, QMouseEvent(QEvent.Type.MouseMove, QPointF(spot), QPointF(c.mapToGlobal(spot)),
                                          Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(c.cursor().shape(), Qt.CursorShape.OpenHandCursor)
        QTest.mouseClick(c, LEFT, pos=spot)
        self.assertEqual(c.proof_index, 0)
        self.assertIsNone(w.profile.canvas_position)
        self.drag(spot, QPoint(31, 47), Qt.KeyboardModifier.AltModifier)
        self.assertLess((self.box(self.a).topLeft() - before.topLeft() - QPointF(31, 47)).manhattanLength(), .01)
        self.assertLess((self.box(self.b).topLeft() - other.topLeft()).manhattanLength(), .01)
        self.assertEqual(job, freeze_job(self.a, w.profile))
        self.assertEqual(w.tree.checked, {self.a})

    def test_box_starting_on_a_seam_or_opening_does_not_edit_layout(self):
        self.open_pair()
        w, c = self.w, self.c
        for key, mode in ((self.a, "Vertical"), (self.b, "LED"), (self.b, "Manual")):
            w.pick_board(key)
            if mode == "Manual":
                w.piece_editor.modes.button(2).click()
            self.wait()
            with self.subTest(mode=mode):
                before = freeze_job(key, w.profile)
                start = self.box(key).center().toPoint()
                end = self.box(self.b if key == self.a else self.a).center().toPoint()
                self.drag(start, end - start + QPoint(0, 14), SHIFT)
                self.assertEqual(c.selected_boards, {self.a, self.b})
                self.assertEqual(before, freeze_job(key, w.profile))
                self.assertTrue(all(p.canvas_position is None for p in w.profiles.values()))
        w.replace_queue([])
        self.assertFalse(c.selected_boards)

    def test_box_on_single_artboard_takes_precedence_over_seam_edit(self):
        key, = self.queue(self.row(selected=False))
        c = self.c
        seam = c.seam_x(0)
        start = QPoint(round(seam), round(c.page_rect().center().y()))
        self.drag(start, QPoint(25, 24), SHIFT)
        self.assertEqual(c.selected_boards, {key})
        self.assertTrue(self.w.inspector.isVisible())
        self.assertEqual(c.seam_x(0), seam)
        self.assertEqual(c.pan, QPointF())

    def test_canvas_selection_matches_bulk_actions_across_collapsed_page_groups(self):
        path = self.root / "Pages.pdf"
        with fitz.open() as pdf:
            for _ in range(3):
                pdf.new_page(width=98, height=47)
            pdf.save(path)
        pages = create_artwork_profiles(path)
        for page in pages:
            page.panel_widths, page.height_mm, page.selected = "18 18", "18", False
        first, middle, last, other = self.queue(*pages, self.row(self.other))
        w, c = self.w, self.c
        w.tree.groups[path].setExpanded(False)
        for key in (first, last, other):
            QTest.mouseClick(c, LEFT, SHIFT, self.box(key).center().toPoint())
        self.assertEqual(set(w.tree.selected_keys()), {first, last, other})
        self.assertEqual(w.tree.checked, {first, last, other})
        self.assertEqual(w.tree.groups[path].checkState(0), Qt.CheckState.PartiallyChecked)
        w.remove_selected()
        self.wait()
        self.assertEqual(list(w.profiles), [middle])
        self.assertFalse(c.selected_boards)
        self.assertFalse(w.tree.checked)
        self.assertFalse(w.inspector.isVisible())

    def test_moves_preserve_print_geometry_job_recovery_and_export_bytes(self):
        self.open_pair()
        w, c = self.w, self.c

        def export(folder):
            w.set_directory(folder)
            w.run.click()
            self.wait()
            files = {f.name: without_id(f.read_bytes()) for f in folder.glob("*.pdf")}
            self.assertEqual(len(files), 6, self.messages)
            return files

        w.select_all_boards()
        before = export(self.out)
        w.select_artboard(False)
        jobs = [freeze_job(k, p) for k, p in w.profiles.items()]
        a, b = self.box(self.a), self.box(self.b)
        self.drag(self.heading(self.b).center().toPoint(), QPoint(-32, 56))
        self.assertLess((self.box(self.b).center()-b.center()-QPointF(-32, 56)).manhattanLength(), .01)
        self.assertLess((self.box(self.a).center()-a.center()).manhattanLength(), .01)
        w.pick_board(self.b)
        self.wait()
        QTest.mouseClick(c, LEFT, SHIFT, self.box(self.a).center().toPoint())
        self.drag(self.heading(self.b).center().toPoint(), QPoint(6, -30))
        self.assertLess((self.box(self.a).center()-a.center()-QPointF(6, -30)).manhattanLength(), .01)
        self.assertLess((self.box(self.b).center()-b.center()-QPointF(-26, 26)).manhattanLength(), .01)
        self.assertEqual(jobs, [freeze_job(k, p) for k, p in w.profiles.items()])
        positions = [p.canvas_position for p in w.profiles.values()]
        path = self.root / "moved.artboard-job"
        save_job(path, list(w.profiles.values()))
        w.save_recovery()
        w.session.writer.flush()
        restored, _ = load_recovery_job(w.session.path)
        self.assertEqual([p.canvas_position for p in restored], positions)
        rows = load_job(path)
        self.assertEqual([p.canvas_position for p in rows], positions)
        self.queue(*rows)
        self.assertEqual(c.selected_boards, set(w.profiles))
        self.assertEqual(before, export(self.root / "moved"))
        c.arrange()
        self.assertTrue(all(p.canvas_position is None for p in w.profiles.values()))
        data = json.loads(path.read_text())
        data["profiles"][0]["canvas_position"] = ["invalid", 1]
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            load_job(path)

    def test_cancel_board_drag_and_edit_seam_while_selected(self):
        self.open_pair()
        c = self.c
        before = self.box(self.b)
        start = self.heading(self.b).center().toPoint()
        QTest.mousePress(c, LEFT, pos=start)
        QTest.mouseMove(c, start + QPoint(25, 20))
        self.assertNotEqual(self.box(self.b), before)
        QTest.keyClick(c, Qt.Key.Key_Escape)
        QTest.mouseRelease(c, LEFT, pos=start + QPoint(25, 20))
        self.assertEqual(self.box(self.b), before)
        self.w.pick_board(self.a)
        seam = c.seam_x(0)
        self.drag(QPoint(round(seam), round(c.page_rect().center().y())), QPoint(20, 0))
        self.assertAlmostEqual(c.seam_x(0), seam + 20)
        self.assertEqual(self.box(self.b), before)
        self.assertTrue(all(p.canvas_position is None for p in self.w.profiles.values()))

    def test_guide_color_is_continuous_across_opening_in_active_and_overview_boards(self):
        self.open_pair()
        for mode in ("overview", "LED", "Manual"):
            if mode == "LED":
                self.w.tree.select_key(self.b)
            elif mode == "Manual":
                self.w.piece_editor.modes.button(2).click()
            self.wait()
            c = self.c
            box = self.box(self.b)
            image = c.grab().toImage()

            def pixel(x, y, box=box, image=image):
                point = box.topLeft() + QPointF(x, y) * self.c.scale
                return image.pixelColor((point * image.devicePixelRatio()).toPoint()).name()

            with self.subTest(mode=mode):
                # The artwork is a solid purple. Both sides extend 1.5 mm
                # into the opening, past the 1 mm bleed setting.
                for x in (11.2, 26.8):
                    self.assertEqual(pixel(x, 4), pixel(x, 8))
                    self.assertEqual(pixel(x, 8), pixel(x, 18))
                    self.assertNotEqual(pixel(x, 8), pixel(4, 8))
                    self.assertNotEqual(pixel(x, 8), pixel(14, 8))

    def test_bulk_drop_keeps_order_and_invalidates_changed_previews(self):
        w, c = self.w, self.c
        paths = [self.png(str(i)) for i in range(25)]
        paths[4].write_bytes(b"bad image")
        w.add_files(paths)
        self.wait(lambda: not w.pending and len(c.cache.thumbs) + len(c.cache.failed) == len(paths))
        self.assertEqual([p.file_name for p in w.profiles.values()], [p.stem for p in paths])
        keys = list(w.profiles)
        self.assertEqual(c.cache.failed, {keys[4]})
        Image.new("RGB", (122, 88), "#0066ff").save(paths[2])
        w.tree.check(keys, False)
        w.tree.check([keys[2]], True)
        w.run.click()
        self.wait()
        self.wait(lambda: keys[2] in c.cache.thumbs)
        self.assertEqual(c.cache.thumbs[keys[2]].pixelColor(1, 1).name(), "#0066ff")
        self.assertEqual(w.active, keys[0])
        w.clear()
        self.wait()
        self.assertFalse(c.cache.thumbs or c.cache.details or c.cache.failed or c.scene.rects)
