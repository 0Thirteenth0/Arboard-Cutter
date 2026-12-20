"""Preview gestures must follow the latest input without resampling every event."""

from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from tests.test_queue_safety import QueueWindowTestCase


class PreviewPerformanceTests(QueueWindowTestCase):
    def artwork(self):
        app = self.window()
        self.enterContext(patch.object(app.preview_canvas, "winfo_width", return_value=648))
        self.enterContext(patch.object(app.preview_canvas, "winfo_height", return_value=448))
        self.insert(app, "panorama")
        app.on_tree_select()
        app.update_idletasks()
        app._bg_preview_im = Image.new("RGB", (800, 480), "navy")
        app.widths_var.set("50 50")
        self.assertIsNotNone(app._bg_preview_tk)
        return app

    def test_dense_guides_keep_all_seams_without_thousands_of_canvas_objects(self):
        app = self.artwork()
        app.bleed_var.set("10")
        app.overlap_var.set("5")
        app.height_var.set("2489.2")
        app.overlap_marks_var.set(True)
        app.widths_var.set(" ".join(["10"] * 999))
        cv = app.preview_canvas
        for background in (app._bg_preview_im, None):
            with self.subTest(loading=background is None):
                app._bg_preview_im = background
                app._update_preview(interactive=True)
                self.assertEqual(len(app._preview_edge_targets), 998)
                self.assertLess(len(cv.find_all()), 30)
                self.assertEqual(len(cv.find_withtag("overlap_mark")), 2)
                self.assertTrue(cv.find_withtag("seam_guides"))
        app.overlap_marks_var.set(False)
        self.assertFalse(cv.find_withtag("overlap_mark"))
        app.widths_var.set("50 50")
        self.assertFalse(cv.find_withtag("seam_guides"))
        self.assertEqual(len(cv.find_withtag("seam")), 1)

    def test_batched_seams_track_zoom_and_pan_and_drag_only_the_chosen_pair(self):
        app = self.artwork()
        app.height_var.set("100")
        app.widths_var.set(" ".join(["10"] * 999))
        app._preview_zoom = 8
        app._preview_pan = [20, 0]
        app._update_preview(interactive=True)
        cv = app.preview_canvas
        self.assertLess(len(cv.find_all()), 30)
        view = app._preview_view
        x = view["x0"] + 5000 * view["scale"]
        point = SimpleNamespace(x=round(x), y=224)
        app._preview_motion(point)
        self.assertEqual(app._hover_seam, 499)
        self.assertAlmostEqual(cv.coords("active_seam")[0], x)
        app._preview_left_press(point)
        app._preview_left_drag(SimpleNamespace(x=point.x + 1, y=224))
        app.update_idletasks()
        self.assertAlmostEqual(cv.coords("active_seam")[0], x + 1)
        app._preview_left_release()
        widths = app._validate_profile_for_export(app._profiles[app._active_iid]).widths_mm
        self.assertAlmostEqual(widths[499], 10 + 1 / view["scale"])
        self.assertAlmostEqual(widths[500], 10 - 1 / view["scale"])
        self.assertEqual(widths[:499] + widths[501:], [10] * 997)
        self.assertFalse(cv.find_withtag("active_seam"))

    def test_wheel_coalesces_and_keeps_the_artwork_under_the_pointer(self):
        app = self.artwork()
        event = SimpleNamespace(x=224, y=170, delta=120)
        point = app._preview_screen_to_mm(event.x, event.y)
        source = app._bg_preview_im
        with patch.object(source, "resize", wraps=source.resize) as resize:
            for _ in range(6):
                app._preview_mousewheel(event)
            app.update_idletasks()
            resize.assert_called_once()
            self.assertAlmostEqual(app._preview_zoom, 1.12**6)
            for mm, actual in zip(point, app._preview_screen_to_mm(event.x, event.y)):
                self.assertAlmostEqual(actual, mm)
            # Run the scheduled final frame without assuming timer precision.
            app.after_cancel(app._preview_settle_after_id)
            app._settle_preview()
            self.assertEqual(resize.call_count, 2)
            self.assertEqual(resize.call_args.kwargs["resample"], Image.Resampling.BILINEAR)
            self.assertIsNone(app._preview_settle_after_id)

    def test_wheel_tracks_fractional_deltas_and_fit_supersedes_pending_frames(self):
        app = self.artwork()
        for delta in (0, 30, 60, 30):
            app._preview_mousewheel(SimpleNamespace(x=120, y=210, delta=delta))
        self.assertAlmostEqual(app._preview_zoom, 1.12)
        app.update_idletasks()
        app._preview_zoom_by(1.2)
        app._preview_fit()
        self.assertIsNone(app._preview_settle_after_id)
        self.assertIsNone(app._preview_frame_after_id)
        self.assertEqual(app._preview_pan, [0, 0])
        self.assertEqual(app._preview_view["scale"], 6.0)
        self.assertEqual(app._zoom_label.get(), "100%")

    def test_pan_and_seam_drag_keep_last_state_without_rerasterizing(self):
        app = self.artwork()
        motion = SimpleNamespace(x=324, y=200)
        with (
            patch.object(app, "_render_preview_canvas", wraps=app._render_preview_canvas) as render,
            patch.object(app._bg_preview_im, "resize", wraps=app._bg_preview_im.resize) as resize,
        ):
            app._preview_pan_start(motion)
            for i in range(1, 8):
                app._preview_pan_move(SimpleNamespace(x=324 + i, y=200))
            app._preview_pan_release(SimpleNamespace(x=344, y=200))
            app.update_idletasks()
            self.assertEqual(app._preview_pan, [20, 0])
            render.assert_called_once()
            render.reset_mock()
            app._preview_left_press(SimpleNamespace(x=344, y=200))
            for i in range(1, 11):
                app._preview_left_drag(SimpleNamespace(x=344 + 6 * i, y=200))
            self.assertEqual(app._profiles[app._active_iid].panel_widths, "60 40")
            app._preview_left_release()
            app.update_idletasks()
            render.assert_called_once()
            resize.assert_not_called()
            self.assertEqual(app._preview_edge_targets[0]["x_mm"], 60)

    def test_resize_reuses_unchanged_tile_and_closing_cancels_pending_redraws(self):
        app = self.artwork()
        source = app._bg_preview_im
        with patch.object(source, "resize", wraps=source.resize) as resize:
            app.preview_canvas.winfo_height.return_value = 460
            app._queue_preview_frame()
            app.update_idletasks()
            resize.assert_not_called()
            self.assertEqual(app._preview_view["y0"], 50)
            for width in range(610, 645):
                app.preview_canvas.winfo_width.return_value = width
                app._queue_preview_frame()
            app.update_idletasks()
            resize.assert_called_once()
            self.assertEqual(app._bg_preview_tk.width(), 596)
        self.assertIsNotNone(app._preview_settle_after_id)
        app._preview_zoom_by(1.2)
        self.assertIsNotNone(app._preview_frame_after_id)
        self.close(app, clean=False)
        self.assertIsNone(app._preview_frame_after_id)
        self.assertIsNone(app._preview_settle_after_id)

    def test_profile_load_renders_only_the_complete_layout(self):
        app = self.artwork()
        with patch.object(app, "_render_preview_canvas", wraps=app._render_preview_canvas) as render:
            app._load_profile_into_settings(app._active_iid, refresh_image=False)
            app.update_idletasks()
            render.assert_called_once()
