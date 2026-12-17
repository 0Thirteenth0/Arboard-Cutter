from types import SimpleNamespace

from tests.test_queue_safety import QueueWindowTestCase


class StudioLayoutTests(QueueWindowTestCase):
    def test_compact_queue_keeps_checkboxes_and_actions_on_the_correct_columns(self):
        app = self.window()
        app.geometry("760x520")
        app.deiconify()
        iid = self.insert(app, "Poster")
        app.update()
        tree = app.files_tree
        self.assertEqual(tree.xview(), (0.0, 1.0))
        self.assertEqual(tuple(tree.cget("displaycolumns")), ("select", "status", "actions"))
        for col in ("select", "status", "actions"):
            x, y, width, height = tree.bbox(iid, col)
            self.assertLess(x + width // 2, tree.winfo_width())
            self.assertLessEqual(y + height, tree.winfo_height())
            # Exercise the real hit test without the OS double-click timer.
            event = SimpleNamespace(x=x + width // 2, y=y + height // 2)
            self.assertEqual(tree.identify_row(event.y), iid)
            self.assertEqual(tree.column(tree.identify_column(event.x), "id"), col)
            self.assertEqual(
                tree.identify_region(event.x, event.y), "cell",
                (col, tree.bbox(iid, col), tree.winfo_geometry(), app.tk.call("tk", "scaling")),
            )
            app.on_tree_click(event)
            if col != "actions":
                self.assertFalse(app._profiles[iid].selected)
        self.assertNotIn(iid, app._profiles)

    def test_canvas_and_export_bar_are_usable_at_minimum_and_desktop_sizes(self):
        app = self.window()
        app.deiconify()
        for w, h in ((760, 520), (1280, 820)):
            with self.subTest(size=(w, h)):
                app.geometry(f"{w}x{h}")
                app.update()
                self.assertGreater(app.preview_canvas.winfo_width(), w * 0.46)
                self.assertGreater(app.preview_canvas.winfo_height(), h * 0.30)
                export = app.start_export_button
                top = export.winfo_rooty()
                self.assertGreater(top, app.preview_canvas.winfo_rooty() + app.preview_canvas.winfo_height())
                self.assertLessEqual(top + export.winfo_height(), app.winfo_rooty() + app.winfo_height())
                app._side_scroll_canvas.yview_moveto(1)
                app.update_idletasks()
                self.assertEqual(export.winfo_rooty(), top)
                for control in (app.widths_entry, app.add_panel_button, app.delete_preset_button):
                    self.assertGreater(control.winfo_width(), 15)
                    self.assertLessEqual(
                        control.winfo_rootx() + control.winfo_width(),
                        app.winfo_rootx() + app.winfo_width(),
                    )

    def test_queue_log_and_full_preview_keep_selection_and_status(self):
        app = self.window()
        app.deiconify()
        iid = self.insert(app, "Poster")
        app.on_tree_select()
        app.update()
        height = app.preview_canvas.winfo_height()
        self.assertIn("1 of 1", app.queue_summary.get())
        self.assertIn("Poster", app.artwork_title.get())
        labels = app.preview_canvas.find_withtag("panel_label")
        self.assertEqual(len(labels), 1)
        self.assertLessEqual(app.preview_canvas.bbox(labels[0])[3], app._preview_view["y0"])
        app._show_drawer("log")
        app.update_idletasks()
        self.assertTrue(app.log.winfo_ismapped())
        self.assertFalse(app.files_tree.winfo_ismapped())
        app._show_drawer(None)
        app.update_idletasks()
        self.assertGreater(app.preview_canvas.winfo_height(), height)
        app._show_drawer("queue")
        app.update_idletasks()
        self.assertEqual(app.files_tree.selection(), (iid,))
        app.files_tree.focus(iid)
        app._toggle_focused_row()
        self.assertIn("0 of 1", app.queue_summary.get())
        app._set_export_busy(True)
        app._toggle_focused_row()
        app.update_idletasks()
        self.assertFalse(app._profiles[iid].selected)
        self.assertTrue(app.cancel_export_button.winfo_ismapped())
        app._set_export_busy(False)
        app.on_clear()
        self.assertNotIn("Poster", app.artwork_title.get())

    def test_only_relevant_controls_appear_and_preferences_survive_mode_changes(self):
        app = self.window()
        app.deiconify()
        self.insert(app, "Color")
        app.on_tree_select()
        app.export_mode_var.set("Raster")
        app.icc_mode_var.set("Convert")
        app.icc_profile_var.set("test.icc")
        app.update_idletasks()
        self.assertTrue(app.icc_profile_entry.winfo_ismapped())
        app.export_mode_var.set("PDF Preserve")
        app.update_idletasks()
        self.assertFalse(app.dpi_entry.winfo_ismapped())
        self.assertFalse(app.icc_profile_entry.winfo_ismapped())
        app.export_mode_var.set("Raster")
        app.icc_mode_var.set("Off")
        app.update_idletasks()
        self.assertTrue(app.dpi_entry.winfo_ismapped())
        self.assertFalse(app.icc_profile_entry.winfo_ismapped())
        self.assertEqual(app.icc_profile_var.get(), "test.icc")
