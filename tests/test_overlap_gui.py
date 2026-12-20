"""Exercise the actual overlap switch, preview, presets and queued export."""

import time
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image

from tests.test_queue_safety import QueueWindowTestCase


class OverlapGuiTests(QueueWindowTestCase):
    def artwork(self):
        app = self.window()
        self.enterContext(patch.object(app.preview_canvas, "winfo_width", return_value=648))
        self.enterContext(patch.object(app.preview_canvas, "winfo_height", return_value=408))
        self.insert(app, "panels")
        app.on_tree_select()
        app.widths_var.set("45 45")
        app.height_var.set("50")
        app.bleed_var.set("5")
        app.overlap_var.set("10")
        return app

    def test_switch_controls_preview_placement_and_export_on_each_side(self):
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger"))
        app = self.artwork()
        canvas = app.preview_canvas
        self.assertFalse(app.overlap_marks_var.get())
        self.assertEqual(app.overlap_mark_opacity_var.get(), "20")
        self.assertTrue(app.overlap_mark_opacity_spin.instate(["disabled"]))
        self.assertFalse(canvas.find_withtag("overlap_mark"))
        app.overlap_marks_toggle.invoke()
        self.assertTrue(app.overlap_mark_opacity_spin.instate(["!disabled"]))
        app.overlap_mark_opacity_var.set("37")
        self.assertIn("37%", app._summary.get())
        self.assertTrue(app._profiles[app._active_iid].overlap_marks)
        view = app._preview_view
        for side, positions in (("Shared", [45, 45, 55, 55]), ("Left", [40, 40])):
            app.overlap_mode_var.set(side)
            coords = [canvas.coords(i) for i in canvas.find_withtag("overlap_mark")]
            xs = [(x - view["x0"]) / view["scale"] for x, *_ in coords]
            self.assertEqual(sorted(xs), positions)
            for _, y0, _, y1 in coords:
                top = (y0 - view["y0"]) / view["scale"]
                bottom = (y1 - view["y0"]) / view["scale"]
                self.assertIn((round(top, 3), round(bottom, 3)), ((0, 2.5), (57.5, 60)))
        app.export_mode_vector.invoke()
        app.on_start()
        deadline = time.monotonic() + 10
        while app._export_running and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        self.assertFalse(app._export_running)
        files = sorted((self.root / "output").glob("*.pdf"))
        self.assertEqual(len(files), 2, app.status_var.get())
        for path, expected in zip(files, (2, 0), strict=True):
            with fitz.open(path) as doc:
                strokes = [d for d in doc[0].get_drawings() if d["stroke_opacity"] < 1]
                self.assertEqual(len(strokes), expected)
                if strokes:
                    self.assertAlmostEqual(strokes[-1]["stroke_opacity"], 0.37, places=5)

    def test_opacity_controls_and_preview_follow_usable_bleed(self):
        app = self.artwork()
        app.overlap_marks_toggle.invoke()
        profile = app._profiles[app._active_iid]
        for invalid in ("", "-1", "abc", "5.5", "101"):
            app.overlap_mark_opacity_var.set(invalid)
            self.assertFalse(app.preview_canvas.find_withtag("overlap_mark"))
            with self.assertRaisesRegex(ValueError, "opacity"):
                app._validate_profile_for_export(profile)
        app.overlap_mark_opacity_var.set("0")
        self.assertFalse(app.preview_canvas.find_withtag("overlap_mark"))
        app.overlap_mark_opacity_var.set("35")
        self.assertEqual(profile.overlap_mark_opacity, "35")
        app.dpi_var.set("150")
        app.format_var.set("JPG")
        app.bleed_var.set("1")
        self.assertIn("skipped", app._summary.get().lower())
        self.assertFalse(app.preview_canvas.find_withtag("overlap_mark"))
        app.format_var.set("TIFF")
        self.assertEqual(len(app.preview_canvas.find_withtag("overlap_mark")), 4)
        app.overlap_marks_toggle.invoke()
        self.assertTrue(app.overlap_mark_opacity_spin.instate(["disabled"]))
        app.overlap_marks_toggle.invoke()
        self.assertEqual(app.overlap_mark_opacity_var.get(), "35")

    def test_preview_over_artwork_anchors_the_half_bleed_at_each_outside_edge(self):
        app = self.artwork()
        app._bg_preview_im = Image.new("RGB", (100, 60), "white")
        app.overlap_marks_toggle.invoke()
        cv = app.preview_canvas
        view = app._preview_view
        y = view["y0"]
        scale = view["scale"]
        top, bottom = [cv.bbox(item) for item in cv.find_withtag("overlap_mark")]
        self.assertEqual(top[1], round(y))
        self.assertEqual(bottom[3], round(y + 60 * scale))
        self.assertEqual(top[3] - top[1], round(2.5 * scale))
        self.assertEqual(bottom[3] - bottom[1], round(2.5 * scale))
        app.overlap_mark_opacity_var.set("0")
        self.assertFalse(cv.find_withtag("overlap_mark"))

    def test_preset_restores_marks_and_missing_dimensions_suppress_them(self):
        app = self.artwork()
        app.overlap_marks_toggle.invoke()
        app.overlap_mark_opacity_var.set("14")
        with patch("artboard_cutter_gui_advanced.simpledialog.askstring", return_value="Mounting"):
            app.on_save_preset()
        app.overlap_mark_opacity_var.set("78")
        app.overlap_marks_toggle.invoke()
        self.assertFalse(app.preview_canvas.find_withtag("overlap_mark"))
        app.on_apply_preset()
        self.assertTrue(app.overlap_marks_var.get())
        self.assertEqual(app.overlap_mark_opacity_var.get(), "14")
        self.assertEqual(len(app.preview_canvas.find_withtag("overlap_mark")), 4)
        for field, text in ((app.overlap_var, "0"), (app.bleed_var, "0"), (app.widths_var, "90")):
            previous = field.get()
            field.set(text)
            self.assertFalse(app.preview_canvas.find_withtag("overlap_mark"))
            self.assertIn("Marks need", app._summary.get())
            field.set(previous)
        app._settings.presets["Legacy"] = {"overlap_mm": "10", "bleed_mm": "5"}
        app.preset_var.set("Legacy")
        app.on_apply_preset()
        self.assertFalse(app.overlap_marks_var.get())
        self.assertEqual(app.overlap_mark_opacity_var.get(), "20")
        self.assertFalse(app.preview_canvas.find_withtag("overlap_mark"))
