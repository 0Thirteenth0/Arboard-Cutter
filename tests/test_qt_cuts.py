"""Real Qt interactions, job switching and end-to-end LED output."""

import pymupdf as fitz
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest

from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_core.units import pt_to_mm
from src.artboard_cutter_ui.cut_canvas import Gesture, proposal
from tests.qt_case import DesktopCase


class CutWorkspaceTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1280, 820)
        self.editor = self.w.piece_editor

    def mode(self, i):
        if not self.w.inspector.isVisible():
            self.w.toggle_inspector.click()
        self.editor.modes.button(i).click()
        self.app.processEvents()
        self.wait()
        self.assertEqual(self.editor.modes.checkedId(), i)

    def value(self, name, text):
        field = self.editor.fields[name]
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, text)
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.wait()

    def drag(self, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
        canvas = self.w.canvas
        left = Qt.MouseButton.LeftButton
        none = Qt.MouseButton.NoButton
        for event, point, button, held in (
            (QEvent.Type.MouseButtonPress, start, left, left),
            (QEvent.Type.MouseMove, end, none, left),
            (QEvent.Type.MouseButtonRelease, end, left, none),
        ):
            b = canvas.options.bleed_mm
            pos = canvas.page_rect().topLeft() + QPointF(point[0] + b, point[1] + b) * canvas.scale
            self.app.sendEvent(canvas, QMouseEvent(event, pos, canvas.mapToGlobal(pos), button, held, modifiers))
        self.wait()

    def test_led_to_manual_export_queue_switch_and_undo(self):
        w, e = self.w, self.editor
        first, second = self.queue(
            self.row(
                panel_widths="20 50 24", height_mm="66", bleed_mm="3", overlap_mm="10", export_mode="PDF Preserve"
            ),
            self.row(self.png("second"), selected=False),
        )
        self.mode(1)
        self.assertEqual(w.run.text().strip(), "Export selected")
        self.assertIn("4 panels", w.run.toolTip())
        self.assertTrue(w.total.isReadOnly() and w.height_edit.isReadOnly())
        self.value("width", "50")
        self.value("height", "30")
        self.value("x", "20")
        self.value("y", "15")
        screen = w.profile.cuts
        self.assertEqual(screen, Cuts(screen=Piece(20, 15, 50, 30, anchor=4)))
        self.mode(2)
        self.assertEqual(w.profile.cuts.pieces, screen.leaves(94, 66))
        self.assertEqual(e.tree.topLevelItemCount(), 3)
        self.assertEqual(e.tree.topLevelItem(1).child(1).text(0), "Panel 2-2")
        w.tree.select_key(second)
        self.wait()
        self.assertIsNone(w.profile.cuts)
        self.assertFalse(w.inspector.isVisible())
        w.toggle_inspector.click()
        self.assertTrue(w.widths.isVisible())
        w.tree.select_key(first)
        self.wait()
        w.undo.click()
        self.assertEqual(w.profile.cuts, screen)
        w.run.click()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done", self.messages)
        files = sorted(self.out.glob("*.pdf"))
        self.assertEqual(len(files), 4)
        self.assertTrue("Panels: 4" in w.drawer.log.toPlainText())
        self.assertFalse(self.messages)
        with fitz.open(files[2]) as doc:
            self.assertAlmostEqual(pt_to_mm(doc[0].rect.height), 27, places=3)
        self.mode(0)
        self.assertEqual(w.profile.panel_widths, "20 50 24")
        self.assertFalse(w.total.isReadOnly())

    def test_undo_redo_after_committing_numeric_width_keeps_focus(self):
        self.queue(self.row(panel_widths="100 100 100", height_mm="100"))
        for mode, original in ((2, 100), (1, 150)):
            self.mode(mode)
            self.value("width", "80")
            field = self.editor.fields["width"]
            QTest.keyClick(field, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.editor.piece.width, original)
            QTest.keyClick(field, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.editor.piece.width, 80)
            self.mode(0)

    def test_manual_crop_uses_anchor_and_leaves_original_height_and_neighbors(self):
        w, e = self.w, self.editor
        self.queue(self.row(panel_widths="1000 2000 1000", height_mm="3800"))
        self.mode(2)
        e.anchors.button(8).click()
        self.value("height", "2400")
        self.value("width", "800")
        self.assertEqual(w.profile.height_mm, "3800")
        self.assertEqual(w.profile.cuts.pieces[0], Piece(200, 1400, 800, 2400, anchor=8))
        self.assertEqual(w.profile.cuts.pieces[1].height, 3800)
        e.tree.setCurrentItem(e.tree.topLevelItem(1))
        e.rows.setCurrentText("3")
        e.split.click()
        self.wait()
        self.assertEqual(len(w.canvas.panels), 5)
        self.assertEqual(e.tree.topLevelItem(1).childCount(), 3)
        e.tree.setCurrentItem(e.tree.topLevelItem(1).child(1))
        e.remove.click()
        self.wait()
        self.assertEqual(len(w.canvas.panels), 4)
        self.assertAlmostEqual(w.profile.cuts.pieces[2].y, 2 * 3800 / 3)
        w.undo.click()
        self.assertEqual(len(w.canvas.panels), 5)
        w.reset()
        self.assertIsNone(w.profile.cuts)
        w.undo.click()
        self.assertEqual(len(w.canvas.panels), 5)

    def test_screen_drawing_drag_and_corner_resize(self):
        w = self.w
        self.queue(self.row(panel_widths="1000", height_mm="800"))
        self.mode(1)
        self.drag((100, 120), (650, 550))
        s = w.profile.cuts.screen
        self.assertAlmostEqual(s.width, 550)
        self.assertAlmostEqual(s.height, 430)
        self.drag((300, 300), (390, 385))
        self.assertAlmostEqual(w.profile.cuts.screen.x, 190)
        self.assertAlmostEqual(w.profile.cuts.screen.y, 205)
        self.drag((740, 635), (780, 685))
        self.assertAlmostEqual(w.profile.cuts.screen.height, 480)
        w.undo.click()
        self.assertAlmostEqual(w.profile.cuts.screen.height, 430)
        w.undo.click()
        self.assertEqual(w.profile.cuts.screen, s)

    def test_manual_move_draw_snap_and_shared_horizontal_divider(self):
        w = self.w
        self.queue(self.row(panel_widths="500 500", height_mm="800"))
        self.mode(2)
        self.value("width", "300")
        self.value("height", "300")
        self.drag((100, 100), (295, 300))
        self.assertAlmostEqual(w.profile.cuts.pieces[0].right, 500)
        self.assertAlmostEqual(w.profile.cuts.pieces[0].y, 200)
        self.drag((100, 530), (499, 730))
        self.assertEqual(len(w.canvas.panels), 3)
        self.assertAlmostEqual(w.profile.cuts.pieces[-1].right, 500)
        self.editor.select(1)
        self.editor.split.click()
        self.wait()
        self.drag((700, 400), (700, 460))
        self.assertAlmostEqual(w.profile.cuts.pieces[1].height, 460)
        self.assertAlmostEqual(w.profile.cuts.pieces[2].y, 460)
        self.assertAlmostEqual(w.profile.cuts.pieces[2].height, 340)
        self.assertFalse(self.messages)

    def test_snap_is_optional_and_respects_full_extents(self):
        cuts = Cuts(pieces=(Piece(0, 0, 400, 300), Piece(500, 0, 300, 300, group=2)))
        g = Gesture(0, "move", (50, 50), cuts)
        for tol, right in ((0, 495), (7, 500)):
            updated, i = proposal(g, (145, 50), (800, 600), tol)
            self.assertEqual(updated.pieces[i].right, right)
        self.assertEqual(proposal(g, (50, 700), (800, 600), 7)[0].pieces[0].bottom, 600)

    def test_rejected_edits_and_shortcuts_cannot_export_intersecting_rectangles(self):
        w = self.w
        self.queue()
        self.mode(2)
        previous = w.profile.cuts
        self.editor.fields["width"].setText("20")
        w.export()
        self.wait()
        self.assertEqual(w.profile.cuts, previous)
        self.assertTrue(any("intersect" in text for _, text in self.messages))
        self.assertFalse(self.out.exists() and list(self.out.iterdir()))
