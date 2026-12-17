"""Error handling at GUI, worker and filesystem boundaries."""

import logging
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import DEFAULT, patch

import artboard_cutter_gui_advanced as gui
from tests.test_queue_safety import QueueWindowTestCase


class GuiFailureTests(QueueWindowTestCase):
    def poll(self, app):
        app.after_cancel(app._poll_after_id)
        app._poll_export_events()

    def test_import_without_exception_text_still_creates_a_failed_row(self):
        app = self.window()
        with (
            patch.object(gui, "core_create_artwork_profiles", side_effect=MemoryError()),
            self.assertLogs("artboard_cutter.gui", level="ERROR") as logged,
        ):
            app._add_file_item(str(self.source))
            event = app._export_events.get(timeout=5)
        self.assertIn("MemoryError", logged.output[0])
        app._export_events.put(event)
        self.poll(app)
        self.assertFalse(app._pending_import_paths)
        self.assertEqual([p.output_status for p in app._profiles.values()], ["Probe failed"])
        self.assertIn("MemoryError", app.log.get("1.0", "end"))

    def test_failed_export_reports_reason_and_processes_next_job(self):
        app = self.window()
        first = self.insert(app, "first")
        second = self.insert(app, "second")
        # The reader exception crosses both the core export and worker boundaries.
        with (
            patch(
                "src.artboard_cutter_core.export.open_pdf_robust",
                wraps=gui.open_pdf_robust, side_effect=[MemoryError(), DEFAULT],
            ),
            patch("src.artboard_cutter_core.export.get_logger", return_value=logging.getLogger("artboard_cutter.gui")),
            self.assertLogs("artboard_cutter.gui", level="ERROR"),
        ):
            app.on_start()
            app._export_thread.join(10)
            self.poll(app)
        self.assertFalse(app._export_running)
        self.assertEqual(app._profiles[first].output_status, "Error")
        self.assertEqual(app._profiles[second].output_status, "Done")
        self.assertFalse((self.root / "output" / "first_1.pdf").exists())
        self.assertTrue((self.root / "output" / "second_1.pdf").is_file())
        self.assertIn("MemoryError", app.log.get("1.0", "end"))

    def test_failed_queue_deletion_keeps_source_and_selection(self):
        app = self.window()
        iid = self.insert(app, "selected")
        app._active_iid = iid
        with (
            patch.object(app.files_tree, "delete", side_effect=tk.TclError("row unavailable")),
            self.assertRaises(tk.TclError),
        ):
            app._remove_iid(iid)
        self.assertEqual(app._active_iid, iid)
        self.assertTrue(app.files_tree.exists(iid))
        self.assertEqual(app._profiles[iid].file_path, str(self.source))

    def test_locked_recovery_file_warns_before_close_and_can_be_recovered(self):
        app = self.window()
        self.insert(app, "poster")
        app._write_recovery_session()
        path = app._recovery_path
        unlink = Path.unlink

        def locked(target, *args, **kwargs):
            if target == path:
                raise PermissionError("sharing violation")
            unlink(target, *args, **kwargs)

        with (
            patch.object(Path, "unlink", locked),
            patch.object(gui.messagebox, "showwarning") as warning,
            self.assertLogs("artboard_cutter.gui", level="WARNING"),
        ):
            self.close(app)
        self.assertTrue(path.exists())
        self.assertTrue(warning.called)
        self.assertIn(path.name, warning.call_args.args[1])
        restored = self.window()
        self.assertTrue(restored._offer_session_recovery())
        self.assertEqual(next(iter(restored._profiles.values())).file_name, "poster")

    def test_invalid_numeric_fields_do_not_display_a_zero_bleed_preview(self):
        app = self.window()
        app.widths_var.set("100 100")
        app.height_var.set("80")
        for field in (app.bleed_var, app.overlap_var):
            with self.subTest(field=str(field)):
                field.set("bad input")
                self.assertIn("Invalid", app.preview_var.get())
                self.assertIsNone(app._preview_view)
                field.set("0")
                self.assertIn("200 x 80", app.preview_var.get())

    def test_failed_redraw_clears_stale_drag_targets_and_shows_an_error(self):
        app = self.window()
        app.widths_var.set("100 100")
        app.height_var.set("80")
        app._preview_edge_targets = [{"edge_index": 0, "x_mm": 100}]
        with (
            patch.object(app, "_render_preview_canvas", side_effect=tk.TclError("canvas failed")),
            self.assertLogs("artboard_cutter.gui", level="ERROR"),
        ):
            app._update_preview()
        self.assertEqual(app._preview_edge_targets, [])
        self.assertIsNone(app._preview_view)
        self.assertIn("canvas failed", app.preview_var.get())

    def test_failure_in_a_queued_callback_does_not_strand_later_events(self):
        app = self.window()

        def fail():
            raise LookupError()

        app._export_events.put(("call", fail))
        app._export_events.put(("status", "following event"))
        with self.assertLogs("artboard_cutter.gui", level="ERROR"):
            self.poll(app)
        self.assertEqual(app.status_var.get(), "following event")
        self.assertIsNotNone(app._poll_after_id)
        self.assertIn("LookupError", app.log.get("1.0", "end"))

    def test_unexpected_tk_exception_reaches_activity_log_and_preserves_traceback(self):
        app = self.window()

        def fail():
            raise RuntimeError("interaction failed")

        with self.assertLogs("artboard_cutter.gui", level="ERROR") as logged:
            app.after(0, fail)
            app.update()
        self.assertIn("interaction failed", app.log.get("1.0", "end"))
        self.assertIn("Traceback", logged.output[0])
        self.assertIn("interaction failed", logged.output[0])


if __name__ == "__main__":
    unittest.main()
