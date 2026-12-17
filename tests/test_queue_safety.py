"""Exercise queue actions and real recovery files in isolated GUI sessions."""

import os
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core.jobs import default_recovery_job_path, load_job, save_job
from src.artboard_cutter_core.profiles import ArtworkProfile
from tests.helpers import make_grid_pdf


class QueueWindowTestCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(gui.App, "_load_preview_image"))
        self.enterContext(patch.object(gui.messagebox, "showwarning"))
        self.enterContext(patch.object(gui.messagebox, "showerror", side_effect=AssertionError))
        self.enterContext(patch.object(gui.messagebox, "askyesno", return_value=True))
        self.source = self.root / "wall.pdf"
        make_grid_pdf(self.source, 100, 60)
        self.windows = []
        self.addCleanup(self.close_windows)

    def window(self, startup_job=None):
        try:
            # Each launch owns a Tcl interpreter. Avoid Tk borrowing the first
            # window's images and variables when both run in this test process.
            with patch.object(tk, "_default_root", None):
                app = gui.App(startup_job=startup_job)
        except tk.TclError as exc:
            if "init.tcl" not in str(exc) and "display" not in str(exc):
                raise
            self.skipTest(f"Tk unavailable: {exc}")
        app.withdraw()
        self.windows.append(app)
        # Tests dispatch startup and recovery explicitly, without timer races.
        for attr in ("_recovery_offer_after_id", "_startup_job_after_id"):
            if callback := getattr(app, attr):
                app.after_cancel(callback)
                setattr(app, attr, None)
        app.outdir_var.set(str(self.root / "output"))
        return app

    def close_windows(self):
        for app in self.windows:
            app.destroy()

    def close(self, app, *, clean=True):
        self.windows.remove(app)
        if clean:
            app._close_cleanly()
        else:
            app.destroy()

    def insert(self, app, name, *, selected=True):
        profile = ArtworkProfile(
            str(self.source), output_name=name, panel_widths="100", height_mm="60", selected=selected,
        )
        return app._insert_imported_profiles(str(self.source), [profile], None, {})


