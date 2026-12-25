"""One size for many artboards: what it does to each, the window, and one undo for all."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_core.profiles import ArtworkProfile
from src.artboard_cutter_core.sizing import Allowance, in_proportion, plan_resize, usual_size
from src.artboard_cutter_core.settings import load_settings
from src.artboard_cutter_ui.sizing import CLEAR, SizeDialog
from tests.qt_case import DesktopCase

CONTROL = Qt.KeyboardModifier.ControlModifier
LED = Cuts(screen=Piece(5, 5, 5, 5))


def artwork(width=733., height=267., **changes):
    values = dict(original_width_mm=width, original_height_mm=height, panel_widths=str(width), height_mm=str(height))
    return ArtworkProfile("Wall.pdf", **{**values, **changes})


class PlanTests(unittest.TestCase):
    def test_both_sides(self):
        plan = plan_resize(artwork(), 1100, 400)
        self.assertEqual((plan.panel_widths, plan.height_mm, plan.size), ("1100", "400", (1100, 400)))
        self.assertTrue(plan.changed)
        self.assertAlmostEqual(plan.stretch, (1100 / 733) / (400 / 267) - 1 if 1100 / 733 > 400 / 267 else (400 / 267) / (1100 / 733) - 1)
        self.assertFalse(plan_resize(artwork(1100., 400.), 1100, 400).changed)

    def test_one_side_keeps_the_shape_with_its_bleed(self):
        plan = plan_resize(artwork(2000., 1000.), 1000, None)
        self.assertEqual((plan.size, plan.stretch), ((1000, 500), 0))
        self.assertEqual(plan_resize(artwork(2000., 1000.), None, 500).size, (1000, 500))
        plan = plan_resize(artwork(1040., 540., bleed_mm="20"), 2040, None)
        self.assertEqual(plan.size, (2040, 1040))
        self.assertAlmostEqual(plan.stretch, 0)
        self.assertTrue(plan_resize(artwork(None, None, panel_widths="5", height_mm="5"), 10, None).problem)

    def test_panels_keep_their_share(self):
        plan = plan_resize(artwork(panel_widths="1200 1200 600"), 1500, 400)
        self.assertEqual(plan.panel_widths, "600 600 300")
        thirds = plan_resize(artwork(panel_widths="7 7 7"), 1000, 400)
        self.assertEqual(sum(map(float, thirds.panel_widths.split())), 1000)

    def test_in_proportion(self):
        self.assertEqual(in_proportion((1000, 500), 0, width=2000), (2000, 1000))
        self.assertEqual(in_proportion((1000, 500), 0, height=250), (500, 250))
        width, height = in_proportion((1000, 480), 10, height=980)
        self.assertEqual((width, height), (2020, 980))  # the artwork is 1020 × 500 with its bleed
        with self.assertRaises(ValueError):
            in_proportion((4000, 500), 20, width=1)

    def test_what_cannot_be_resized_says_why(self):
        self.assertIn("fixed", plan_resize(artwork(cuts=LED), 1100, 400).problem)
        self.assertFalse(plan_resize(artwork(cuts=LED), 733, 267).problem)
        self.assertTrue(plan_resize(artwork(bleed_mm="?"), 1100, 400).problem)
        self.assertTrue(plan_resize(artwork(panel_widths="500 500", overlap_mm="40"), 60, 400).problem)
        self.assertEqual(plan_resize(artwork(panel_widths="?"), 1100, 400).panel_widths, "1100")

    def test_bleed_and_overlap(self):
        # Drawn without bleed: 20 mm around it stretches the artwork, and switching it off ends that.
        art = artwork(1100., 400., bleed_mm="20", overlap_mm="40")
        self.assertAlmostEqual(plan_resize(art, 1100, 400).stretch, 440 / 400 / (1140 / 1100) - 1)
        off = plan_resize(art, None, None, Allowance(False))
        self.assertEqual((off.changed, off.bleed, off.stretch), (False, {"bleed_on": False}, 0))
        self.assertEqual((off.panel_widths, off.height_mm), (art.panel_widths, art.height_mm))
        self.assertEqual(plan_resize(art, None, None, Allowance(True, "20.0", "40")).bleed, {})
        self.assertEqual(plan_resize(art, None, None, Allowance(True, "10", "")).bleed, {"bleed_mm": "10", "overlap_mm": ""})
        # The free side follows the new bleed.
        self.assertEqual(plan_resize(artwork(1040., 540.), 2040, None, Allowance(True, "20", "")).size, (2040, 1040))
        self.assertTrue(plan_resize(artwork(panel_widths="500 500"), None, None, Allowance(True, "20", "600")).problem)
        self.assertTrue(plan_resize(artwork(panel_widths="?"), None, None, Allowance(False)).problem)

    def test_fixed_layouts_take_the_bleed_only(self):
        art = artwork(30., 30., cuts=LED)
        plan = plan_resize(art, 1100, 400, Allowance(True, "2", "4"))
        self.assertEqual((plan.changed, plan.size, plan.problem), (False, (30, 30), ""))
        self.assertIn("fixed", plan.note)
        self.assertTrue(plan_resize(art, None, None, Allowance(True, "2", "5")).problem)  # as wide as a piece

    def test_usual_size(self):
        board = (1100., 400.)
        self.assertEqual(usual_size([board, (733., 267.), (1099.92, 400.03), board]), board)
        self.assertEqual(usual_size([(1099.92, 400.03)] * 3), board)
        self.assertIsNone(usual_size([board, board, (1., 2.), (3., 4.)]))
        self.assertIsNone(usual_size([board, None]))
        self.assertIsNone(usual_size([]))


class SizingBase(DesktopCase):
    def setUp(self):
        super().setUp()
        self.w.resize(1300, 865)

    def open(self, sizes, **changes):
        self.keys = self.queue(*(self.row(self.png(f"Wall{n}"), selected=False, panel_widths=w, height_mm=h, **changes)
                                 for n, (w, h) in enumerate(sizes)))
        return self.keys

    def sizes(self):
        return [(p.panel_widths, p.height_mm) for p in self.w.profiles.values()]


class BatchSizeTests(SizingBase):
    def run_batch(self, act):
        """Press the button, let act() use the window, and return what it returned."""
        seen = []

        def use(dialog):
            seen.append(act(dialog))
            return dialog.result()
        with patch.object(SizeDialog, "exec", use):
            self.w.size_button.click()
        self.wait()
        return seen[0] if seen else None

    def test_odd_one_is_named_and_follows_the_rest(self):
        *_, odd = self.open([("1100", "400")] * 4 + [("733", "267")])
        w = self.w
        self.assertTrue(w.size_button.isVisible())

        def act(d):
            self.assertEqual([(e.text(), e.placeholderText()) for e in d.fields], [("", "Varies")] * 2)
            self.assertIn("Wall4", d.odd.text())
            self.assertFalse(d.odd.isHidden())
            self.assertFalse(d.apply.isEnabled())
            d.use_usual.click()
            self.assertEqual((d.width_edit.text(), d.height_edit.text()), ("1100", "400"))
            self.assertEqual(list(d.chosen()), [odd])
            self.assertIn("1 artboard", d.apply.text())
            self.assertEqual(d.items[self.keys[0]].text(2), "Same")
            d.apply.click()
        self.run_batch(act)
        self.assertEqual(self.sizes(), [("1100", "400")] * 5)
        self.assertEqual(w.canvas.scene.boards[odd].width, 1100)
        self.assertIn("1100", w.tree.items[odd].text(2))
        self.assertTrue(w.has_unsaved_changes())
        # The open artboard was right already. Undo still takes back what just happened.
        self.assertNotEqual(w.active, odd)
        QTest.keyClick(w.canvas, Qt.Key.Key_Z, CONTROL)
        self.assertEqual(self.sizes()[-1], ("733", "267"))
        self.assertEqual(w.canvas.scene.boards[odd].width, 733)
        QTest.keyClick(w.canvas, Qt.Key.Key_Y, CONTROL)
        self.assertEqual(self.sizes()[-1], ("1100", "400"))

    def test_only_selected_and_ticked(self):
        a, b, c, d = self.open([("10 10", "20")] * 4)
        self.w.pick_boards({a, b, c})

        def act(dialog):
            self.assertEqual(list(dialog.items), [a, b, c])
            dialog.items[b].setCheckState(0, CLEAR)
            dialog.width_edit.setText("50")
            dialog.height_edit.setText("30")
            dialog.apply.click()
        self.run_batch(act)
        self.assertEqual(self.sizes(), [("25 25", "30"), ("10 10", "20"), ("25 25", "30"), ("10 10", "20")])
        self.assertEqual((self.w.total.text(), self.w.height_edit.text()), ("50", "30"))

    def test_undo_leaves_later_changes_alone(self):
        a, b, c = self.open([("20", "20")] * 3)

        def act(d):
            d.width_edit.setText("60")
            d.height_edit.setText("30")
            d.apply.click()
        self.run_batch(act)
        w = self.w
        w.pick_boards({b})
        w.height_edit.setText("44")
        w.height_edit.editingFinished.emit()
        w.pick_boards({a})
        w.undo.click()
        self.assertEqual(self.sizes(), [("20", "20"), ("60", "44"), ("20", "20")])
        self.assertIn("1 artboard changed since", w.status.toolTip())
        w.pick_boards({b})
        w.undo.click()
        self.assertEqual(self.sizes()[1], ("60", "30"))
        w.undo.click()
        self.assertEqual(self.sizes(), [("20", "20")] * 3)
        w.redo.click()
        self.assertEqual(self.sizes(), [("60", "30")] * 3)

    def test_deleted_artboard_comes_back_and_the_batch_still_undoes(self):
        a, b, _ = self.open([("20", "20")] * 3)
        self.run_batch(lambda d: (d.width_edit.setText("60"), d.apply.click()))
        w = self.w
        w.remove_artboards({b})
        self.wait()
        w.undo.click()
        self.wait()
        self.assertEqual(self.sizes(), [("60", "20")] * 3)
        w.undo.click()
        self.assertEqual(self.sizes(), [("20", "20")] * 3)

    def test_cancel_empty_and_wrong_sizes_change_nothing(self):
        self.open([("20", "20"), ("30", "25")])
        before = self.sizes()

        def act(d):
            self.assertEqual((d.width_edit.text(), d.odd.isHidden()), ("", True))
            for width, height in (("", ""), ("abc", "5"), ("-4", "5"), ("0", ""), ("inf", "5"), ("nan", "")):
                d.width_edit.setText(width)
                d.height_edit.setText(height)
                self.assertFalse(d.apply.isEnabled(), (width, height))
            d.width_edit.setText("98")
            d.height_edit.setText("")
            self.assertTrue(d.apply.isEnabled())
            self.assertEqual([d.items[k].text(2) for k in self.keys], ["98 × 20 mm", "98 × 25 mm"])
            d.cancel.click()
        self.run_batch(act)
        self.assertEqual(self.sizes(), before)
        self.assertFalse(self.w.undo.isEnabled())

    def test_led_layout_keeps_its_size(self):
        a, b = self.open([("20", "20")] * 2)
        self.w.profiles[b].cuts = LED

        def act(d):
            d.width_edit.setText("60")
            self.assertTrue(d.items[b].isDisabled())
            self.assertEqual(list(d.chosen()), [a])
            d.apply.click()
        self.run_batch(act)
        self.assertEqual(self.sizes(), [("60", "20"), ("20", "20")])

    def bleeds(self):
        return [(p.bleed_on, p.bleed_mm, p.overlap_mm) for p in self.w.profiles.values()]

    def test_bleed_for_all_and_one_undo(self):
        self.open([("20", "20"), ("30", "30"), ("40", "25")], bleed_mm="2", overlap_mm="4")
        w = self.w

        def off(d):
            self.assertEqual((d.bleed_edit.text(), d.overlap_edit.text()), ("2", "4"))
            self.assertTrue(d.switch.isChecked())
            self.assertFalse(d.allowance.isHidden())
            self.assertFalse(d.apply.isEnabled())
            d.switch.click()
            self.assertTrue(d.allowance.isHidden())
            self.assertEqual(d.items[self.keys[0]].text(3), "2 / 4 mm → Off")
            d.apply.click()
        self.run_batch(off)
        self.assertEqual(self.bleeds(), [(False, "2", "4")] * 3)
        self.assertFalse(w.bleed_switch.isChecked())
        self.assertEqual([b.bleed for b in w.canvas.scene.boards.values()], [0, 0, 0])

        def on(d):
            self.assertTrue(d.allowance.isHidden())
            d.switch.click()
            self.assertFalse(d.allowance.isHidden())
            self.assertEqual((d.bleed_edit.text(), d.overlap_edit.text()), ("2", "4"))
            d.bleed_edit.setText("3")
            d.overlap_edit.setText("")
            d.apply.click()
        self.run_batch(on)
        self.assertEqual(self.bleeds(), [(True, "3", "")] * 3)
        self.assertEqual(self.sizes(), [("20", "20"), ("30", "30"), ("40", "25")])
        self.assertEqual([b.bleed for b in w.canvas.scene.boards.values()], [3, 3, 3])
        w.undo.click()
        self.assertEqual(self.bleeds(), [(False, "2", "4")] * 3)
        w.undo.click()
        self.assertEqual(self.bleeds(), [(True, "2", "4")] * 3)

    def test_what_varies_stays_until_it_is_set(self):
        a, b, c, d = self.open([("20", "20")] * 4, bleed_mm="2", overlap_mm="4", overlap_marks=True, overlap_mark_opacity="30")
        p = self.w.profiles
        p[b].bleed_on, p[c].bleed_mm, p[c].overlap_mark_opacity, p[d].overlap_marks = False, "5", "80", False

        def marks():
            return [(v.overlap_marks, v.overlap_mark_opacity) for v in p.values()]
        before, marks_before = self.bleeds(), marks()

        def only_width(dialog):
            self.assertEqual((dialog.bleed_on, dialog.switch.offset, dialog.marks.offset), (None, 0.5, 0.5))
            self.assertTrue(dialog.allowance.isHidden())
            self.assertFalse(dialog.apply.isEnabled())
            dialog.width_edit.setText("60")
            dialog.apply.click()
        self.run_batch(only_width)
        self.assertEqual((self.sizes(), self.bleeds(), marks()), ([("60", "20")] * 4, before, marks_before))

        def one_by_one(dialog):
            dialog.switch.click()
            self.assertEqual([(e.text(), e.placeholderText()) for e in (dialog.bleed_edit, dialog.overlap_edit)],
                             [("", "Varies"), ("4", "Auto")])
            self.assertTrue(dialog.opacity.isHidden())
            self.assertEqual(list(dialog.chosen()), [b])
            dialog.marks.click()
            self.assertEqual((dialog.opacity_edit.text(), dialog.opacity_edit.placeholderText()), ("", "Varies"))
            self.assertEqual(list(dialog.chosen()), [b, d])
            for edit, texts in ((dialog.bleed_edit, ("-1", "x", "inf")), (dialog.opacity_edit, ("101", "-1", "2.5"))):
                for text in texts:
                    edit.setText(text)
                    self.assertFalse(dialog.apply.isEnabled(), text)
                edit.clear()
            dialog.opacity_edit.setText("45")
            self.assertEqual([dialog.items[k].text(4) for k in (a, b, c, d)], ["30% → 45%", "Off → 45%", "80% → 45%", "Off → 45%"])
            dialog.apply.click()
        self.run_batch(one_by_one)
        self.assertEqual(self.bleeds(), [(True, "2", "4"), (True, "2", "4"), (True, "5", "4"), (True, "2", "4")])
        self.assertEqual(marks(), [(True, "45")] * 4)
        self.w.undo.click()
        self.assertEqual((self.bleeds(), marks()), (before, marks_before))

    def test_the_chain_keeps_each_shape(self):
        a, b = self.open([("40", "20"), ("30", "20")], bleed_on=False)
        w = self.w
        chains = len(w.chains)

        def act(d):
            d.width_edit.setText("60")
            self.assertEqual(d.height_edit.text(), "20")
            d.chain.click()
            self.assertEqual((d.height_edit.text(), d.height_edit.placeholderText()), ("", "Auto"))
            self.assertEqual([d.items[k].text(2) for k in (a, b)], ["60 × 30 mm", "60 × 40 mm"])
            d.height_edit.setText("10")
            self.assertEqual((d.width_edit.text(), d.width_edit.placeholderText()), ("", "Auto"))
            self.assertEqual([d.items[k].text(2) for k in (a, b)], ["20 × 10 mm", "15 × 10 mm"])
            d.apply.click()
        self.run_batch(act)
        self.assertEqual(self.sizes(), [("20", "10"), ("15", "10")])
        self.assertTrue(w.keep_shape and w.chains[0].isChecked())
        self.assertEqual(len(w.chains), chains)

    def test_moved_artboards_do_not_end_up_on_each_other(self):
        self.open([("20", "20")] * 3)
        w = self.w
        w.canvas.scene.recenter()
        self.run_batch(lambda d: (d.width_edit.setText("300"), d.height_edit.setText("300"), d.apply.click()))
        rects = list(w.canvas.scene.rects.values())
        self.assertFalse(any(a.intersects(b) for i, a in enumerate(rects) for b in rects[:i]))
        self.assertIn("overlap", w.status.toolTip())

    def test_button_needs_several_finished_imports(self):
        self.open([("20", "20")])
        self.assertFalse(self.w.size_button.isVisible())
        self.open([("20", "20")] * 2)
        self.w.pending.add("coming")
        self.w._enable()
        self.assertFalse(self.w.size_button.isEnabled())
        self.w.pending.clear()
        self.w._enable()
        self.assertTrue(self.w.size_button.isEnabled())


class SelectionSettingsTests(SizingBase):
    """The floating settings while several artboards are selected."""

    def select(self, *keys):
        self.w.pick_boards(set(keys))
        self.wait()
        return self.w.selection_settings

    def type(self, field, text):
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, text)
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.wait()

    def test_the_window_shows_all_of_its_content(self):
        for bleed in (True, False):  # with bleed on, nothing in the window wraps
            with self.subTest(bleed=bleed):
                a, b = self.open([("40", "20"), ("30", "30")], bleed_on=bleed)
                s = self.select(a, b)
                self.assertGreaterEqual(s.height(), 42 + s.form.layout().totalMinimumSize().height())
                self.w.pick_boards({a})
                self.wait()

    def test_one_side_for_all_and_one_undo(self):
        a, b, c = self.open([("20", "20"), ("30 30", "20"), ("40", "25")], bleed_on=False)
        s = self.select(a, b)
        w = self.w
        self.assertTrue(s.isVisible())
        self.assertFalse(w.inspector.isVisible())
        width, height = s.fields["width"], s.fields["height"]
        self.assertEqual((width.text(), width.placeholderText()), ("", "Varies"))
        self.assertEqual(height.text(), "20")
        self.type(width, "50")
        self.assertEqual(self.sizes(), [("50", "20"), ("25 25", "20"), ("40", "25")])
        self.assertEqual((width.text(), width.placeholderText()), ("50", ""))
        QTest.keyClick(width, Qt.Key.Key_Z, CONTROL)  # still in the box, but nothing is being typed
        self.assertEqual(self.sizes(), [("20", "20"), ("30 30", "20"), ("40", "25")])
        self.assertEqual((width.text(), width.placeholderText()), ("", "Varies"))
        s = self.select(a, b, c)
        self.assertEqual(height.placeholderText(), "Varies")
        self.assertEqual(s.handle.full_text.split()[-3:], ["3", "artboards", "selected"])

    def test_leaving_a_box_applies_it_and_wrong_or_empty_does_not(self):
        a, b = self.open([("20", "20"), ("30", "20")])
        s = self.select(a, b)
        before = self.sizes()
        for text in ("x", "0", "-5", "inf"):
            self.type(s.fields["height"], text)
            self.assertEqual((self.sizes(), s.fields["height"].text()), (before, "20"), text)
        s.fields["height"].setFocus()
        s.fields["height"].clear()
        s.fields["width"].setFocus()
        self.w.canvas.setFocus()
        self.assertEqual((self.sizes(), s.fields["height"].text()), (before, "20"))
        self.assertFalse(self.w.undo.isEnabled())
        s.fields["height"].setFocus()
        s.fields["height"].setText("33")
        self.w.canvas.setFocus()
        self.assertEqual(self.sizes(), [("20", "33"), ("30", "33")])

    def test_bleed_and_overlap(self):
        a, b, c = self.open([("20", "20")] * 3, bleed_mm="2", overlap_mm="4")
        w, p = self.w, self.w.profiles
        p[b].bleed_mm, p[b].overlap_mm, p[c].bleed_on = "5", "", False
        s = self.select(a, b)
        self.assertTrue(s.switch.isChecked())
        self.assertEqual([s.fields[n].placeholderText() for n in ("bleed_mm", "overlap_mm")], ["Varies"] * 2)
        self.type(s.fields["bleed_mm"], "3")
        self.assertEqual([v.bleed_mm for v in p.values()], ["3", "3", "2"])
        self.assertEqual([v.overlap_mm for v in p.values()], ["4", "", "4"])
        self.type(s.fields["overlap_mm"], "7")
        self.assertEqual([v.overlap_mm for v in p.values()], ["7", "7", "4"])
        s.methods.buttons()[1].click()
        self.assertEqual([v.overlap_mode for v in p.values()], ["Left", "Left", "Shared"])
        s = self.select(a, b, c)
        self.assertEqual((s.switch.offset, s.switch.isChecked()), (0.5, False))
        self.assertIn("On for 2 of 3", s.bleed_note.text())
        self.assertTrue(s.allowance.isHidden())
        self.assertIsNone(s.methods.checkedButton())
        s.switch.click()
        self.assertEqual([v.bleed_on for v in p.values()], [True] * 3)
        self.assertFalse(s.allowance.isHidden())
        s.switch.click()
        self.assertEqual([(v.bleed_on, v.bleed_mm) for v in p.values()], [(False, "3"), (False, "3"), (False, "2")])
        self.assertTrue(s.allowance.isHidden())
        self.assertEqual([board.bleed for board in w.canvas.scene.boards.values()], [0] * 3)
        w.undo.click()
        w.undo.click()
        self.assertEqual([v.bleed_on for v in p.values()], [True, True, False])
        self.assertEqual(s.switch.offset, 0.5)

    def test_marks_and_opacity(self):
        a, b, c = self.open([("20 20", "20")] * 3, bleed_mm="2", overlap_mm="4", overlap_mark_opacity="20")
        w, p = self.w, self.w.profiles
        p[b].overlap_marks, p[b].overlap_mark_opacity = True, "60"

        def marks():
            return [(v.overlap_marks, v.overlap_mark_opacity) for v in p.values()]
        s = self.select(a, b)
        percent = s.fields["overlap_mark_opacity"]
        self.assertEqual((s.marks.offset, s.marks_note.text()), (0.5, "On for 1 of 2"))
        self.assertTrue(s.opacity_row.isHidden())
        s.marks.click()
        self.assertEqual(marks(), [(True, "20"), (True, "60"), (False, "20")])
        self.assertFalse(s.opacity_row.isHidden())
        self.assertGreaterEqual(s.height(), 42 + s.form.layout().totalMinimumSize().height())
        self.assertEqual((percent.text(), percent.placeholderText()), ("", "Varies"))
        for text in ("101", "x", "2.5"):
            self.type(percent, text)
            self.assertEqual((marks()[:2], percent.text()), ([(True, "20"), (True, "60")], ""), text)
        self.type(percent, "45")
        self.assertEqual(marks(), [(True, "45"), (True, "45"), (False, "20")])
        self.assertEqual((s.opacity.value(), w.percent.text()), (45, "45"))
        s.opacity.setSliderDown(True)
        s.opacity.setValue(70)
        s.opacity.setValue(80)
        self.assertEqual((percent.text(), marks()[0]), ("80", (True, "45")))
        s.opacity.setSliderDown(False)
        self.assertEqual(marks(), [(True, "80"), (True, "80"), (False, "20")])
        w.undo.click()
        self.assertEqual((marks()[:2], s.opacity.value()), ([(True, "45")] * 2, 45))
        s.marks.click()
        self.assertEqual(marks(), [(False, "45"), (False, "45"), (False, "20")])
        self.assertTrue(s.opacity_row.isHidden())

    def test_fixed_layout_is_named_and_stays(self):
        a, b = self.open([("20", "20")] * 2)
        self.w.profiles[b].cuts = LED
        s = self.select(a, b)
        self.type(s.fields["width"], "60")
        self.assertEqual(self.sizes(), [("60", "20"), ("20", "20")])
        self.assertIn("Changed 1 artboard, but not 1 artboard. LED screen", self.w.status.toolTip())

    def test_close_and_reopen(self):
        a, b, c = self.open([("20", "20")] * 3)
        w = self.w
        s = self.select(a, b)
        self.assertTrue(w.toggle_inspector.isChecked())
        s.dismiss.click()
        self.assertFalse(s.isVisible() or w.toggle_inspector.isChecked())
        self.assertFalse(self.select(a, b, c).isVisible())
        w.toggle_inspector.click()
        self.assertTrue(s.isVisible())
        self.assertFalse(w.inspector.isVisible())
        self.select(a)
        self.assertEqual((s.isVisible(), w.inspector.isVisible()), (False, True))
        self.assertTrue(self.select(b, c).isVisible())
        w._focus_mode()
        self.assertFalse(s.isVisible())
        w._focus_mode()
        self.assertTrue(s.isVisible())
        w.select_artboard(False)
        self.assertFalse(s.isVisible())

    def test_typed_size_is_used_by_an_export(self):
        a, b = self.open([("20", "20")] * 2)
        s = self.select(a, b)
        s.fields["width"].setText("44")
        self.assertTrue(self.w.drafts_ready({a, b}, counts=True))
        self.assertEqual(self.sizes(), [("44", "20")] * 2)


class KeepProportionsTests(SizingBase):
    """The chain between width and height."""

    def type(self, field, text):
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, text)
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.wait()

    def test_one_artboard_follows_either_side(self):
        a, b = self.open([("30 10", "20"), ("30", "20")], bleed_on=False)
        w = self.w
        w.pick_board(a)
        self.wait()
        self.type(w.height_edit, "25")
        self.assertEqual(self.sizes()[0], ("30 10", "25"))
        self.type(w.height_edit, "20")
        chain, other = w.chains
        self.assertTrue(chain.isVisible())
        chain.click()
        self.assertTrue(chain.isChecked() and other.isChecked())
        self.type(w.total, "100")  # by way of 1 and 10
        self.assertEqual((self.sizes()[0], w.height_edit.text()), (("75 25", "50"), "50"))
        self.type(w.height_edit, "10")
        self.assertEqual((self.sizes()[0], w.total.text()), (("15 5", "10"), "20"))
        w._history(-1)
        self.assertEqual((self.sizes()[0], w.height_edit.text()), (("75 25", "50"), "50"))
        self.assertEqual(self.sizes()[1], ("30", "20"))
        w.persist()
        self.assertTrue(load_settings().keep_shape)
        chain.click()
        self.type(w.total, "40")
        self.assertEqual(self.sizes()[0], ("30 10", "50"))

    def test_a_first_digit_smaller_than_the_bleed_does_not_get_in_the_way(self):
        a, = self.open([("4000", "500")], bleed_mm="20")
        w = self.w
        w.pick_board(a)
        self.wait()
        w.chains[0].click()
        self.type(w.total, "1980")
        self.assertEqual(self.sizes(), [("1980", "230")])
        self.type(w.height_edit, "500")
        self.assertEqual(self.sizes(), [("4000", "500")])
        self.assertFalse(w.invalid_totals)

    def test_several_each_keep_their_own_shape(self):
        a, b = self.open([("40", "20"), ("30", "30")], bleed_on=False)
        w = self.w
        w.pick_boards({a, b})
        self.wait()
        s = w.selection_settings
        w.chains[1].click()
        self.type(s.fields["width"], "60")
        self.assertEqual(self.sizes(), [("60", "30"), ("60", "60")])
        w._history(-1)
        self.assertEqual(self.sizes(), [("40", "20"), ("30", "30")])
