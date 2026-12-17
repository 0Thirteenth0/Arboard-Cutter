"""Panel-count safety, measurement round trips and bounded preview drawing."""

import json
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.artboard_cutter_core.jobs import load_job
from src.artboard_cutter_core.layout import (
    add_evenly_distributed_panel,
    compute_panel_layout,
    parse_widths_list,
    redistribute_panel_widths,
    split_last_panel_width,
)
from src.artboard_cutter_core.output_io import build_output_paths
from src.artboard_cutter_core.profiles import ArtworkProfile


class PanelLimitTests(unittest.TestCase):
    def test_limit_before_building_the_panel_set(self):
        widths = [10.0] * 999
        self.assertEqual(len(redistribute_panel_widths(5000, 999)), 999)
        self.assertEqual(parse_widths_list("10," * 999), widths)
        for operation in (
            lambda: parse_widths_list("10," * 1000),
            lambda: add_evenly_distributed_panel(widths),
            lambda: split_last_panel_width(widths),
            lambda: redistribute_panel_widths(5000, 1000),
            lambda: compute_panel_layout([10.0] * 1000, 0, 0),
            lambda: build_output_paths(Path("."), "panel", 1000, "pdf"),
        ):
            with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, "999"):
                operation()

    def test_imported_job_cannot_bypass_the_panel_limit(self):
        with tempfile.TemporaryDirectory() as td:
            job = Path(td) / "import.artboard-job"
            profile = {"file_path": "art.pdf", "panel_widths": "1 " * 1000}
            job.write_text(json.dumps({"version": 1, "profiles": [profile]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "999"):
                load_job(job)


class PanelEditorTests(unittest.TestCase):
    def setUp(self):
        from artboard_cutter_gui_advanced import App

        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=temp))
        try:
            app = self.app = App()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        self.addCleanup(app.destroy)
        app.withdraw()
        app.update_idletasks()
        app._active_iid = app.files_tree.insert("", "end")
        app._profiles[app._active_iid] = ArtworkProfile(file_path="source.pdf")
        app.height_var.set("600")
        app.widths_var.set("1000")

    def test_typed_count_above_limit_leaves_layout_intact(self):
        self.app.panel_count_var.set("1000")
        with patch("artboard_cutter_gui_advanced.messagebox.showerror"):
            self.app.on_set_panel_count()
        self.assertEqual(self.app.widths_var.get(), "1000")

    def test_repeated_redistribution_and_add_preserve_exported_width(self):
        app = self.app
        for total, count in ((1000, 3), (5000, 303), (11.12345, 7)):
            with self.subTest(total=total, count=count):
                app.widths_var.set(str(total))
                for n in (count, 5, count):
                    app.panel_count_var.set(str(n))
                    app.on_set_panel_count()
                    profile = app._profiles[app._active_iid]
                    widths = app._validate_profile_for_export(profile).widths_mm
                    self.assertEqual(len(widths), n)
                    self.assertAlmostEqual(sum(widths), total, places=9)
                app.on_add_panel()
                widths = app._validate_profile_for_export(profile).widths_mm
                self.assertEqual(len(widths), count + 1)
                self.assertAlmostEqual(sum(widths), total, places=9)

    def test_zoom_only_renders_visible_region_and_reuses_nearby_pixels(self):
        app = self.app
        app._preview_zoom = 8.0
        app._bg_preview_im = Image.new("RGB", (300, 190), "red")
        app._bg_preview_im.paste("blue", (150, 0, 300, 190))
        canvas = app.preview_canvas
        # Refuse the old >1 GB request without making the allocation.
        requested = []
        resize = Image.Image.resize

        def limited_resize(image, size, *args, **kwargs):
            requested.append(size)
            if size[0] * size[1] > 8_000_000:
                raise MemoryError("Preview too large")
            return resize(image, size, *args, **kwargs)

        with (patch.object(canvas, "winfo_width", return_value=3048),
              patch.object(canvas, "winfo_height", return_value=1948),
              patch.object(Image.Image, "resize", limited_resize)):
            app._render_preview_canvas([], 0, 1900, 3000)
            self.assertIsNotNone(app._bg_preview_tk, requested)
            self.assertLessEqual(app._bg_preview_tk.width(), 3304)
            self.assertLessEqual(app._bg_preview_tk.height(), 2204)
            # Color boundary remains tied to the center of the artwork.
            image_id = next(item for item in canvas.find_all() if canvas.type(item) == "image")
            x, y = canvas.coords(image_id)
            photo = canvas.itemcget(image_id, "image")
            self.assertEqual(app.tk.call(photo, "get", int(1424 - x), int(974 - y)), (255, 0, 0))
            self.assertEqual(app.tk.call(photo, "get", int(1624 - x), int(974 - y)), (0, 0, 255))
            app._preview_pan = [1, 0]
            app._render_preview_canvas([], 0, 1900, 3000)
            self.assertEqual(len(requested), 1)
            app._preview_pan = [30_000, 0]
            app._render_preview_canvas([], 0, 1900, 3000)
            self.assertFalse(any(canvas.type(item) == "image" for item in canvas.find_all()))
            self.assertEqual(len(requested), 1)