class QueueSafetyTests(QueueWindowTestCase):
    def test_recovery_includes_unstarted_batch_jobs_but_excludes_completed_and_unrelated_rows(self):
        app = self.window()
        for name in ("first", "second", "third", "other"):
            self.insert(app, name, selected=name != "other")
        processing = threading.Event()
        release = threading.Event()

        def export(path, **kwargs):
            if kwargs["output_name"] == "second":
                processing.set()
                release.wait(10)

        with patch.object(gui, "process_file", side_effect=export):
            app.on_start()
            try:
                self.assertTrue(processing.wait(5))
                self.assertTrue(app._recovery_path.exists(), "batch must be saved before export begins")
                self.assertEqual(
                    [p.output_status for p in load_job(app._recovery_path)],
                    ["Pending", "Pending", "Pending", "Ready"],
                )
                app.after_cancel(app._poll_after_id)
                app._poll_export_events()
                app._recovery_writer.flush()
                self.assertEqual(
                    [p.output_status for p in load_job(app._recovery_path)],
                    ["Done", "Processing", "Pending", "Ready"],
                )
            finally:
                release.set()
                app._export_thread.join(5)
        self.close(app, clean=False)
        restored = self.window()
        restored._offer_session_recovery()
        with patch.object(restored, "on_start"):
            restored.on_retry_failed()
        self.assertEqual([p.output_name for p in restored._profiles.values() if p.selected], ["second", "third"])

    def test_legacy_processing_snapshot_recovers_selected_ready_jobs_only(self):
        rows = [
            ArtworkProfile(str(self.source), output_name=str(i), selected=i != 3, output_status=status)
            for i, status in enumerate(("Done", "Processing", "Ready", "Ready"))
        ]
        save_job(default_recovery_job_path(), rows)
        app = self.window()
        app._offer_session_recovery()
        with patch.object(app, "on_start"):
            app.on_retry_failed()
        self.assertEqual([p.output_name for p in app._profiles.values() if p.selected], ["1", "2"])

    def test_concurrent_windows_cannot_recover_or_erase_each_others_queue(self):
        for reverse in (False, True):
            with self.subTest(close_second_first=reverse):
                one = self.window()
                self.insert(one, "one")
                one._write_recovery_session()
                two = self.window()
                two._offer_session_recovery()
                self.assertFalse(two._profiles)
                self.insert(two, "two")
                two._write_recovery_session()
                self.assertNotEqual(one._recovery_path, two._recovery_path)
                first, remaining = (two, one) if reverse else (one, two)
                self.close(first)
                self.assertFalse(first._recovery_path.exists())
                self.assertEqual(load_job(remaining._recovery_path)[0].output_name, "one" if reverse else "two")
                self.close(remaining)
                self.assertFalse(remaining._recovery_path.exists())

    def test_startup_job_can_defer_recovery_without_overwriting_it(self):
        recovery = default_recovery_job_path()
        job = self.root / "new.artboard-job"
        save_job(recovery, [ArtworkProfile(str(self.source), output_name="interrupted")])
        save_job(job, [ArtworkProfile(str(self.source), output_name="requested")])
        app = self.window(job)
        with patch.object(gui.messagebox, "askyesno", return_value=False):
            app._load_startup_job()
        self.assertEqual(next(iter(app._profiles.values())).output_name, "requested")
        app._write_recovery_session()
        self.close(app)
        self.assertTrue(recovery.exists())
        restored = self.window(job)
        restored._load_startup_job()
        self.assertEqual(next(iter(restored._profiles.values())).output_name, "interrupted")
        self.assertEqual(load_job(job)[0].output_name, "requested")

    def test_save_dialog_cannot_overwrite_a_different_windows_recovery(self):
        first = self.window()
        self.insert(first, "original")
        first._write_recovery_session()
        second = self.window()
        self.insert(second, "different")
        with (
            patch.object(gui.filedialog, "asksaveasfilename", return_value=str(first._recovery_path)),
            patch.object(gui.messagebox, "showerror"),
        ):
            second.on_save_job()
        self.assertEqual(load_job(first._recovery_path)[0].output_name, "original")

    def test_settings_and_queue_actions_stay_locked_while_exporting(self):
        app = self.window()
        first = self.insert(app, "first")
        second = self.insert(app, "second", selected=False)
        app._set_export_busy(True)
        app.files_tree.selection_set(second)
        app.on_tree_select()
        self.assertFalse(app._settings_enabled)
        self.assertTrue(app.widths_entry.instate(["disabled"]))
        app.on_check_selected()
        app.on_uncheck_all()
        app.on_add_panel()
        app.widths_var.set("25 75")
        with (
            patch.object(app.files_tree, "identify", return_value="cell"),
            patch.object(app.files_tree, "identify_column", return_value="#5"),
            patch.object(app.files_tree, "identify_row", return_value=first),
        ):
            app.on_tree_click(SimpleNamespace(x=0, y=0))
        self.assertEqual(list(app._profiles), [first, second])
        self.assertEqual([p.selected for p in app._profiles.values()], [True, False])
        self.assertEqual(app._profiles[second].panel_widths, "100")
        app._set_export_busy(False)
        self.assertEqual(app.widths_var.get(), "100")
        self.assertTrue(app._settings_enabled)
        app.on_check_selected()
        self.assertTrue(app._profiles[second].selected)

    def test_pending_import_is_deferred_until_worker_finishes(self):
        app = self.window()
        app._pending_import_paths.add(app._file_path_key(str(self.source)))
        app._set_export_busy(True)
        app._export_events.put(("import_ready", app._import_generation, str(self.source),
                                [ArtworkProfile(str(self.source))], None, {}))
        app.after_cancel(app._poll_after_id)
        app._poll_export_events()
        self.assertFalse(app._profiles)
        app._set_export_busy(False)
        self.assertEqual(len(app._profiles), 1)
        self.assertFalse(app._pending_import_paths)

    def test_names_follow_source_page_after_removing_and_reordering_rows(self):
        app = self.window()
        source = str(self.root / "panels.ai")
        rows = [ArtworkProfile(source, source_page_index=i, source_page_count=4) for i in range(4)]
        last = app._insert_imported_profiles(source, rows, None, {})
        group = app.files_tree.parent(last)
        first, second, third, fourth = app._child_profile_iids(group)
        app._remove_iid(first)
        app._remove_iid(third)
        app.files_tree.move(fourth, group, 0)
        with patch.object(gui, "get_illustrator_artboard_names", return_value=["Front", "Left", "Top", "Right"]):
            app._apply_illustrator_names_to_group(group)
            _, finish = app._export_events.get(timeout=3)
            finish()
        self.assertEqual(app._profiles[second].output_name, "Left")
        self.assertEqual(app._profiles[fourth].output_name, "Right")

    def test_inflight_illustrator_callback_cannot_rename_exported_rows(self):
        app = self.window()
        source = str(self.root / "wall.ai")
        rows = [ArtworkProfile(source, output_name=str(i), source_page_index=i, source_page_count=2) for i in range(2)]
        last = app._insert_imported_profiles(source, rows, None, {})
        group = app.files_tree.parent(last)
        with patch.object(gui, "get_illustrator_artboard_names", return_value=["New", "Names"]):
            app._apply_illustrator_names_to_group(group)
            _, finish = app._export_events.get(timeout=3)
            app._set_export_busy(True)
            finish()
        self.assertEqual([p.output_name for p in rows], ["0", "1"])
        self.assertEqual(app.files_tree.set(group, "actions"), "Get Names")
