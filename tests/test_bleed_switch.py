"""One switch for bleed and overlap that never loses the typed values."""
import json
from dataclasses import replace

import pymupdf as fitz

from src.artboard_cutter_core.batch import validate_profile
from src.artboard_cutter_core.jobs import load_job, save_job
from src.artboard_cutter_core.settings import AppSettings, load_settings, save_settings
from src.artboard_cutter_core.sizing import plan_resize
from src.artboard_cutter_ui.boards import Board
from tests.qt_case import DesktopCase


class BleedSwitchTests(DesktopCase):
    def bled(self, **changes):
        return self.row(panel_widths="100 100", height_mm="100", bleed_mm="20", overlap_mm="40",
                        overlap_marks=True, overlap_mark_opacity="11", export_mode="PDF Preserve", **changes)

    def values(self, p):
        return p.bleed_mm, p.overlap_mm, p.overlap_mode, p.overlap_marks, p.overlap_mark_opacity

    def sizes(self, folder):
        found = []
        for path in sorted(folder.glob("*.pdf")):
            with fitz.open(path) as doc:
                found.append(tuple(round(v / 72 * 25.4, 1) for v in (doc[0].rect.width, doc[0].rect.height)))
        return found

    def test_off_and_on_changes_canvas_and_keeps_every_value(self):
        self.queue(replace(self.bled(overlap_mode="Left"), panel_widths="98 98", height_mm="94"))
        w = self.w
        before = self.values(w.profile)
        self.assertTrue(w.bleed_switch.isChecked())
        self.assertEqual((w.canvas.page_w, w.canvas.page_h), (236, 134))
        w.bleed_switch.click()
        self.assertEqual((w.canvas.page_w, w.canvas.page_h), (196, 94))
        self.assertEqual([p.outer_width for p in w.canvas.panels], [98, 98])
        self.assertFalse(w.canvas.options.overlap_marks)
        self.assertTrue(w.bleed_controls.isHidden())
        self.assertIn("20 mm bleed and 40 mm overlap", w.bleed_off.text())
        self.assertFalse(w.legend_off.isHidden())
        self.assertIn("overlap are off", w.status.toolTip())
        self.assertEqual(self.values(w.profile), before)
        w.bleed_switch.click()
        self.assertEqual((w.canvas.page_w, w.canvas.page_h), (236, 134))
        self.assertEqual(self.values(w.profile), before)
        self.assertEqual((w.bleed.text(), w.overlap.text(), w.percent.text()), ("20", "40", "11"))
        self.assertTrue(w.legend_off.isHidden())

    def test_undo_and_each_artwork_has_its_own_switch(self):
        first, second = self.queue(self.bled(), self.bled(file_path=str(self.png("Hall"))))
        w = self.w
        w.bleed_switch.click()
        w.tree.select_key(second)
        self.wait()
        self.assertTrue(w.bleed_switch.isChecked())
        w.tree.select_key(first)
        self.wait()
        self.assertFalse(w.bleed_switch.isChecked())
        w._history(-1)
        self.assertTrue(w.bleed_switch.isChecked())
        w._history(1)
        self.assertFalse(w.profile.bleed_on)

    def test_exported_panels_follow_the_switch_and_export_says_so(self):
        for on, expected in ((False, [(100, 100)] * 2), (True, [(140, 140)] * 2)):
            self.queue(self.bled(bleed_on=on))
            self.messages.clear()
            folder = self.root / str(on)
            self.w.set_directory(folder)
            self.w.message = lambda title, text, **kw: self.messages.append((title, text)) or True
            self.w.export()
            self.wait()
            self.assertEqual(self.sizes(folder), expected, self.messages)
            text = dict(self.messages)["Export preflight"]
            self.assertEqual("Bleed and overlap are OFF for 1 of 1" in text, not on)

    def test_saved_jobs_keep_values_and_earlier_programs_refuse_a_job_with_it_off(self):
        job = self.root / "Wall.artboard-job"
        off = self.bled(bleed_on=False)
        save_job(job, [off])
        self.assertEqual(json.loads(job.read_text(encoding="utf-8"))["version"], 4)
        self.assertEqual(load_job(job), [off])
        save_job(job, [replace(off, bleed_on=True)])
        payload = json.loads(job.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 2)
        del payload["profiles"][0]["bleed_on"]
        job.write_text(json.dumps(payload), encoding="utf-8")
        self.assertIs(load_job(job)[0].bleed_on, True)
        payload["profiles"][0]["bleed_on"] = "false"
        job.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bleed_on must be true or false"):
            load_job(job)

    def test_settings_and_presets_remember_it(self):
        path = self.root / "settings.json"
        save_settings(AppSettings(bleed_mm="20", bleed_on=False,
                                  presets={"Flat": {"bleed_mm": "20", "bleed_on": "False"}, "Old": {"bleed_mm": "5"}}), path)
        saved = load_settings(path)
        self.assertIs(saved.bleed_on, False)
        self.queue(self.bled())
        w = self.w
        w.session.settings = saved
        for name, on, bleed in (("Flat", False, "20"), ("Old", True, "5")):
            w.refresh_presets(name)
            w.apply_preset()
            self.assertIs(w.profile.bleed_on, on)
            self.assertEqual(w.profile.bleed_mm, bleed)

    def test_every_size_calculation_agrees_when_off(self):
        off = self.bled(bleed_on=False)
        flat = replace(off, bleed_on=True, bleed_mm="0", overlap_mm="0", overlap_marks=False)
        self.assertEqual(validate_profile(off), validate_profile(flat))
        self.assertEqual(Board.from_profile(off), Board.from_profile(flat))
        self.assertEqual(plan_resize(off, 300, None), plan_resize(flat, 300, None))
        # An unfinished number can't stop an export that doesn't use it.
        self.assertEqual(validate_profile(replace(off, bleed_mm="", overlap_mm="x")), validate_profile(flat))

    def test_manual_layout_follows_it(self):
        self.queue(self.bled(bleed_on=False))
        w = self.w
        w.piece_editor.change_mode(2)
        self.assertEqual([(p.outer_width, p.outer_height) for p in w.canvas.panels], [(100, 100)] * 2)
        w.bleed_switch.click()
        self.assertEqual([(p.outer_width, p.outer_height) for p in w.canvas.panels], [(140, 140)] * 2)

    def test_switching_on_opens_a_folded_section(self):
        self.queue(self.bled(bleed_on=False))
        w = self.w
        body = w.bleed_controls.parentWidget()
        body.hide()
        w.bleed_switch.click()
        self.assertFalse(body.isHidden())
