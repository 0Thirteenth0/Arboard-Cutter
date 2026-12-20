"""Regressions involving preview gestures and asynchronous queue operations."""

from types import SimpleNamespace
from unittest.mock import patch

import artboard_cutter_gui_advanced as gui
from tests.helpers import make_grid_pdf
from tests.test_queue_safety import QueueWindowTestCase


class GuiReviewTests(QueueWindowTestCase):
    @staticmethod
    def poll(app):
        app.after_cancel(app._poll_after_id)
        app._poll_export_events()

    def start_drag(self):
        app = self.window()
        self.enterContext(patch.object(app.preview_canvas, "winfo_width", return_value=648))
        self.enterContext(patch.object(app.preview_canvas, "winfo_height", return_value=648))
        first = self.insert(app, "first")
        app.on_tree_select()
        app.widths_var.set("50 50")
        self.assertEqual(app._preview_left_press(SimpleNamespace(x=324, y=324)), "break")
        return app, first

    def test_import_finishing_during_drag_cannot_change_new_selection(self):
        app, first = self.start_drag()
        second = self.root / "other.pdf"
        make_grid_pdf(second, 300, 60)
        profiles = gui.core_create_artwork_profiles(second)
        app._export_events.put(("import_ready", app._import_generation, str(second), profiles, None, {}))
        self.poll(app)
        app.update()
        self.assertIs(app._profiles[app._active_iid], profiles[0])
        app._preview_left_drag(SimpleNamespace(x=344, y=324))
        app._preview_left_release()
        self.assertEqual(float(profiles[0].panel_widths), profiles[0].original_width_mm)
        self.assertEqual(app.widths_entry.get(), "300")
        self.assertEqual(app._profiles[first].panel_widths, "50 50")
        self.assertIsNone(app._preview_edge_drag)

    def test_drag_updates_repeatedly_but_stops_after_another_layout_edit(self):
        app, first = self.start_drag()
        app._preview_left_drag(SimpleNamespace(x=384, y=324))
        app._preview_left_drag(SimpleNamespace(x=444, y=324))
        self.assertEqual(app._profiles[first].panel_widths, "70 30")
        app.widths_var.set("30 40 30")
        app._preview_left_drag(SimpleNamespace(x=344, y=324))
        app._preview_left_release()
        self.assertEqual(app._profiles[first].panel_widths, "30 40 30")

    def test_overflowing_total_rejected_by_preview_and_export(self):
        app = self.window()
        row = self.insert(app, "overflow")
        app.on_tree_select()
        with patch.object(app, "report_callback_exception") as callback_error:
            for widths, height, bleed in (("1e308 1e308", "1", "0"), ("1", "1e308", "6e307")):
                with self.subTest(widths=widths, bleed=bleed):
                    app.widths_var.set(widths)
                    app.height_var.set(height)
                    app.bleed_var.set(bleed)
                    callback_error.assert_not_called()
                    self.assertIn("Invalid", app.preview_var.get())
                    self.assertIsNone(app._preview_view)
                    with self.assertRaisesRegex(ValueError, "finite"):
                        app._validate_profile_for_export(app._profiles[row])

    def test_failed_preview_event_does_not_strand_export_completion(self):
        app = self.window()
        self.insert(app, "valid")
        app._set_export_busy(True)
        app._preview_request = ("row", "test.pdf", 0)
        app._export_events.put(("preview_ready", app._preview_request, None, None))
        app._export_events.put(("done", 1, 0, self.root))
        with (
            patch.object(app, "_update_preview", side_effect=ValueError("preview failed")),
            self.assertLogs("artboard_cutter.gui", level="ERROR"),
        ):
            self.poll(app)
        self.assertFalse(app._export_running)
        self.assertIn("Done", app.status_var.get())
        self.assertIsNotNone(app._poll_after_id)
        self.assertTrue(app._export_events.empty())

    def test_close_after_export_does_not_rearm_event_timer(self):
        app = self.window()
        app._set_export_busy(True)
        app._close_after_export = True
        app._export_events.put(("cancelled", 0, 0, self.root))
        self.windows.remove(app)
        self.poll(app)
        self.assertIsNone(app._poll_after_id)

    def test_failed_initial_recovery_save_does_not_start_export(self):
        app = self.window()
        row = self.insert(app, "poster")
        app._write_recovery_session()
        previous = app._recovery_path.read_bytes()
        app.outdir_var.set(str(self.root / "next"))
        with (
            patch.object(gui, "save_job", side_effect=PermissionError("locked")),
            patch.object(gui.messagebox, "showerror") as dialog,
            patch.object(gui, "process_file") as export,
            self.assertLogs("artboard_cutter.gui", level="WARNING"),
        ):
            app.on_start()
            if app._export_thread:
                app._export_thread.join(5)
        export.assert_not_called()
        dialog.assert_called_once()
        self.assertIn("locked", dialog.call_args.args[1])
        self.assertFalse(app._export_running)
        self.assertEqual(app._profiles[row].output_status, "Ready")
        self.assertEqual(app._recovery_path.read_bytes(), previous)

    def test_invalid_unchecked_row_cannot_silently_disable_recovery(self):
        app = self.window()
        self.insert(app, "poster")
        inactive = self.insert(app, "draft", selected=False)
        app._profiles[inactive].panel_widths = "1 " * 1000
        with (
            patch.object(gui.messagebox, "showerror") as dialog,
            patch.object(gui, "process_file") as export,
            self.assertLogs("artboard_cutter.gui", level="WARNING"),
        ):
            app.on_start()
            if app._export_thread:
                app._export_thread.join(5)
        export.assert_not_called()
        dialog.assert_called_once()
        self.assertIn("999", dialog.call_args.args[1])
        self.assertFalse(app._export_running)

    def illustrator_group(self):
        app = self.window()
        source = str(self.root / "panels.ai")
        rows = [
            gui.ArtworkProfile(source, output_name=str(i), source_page_index=i, source_page_count=2)
            for i in range(2)
        ]
        last = app._insert_imported_profiles(source, rows, None, {})
        return app, app.files_tree.parent(last), rows

    @staticmethod
    def pending_names(app, group, names):
        with patch.object(gui, "get_illustrator_artboard_names", return_value=names):
            app._apply_illustrator_names_to_group(group)
            _, finish = app._export_events.get(timeout=5)
        return finish

    def test_manual_rename_wins_when_illustrator_result_arrives_late(self):
        app, group, rows = self.illustrator_group()
        finish = self.pending_names(app, group, ["Manual", "second"])
        with patch.object(app.files_tree, "bbox", return_value=(0, 0, 100, 32)):
            app._begin_name_edit(app._child_profile_iids(group)[1])
        editor = next(w for w in app.files_tree.winfo_children() if isinstance(w, gui.ttk.Entry))
        editor.delete(0, "end")
        editor.insert(0, "manual")
        editor.event_generate("<FocusOut>")
        self.assertEqual(rows[1].output_name, "manual")
        finish()
        self.assertEqual([p.output_name for p in rows], ["Manual2", "manual"])
        self.assertEqual(app.files_tree.set(group, "actions"), "Get Names")

    def test_newer_lookup_supersedes_older_illustrator_results(self):
        app, group, rows = self.illustrator_group()
        first = self.pending_names(app, group, ["old1", "old2"])
        second = self.pending_names(app, group, ["new1", "new2"])
        second()
        first()
        self.assertEqual([p.output_name for p in rows], ["new1", "new2"])

    def test_batch_warning_precedes_repeated_page_warnings_and_is_logged(self):
        app = self.window()
        profile = gui.ArtworkProfile(
            str(self.source), output_name="wall", panel_widths="6000", height_mm="60", export_mode="PDF Preserve",
        )
        values = app._validate_profile_for_export(profile)
        jobs = [gui.PendingExportJob(str(i), self.source, f"wall{i}", 0, values) for i in range(8)]
        with (
            patch("src.artboard_cutter_core.preflight.shutil.disk_usage") as space,
            patch.object(gui.messagebox, "askyesno", return_value=True) as confirm,
        ):
            space.return_value.free = 3 * self.source.stat().st_size
            app._preflight_output_plan(self.root, jobs)
        message = confirm.call_args.args[1]
        self.assertIn("Combined batch", message)
        self.assertEqual(message.count("5,080"), 1)
        self.assertLess(message.index("Combined batch"), message.index("5,080"))
        self.assertIn("Combined batch", app.log.get("1.0", "end"))

    def test_preflight_indicates_truncation_and_logs_all_warnings(self):
        app = self.window()
        profile = gui.ArtworkProfile(str(self.source), panel_widths="100", height_mm="60")
        job = gui.PendingExportJob("1", self.source, "wall", 0, app._validate_profile_for_export(profile))
        with (
            patch.object(gui, "estimate_export_job") as estimate,
            patch.object(gui.messagebox, "askyesno", return_value=True) as confirm,
        ):
            estimate.return_value.estimated_disk_bytes = 1
            estimate.return_value.free_disk_bytes = None
            estimate.return_value.warnings = tuple(f"Notice {i}" for i in range(11))
            estimate.return_value.summary_lines.return_value = estimate.return_value.warnings
            app._preflight_output_plan(self.root, [job])
        self.assertIn("3 more", confirm.call_args.args[1])
        self.assertIn("Notice 10", app.log.get("1.0", "end"))

    def test_clear_and_removing_last_row_reset_preview_and_ignore_late_image(self):
        for clear in (True, False):
            with self.subTest(clear=clear):
                app, first = self.start_drag()
                app._src_w_mm, app._src_h_mm, app._src_ar = 300, 60, 5
                request = app._preview_request = (first, str(self.source), 0)
                if clear:
                    app.on_clear()
                else:
                    app._remove_iid(first)
                app._export_events.put(("preview_ready", request, object(), None))
                self.poll(app)
                app._update_preview()
                self.assertEqual(app.preview_var.get(), "Target: -")
                self.assertIsNone(app._preview_edge_drag)
                self.assertIsNone(app._preview_view)
                self.assertFalse(app._preview_edge_targets)
                self.assertIsNone(app._bg_preview_im)
                self.assertIsNone(app._src_w_mm)
                self.assertIsNone(app._src_h_mm)
                self.assertIsNone(app._src_ar)
                self.close(app)
