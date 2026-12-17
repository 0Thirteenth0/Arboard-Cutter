"""Window restoration, navigation, scaling and animation safety."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.artboard_cutter_core.settings import AppSettings, load_settings, save_settings
from src.artboard_cutter_core.studio_window import window_placement
from src.artboard_cutter_core.themes import THEME_NAMES, get_theme
from tests.test_queue_safety import QueueWindowTestCase
from tests.test_themes import contrast_ratio


class WindowPlacementTests(unittest.TestCase):
    def test_geometry_stays_inside_the_available_desktop(self):
        areas = [(0, 0, 1920, 1032), (-1920, -60, 0, 980)]
        self.assertEqual(window_placement("1120x700+-1800+-40", areas, 1)[1], "1120x700+-1800+-40")
        self.assertEqual(window_placement("1200x700+4200+60", areas, 1)[1], "1200x700+351+144")
        self.assertEqual(window_placement("1200x700-20-30", areas, 1)[1], "1200x700+682+258")
        minimum, geometry = window_placement("6000x3000+0+0", areas, 2)
        self.assertEqual(minimum, (1520, 944))
        self.assertEqual(geometry, "1884x944+0+0")

    def test_export_action_text_is_legible_in_all_states(self):
        for name in THEME_NAMES:
            c = get_theme(name).colors
            for bg in ("primary_button_bg", "primary_button_hover"):
                self.assertGreaterEqual(contrast_ratio(c["primary_button_fg"], c[bg]), 4.5, name)


class StudioFinishTests(QueueWindowTestCase):
    def compact(self):
        app = self.window()
        app.geometry("760x520")
        app.deiconify()
        self.insert(app, "Panels")
        app.on_tree_select()
        app.icc_mode_var.set("Convert")
        app.update()
        return app

    def test_negative_monitor_offsets_survive_settings_round_trip(self):
        path = self.root / "settings.json"
        geometry = "1230x700+-1470+-45"
        save_settings(AppSettings(window_geometry=geometry), path)
        self.assertEqual(load_settings(path).window_geometry, geometry)

    @patch("artboard_cutter_gui_advanced.client_animation_enabled", return_value=False)
    def test_precision_wheel_scrolls_over_controls_without_editing_print_settings(self, _motion):
        app = self.compact()
        canvas = app._side_scroll_canvas
        for control in (app.panel_count_spin, app.format_combo, app.icc_mode_combo, canvas):
            with self.subTest(widget=control):
                canvas.yview_moveto(0)
                old = app.panel_count_var.get(), app.format_var.get(), app.icc_mode_var.get()
                for delta in (-30, 0, -30, -60):
                    control.event_generate("<MouseWheel>", delta=delta, x=4, y=4)
                self.assertAlmostEqual(canvas.canvasy(0), 48 * app._ui_scale, delta=2)
                self.assertEqual(old, (app.panel_count_var.get(), app.format_var.get(), app.icc_mode_var.get()))
                self.assertIsNone(app._side_scroll_after)

    @patch("artboard_cutter_gui_advanced.client_animation_enabled", return_value=True)
    def test_keyboard_and_scrollbar_take_over_from_motion(self, _motion):
        app = self.compact()
        canvas = app._side_scroll_canvas
        event = SimpleNamespace(delta=-120)
        app._on_side_mousewheel(event)
        self.assertIsNotNone(app._side_scroll_after)
        app._scrollbar_move("moveto", 1)
        self.assertIsNone(app._side_scroll_after)
        for control in (app.panel_count_spin, app.add_panel_button, app.icc_browse_button):
            control.event_generate("<FocusIn>")
            app.update_idletasks()
            top = control.winfo_rooty() - canvas.winfo_rooty()
            self.assertGreaterEqual(top, 0)
            self.assertLessEqual(top + control.winfo_height(), canvas.winfo_height())
        app.theme_var.set("High Contrast")
        app._on_side_mousewheel(SimpleNamespace(delta=120))
        self.assertIsNone(app._side_scroll_after)

    def test_window_resize_burst_applies_only_latest_and_closes_cleanly(self):
        app = self.compact()
        width, height = app._layout_size
        with patch.object(app._studio, "place", wraps=app._studio.place) as layout:
            for step in range(1, 25):
                app._queue_window_layout(SimpleNamespace(widget=app, width=width + step, height=height + step))
            layout.assert_not_called()
            app.after_cancel(app._layout_after)
            app._apply_window_layout()
            app.update_idletasks()
            layout.assert_called_once()
            self.assertEqual(app._studio.winfo_width(), width + 24)
            self.assertEqual(app._studio.winfo_height(), height + 24)
        app._queue_window_layout(SimpleNamespace(widget=app, width=width, height=height))
        self.assertIsNotNone(app._layout_after)
        self.close(app, clean=False)
        self.assertIsNone(app._layout_after)

    def test_busy_and_scrollbar_changes_do_not_shift_the_workspace(self):
        app = self.compact()

        def positions(button):
            return (app.preview_canvas.winfo_width(), app.preview_canvas.winfo_height(),
                    button.winfo_rootx(), button.winfo_rooty(), button.winfo_width(), button.winfo_height())

        expected = positions(app.start_export_button)
        app._set_export_busy(True)
        app.update()
        self.assertEqual(positions(app.cancel_export_button), expected)
        self.assertTrue(app.progress.winfo_ismapped())
        app._set_export_busy(False)
        app.export_mode_var.set("PDF Preserve")
        app.update()
        self.assertEqual(positions(app.start_export_button), expected)
        self.assertFalse(app.progress.winfo_ismapped())

    def test_marker_above_artwork_has_a_working_drag_target(self):
        app = self.compact()
        app.widths_var.set("50 50")
        view = app._preview_view
        marker = SimpleNamespace(x=view["x0"] + view["scale"] * 50, y=view["y0"] - 4)
        app._preview_motion(marker)
        self.assertEqual(app._hover_seam, 0)
        self.assertEqual(app._preview_left_press(marker), "break")
        app._preview_left_release()
        app._preview_leave()
        self.assertIsNone(app._hover_seam)
        self.assertEqual(app.preview_canvas.cget("cursor"), "")
