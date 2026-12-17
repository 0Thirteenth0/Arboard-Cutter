"""Regressions for keyboard export, live preview, and compact studio controls."""

import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core.units import pt_to_mm
from tests.test_queue_safety import QueueWindowTestCase


class StudioInteractionTests(QueueWindowTestCase):
    def studio(self, *, rows=1, geometry="1150x820"):
        app = self.window()
        app.geometry(geometry)
        app.deiconify()
        for index in range(rows):
            self.insert(app, f"Poster{index}")
        app.on_tree_select()
        app.update()
        return app

    def test_ctrl_enter_in_panel_count_exports_the_custom_pdf_widths(self):
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger"))
        app = self.studio()
        app.widths_var.set("30 70")
        app.export_mode_var.set("PDF Preserve")
        spin = app.panel_count_spin
        spin.focus_force()
        app.update()
        spin.event_generate("<Control-Return>")
        deadline = time.monotonic() + 10
        while app._export_running and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        self.assertFalse(app._export_running)
        self.assertEqual(app.widths_var.get(), "30 70")
        files = sorted((self.root / "output").glob("*.pdf"))
        self.assertEqual(len(files), 2, app.status_var.get())
        for path, expected in zip(files, [30, 70], strict=True):
            with gui.fitz.open(path) as doc:
                self.assertAlmostEqual(pt_to_mm(doc[0].rect.width), expected, places=4)

    def test_unapplied_count_blocks_shortcut_while_plain_enter_still_sets_widths(self):
        app = self.studio()
        app.widths_var.set("30 70")
        spin = app.panel_count_spin
        spin.focus_force()
        app.update()
        with patch.object(app.start_export_button, "invoke") as start, patch.object(gui.messagebox, "showerror") as error:
            for text in ("0", "bad", "4"):
                app.panel_count_var.set(text)
                spin.event_generate("<Control-Return>")
                self.assertEqual(app.widths_var.get(), "30 70")
            self.assertEqual(error.call_count, 3)
            start.assert_not_called()
            spin.event_generate("<Return>")
            self.assertEqual(app.widths_var.get(), "25 25 25 25")

    def test_zoom_during_drag_keeps_seam_under_cursor_even_before_repaint(self):
        app = self.studio()
        app.widths_var.set("50 50")
        view = app._preview_view
        x = view["x0"] + 50 * view["scale"]
        y = view["y0"] + 15 * view["scale"]
        app._preview_left_press(SimpleNamespace(x=x, y=y))
        app._preview_left_drag(SimpleNamespace(x=x + 75, y=y))
        initial = gui.parse_widths_list(app.widths_var.get())[0]
        app._preview_mousewheel(SimpleNamespace(x=x + 75, y=y, delta=360))
        app._preview_left_drag(SimpleNamespace(x=x + 76, y=y))
        app._preview_left_release()
        widths = gui.parse_widths_list(app._profiles[app._active_iid].panel_widths)
        self.assertGreater(widths[0], initial)
        self.assertAlmostEqual(sum(widths), 100)
        self.assertAlmostEqual(app.preview_canvas.coords("seam")[0], x + 76)

    def test_fit_and_resize_end_active_drag(self):
        app = self.studio()
        for change in (app._preview_fit, lambda: app.preview_canvas.event_generate("<Configure>")):
            app.widths_var.set("50 50")
            view = app._preview_view
            x = view["x0"] + 50 * view["scale"]
            y = view["y0"] + 15 * view["scale"]
            self.assertEqual(app._preview_left_press(SimpleNamespace(x=x, y=y)), "break")
            change()
            app._preview_left_drag(SimpleNamespace(x=x + 40, y=y))
            self.assertIsNone(app._preview_edge_drag)
            self.assertEqual(app.widths_var.get(), "50 50")

    def test_small_visible_stretch_shows_both_scales_and_requires_confirmation(self):
        app = self.studio(geometry="760x520")
        app._src_w_mm, app._src_h_mm = 100, 60
        app.height_var.set("60.5")
        self.assertIn("X 100.0% / Y 100.8%", app._summary.get())
        with patch.object(gui.messagebox, "askyesno", return_value=False) as confirm:
            app.on_start()
        self.assertEqual(confirm.call_args.args[0], "Non-uniform artwork stretch")
        self.assertIn("X 100.0% / Y 100.8%", confirm.call_args.args[1])
        self.assertFalse(app._export_running)
        self.assertFalse(gui.artwork_scale([100], 60.00001, 0, 100, 60)[2])

    def test_invalid_tiny_dimensions_clear_preview_and_block_export(self):
        app = self.studio()
        app._src_w_mm, app._src_h_mm = 100, 60
        for field in (app.height_var, app.widths_var):
            original = field.get()
            with patch.object(app, "report_callback_exception") as error:
                field.set("1e-323")
                self.assertIsNone(app._preview_view)
                self.assertIn("Invalid", app._summary.get())
                with self.assertRaisesRegex(ValueError, "finite"):
                    app._validate_profile_for_export(app._profiles[app._active_iid])
                error.assert_not_called()
                field.set(original)
        with self.assertRaises(ValueError):
            gui.artwork_scale([100], 1e-300, 0, 100, 1e300)

    def test_zoom_in_a_margin_keeps_art_visible_and_other_rows_open_fitted(self):
        app = self.studio(rows=2)
        app._bg_preview_im = Image.new("RGB", (100, 600), "navy")
        app.height_var.set("600")
        canvas = app.preview_canvas
        for _ in range(8):
            app._preview_mousewheel(SimpleNamespace(x=10, y=200, delta=120))
            app.update_idletasks()
        self.assertTrue(any(canvas.type(item) == "image" for item in canvas.find_all()))
        view = app._preview_view
        self.assertLess(view["x0"], canvas.winfo_width())
        self.assertGreater(view["x0"] + 100 * view["scale"], 0)
        app.files_tree.selection_set(app.files_tree.get_children()[0])
        app.update()
        self.assertEqual(app._preview_zoom, 1.0)
        self.assertEqual(app._preview_pan, [0, 0])

    def test_short_high_dpi_work_area_keeps_preview_and_queue_usable(self):
        tk_init = tk.Tk.__init__

        def scaled(root, *args, **kwargs):
            tk_init(root, *args, **kwargs)
            # Tk shares display scaling with subsequent windows on Windows.
            previous = root.tk.call("tk", "scaling")
            self.addCleanup(root.tk.call, "tk", "scaling", previous)
            root.tk.call("tk", "scaling", 2 * 4 / 3)

        with (
            patch.object(tk.Tk, "__init__", scaled),
            patch.object(gui, "work_areas", return_value=[(0, 0, 1366, 684)]),
        ):
            app = self.studio(geometry="760x520")
        self.assertFalse(app._drawer.winfo_ismapped())
        self.assertGreater(app._preview_view["scale"] * 60, 90)
        app._toggle_drawer()
        app.update()
        self.assertTrue(app.files_tree.winfo_ismapped())
        self.assertGreater(app._preview_view["scale"] * 60, 60)
        _, y, _, h = app.files_tree.bbox(app._active_iid)
        self.assertLessEqual(y + h, app.files_tree.winfo_height())
        app._toggle_drawer()
        app.update()
        self.assertTrue(app._preview_tools.winfo_ismapped())
        self.assertTrue(app._preview_summary.winfo_ismapped())

    def test_rename_tracks_scrolled_row_and_commits_when_it_leaves_the_queue(self):
        app = self.studio(rows=10)
        tree = app.files_tree
        tree.yview_moveto(0)
        app.update()
        iid = tree.get_children()[1]
        app._begin_name_edit(iid)
        editor = app._name_editor.editor
        editor.delete(0, "end")
        editor.insert(0, "New title")
        tree.yview_scroll(1, "units")
        app.update()
        self.assertEqual(tree.identify_row(editor.winfo_y() + 5), iid)
        tree.yview_scroll(1, "units")
        app.update()
        self.assertFalse(editor.winfo_exists())
        self.assertEqual(app._profiles[iid].file_name, "New title")
        self.assertEqual(app._profiles[tree.get_children()[2]].file_name, "Poster2")

    def test_save_uses_pending_rename_even_if_dialog_does_not_move_focus(self):
        app = self.studio()
        app._begin_name_edit(app._active_iid)
        editor = app._name_editor.editor
        editor.delete(0, "end")
        editor.insert(0, "Updated")
        job = self.root / "test.artboard-job"
        with patch.object(gui.filedialog, "asksaveasfilename", return_value=str(job)):
            app.on_save_job()
        self.assertEqual(gui.load_job(job)[0].file_name, "Updated")

    def test_invalid_rename_remains_visible_for_correction(self):
        app = self.studio()
        app._begin_name_edit(app._active_iid)
        editor = app._name_editor.editor
        editor.delete(0, "end")
        with patch.object(gui.messagebox, "showerror") as warning:
            app._show_drawer(None)
        app.update()
        warning.assert_called_once()
        self.assertTrue(editor.winfo_ismapped())
        editor.insert(0, "Corrected")
        app._show_drawer(None)
        self.assertIsNone(app._name_editor)
        self.assertEqual(app._profiles[app._active_iid].file_name, "Corrected")

    def test_shrinking_queue_keeps_recently_visible_keyboard_target_in_view(self):
        app = self.studio(rows=3, geometry="1300x900")
        tree = app.files_tree
        active = app._active_iid
        tree.see(active)
        app.update()
        self.assertTrue(tree.bbox(active))
        app.geometry("760x520")
        app.update()
        self.assertTrue(tree.bbox(active))
        tree.yview_moveto(0)
        app.update()
        self.assertFalse(tree.bbox(active))
        app._toggle_focused_row()
        app.update()
        self.assertTrue(tree.bbox(active))
        self.assertFalse(app._profiles[active].selected)

    def test_shrinking_queue_does_not_undo_manual_scrolling(self):
        app = self.studio(rows=10, geometry="1300x900")
        tree = app.files_tree
        tree.yview_moveto(0)
        app.update()
        self.assertFalse(tree.bbox(app._active_iid))
        app.geometry("760x520")
        app.update()
        self.assertTrue(tree.bbox(tree.get_children()[0]))
        self.assertFalse(tree.bbox(app._active_iid))

    @patch("artboard_cutter_gui_advanced.client_animation_enabled", return_value=False)
    def test_fractional_wheel_events_match_one_complete_notch(self, _effects):
        app = self.studio(geometry="760x520")
        app.icc_mode_var.set("Convert")
        app.update()
        canvas = app._side_scroll_canvas
        for count in (1, 4, 30, 40, 60, 120):
            canvas.yview_moveto(0)
            for _ in range(count):
                app._on_side_mousewheel(SimpleNamespace(delta=-120 // count))
            self.assertEqual(canvas.canvasy(0), round(48 * app._ui_scale))

    def test_cached_dropdown_uses_current_theme(self):
        app = self.studio()
        combo = app.format_combo
        popup = app.tk.call("ttk::combobox::PopdownWindow", str(combo))
        for theme in ("Professional Dark", "High Contrast", "Soft Blue"):
            app.theme_var.set(theme)
            for option, color in (("-background", "input_bg"), ("-selectforeground", "selection_fg")):
                self.assertEqual(app.tk.call(f"{popup}.f.l", "cget", option), app._theme_tokens[color])
