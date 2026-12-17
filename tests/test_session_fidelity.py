"""Third-review regressions involving a live queue and its saved state."""

import json
import logging
import threading
import time
from pathlib import Path
from unittest.mock import patch

import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core import jobs
from src.artboard_cutter_core.jobs import default_recovery_job_path, load_job, save_job
from src.artboard_cutter_core.profiles import ArtworkProfile
from tests.test_queue_safety import QueueWindowTestCase


class SessionFidelityTests(QueueWindowTestCase):
    def poll(self, app):
        app.after_cancel(app._poll_after_id)
        app._poll_export_events()

    def save_preset(self, app, name, dpi):
        if not app._profiles:
            self.insert(app, "original")
            app.on_tree_select()
        app.dpi_var.set(dpi)
        with patch.object(gui.simpledialog, "askstring", return_value=name):
            app.on_save_preset()

    def test_unchanged_close_and_another_windows_edits_preserve_preset_changes(self):
        for saving_window_first in (False, True):
            with self.subTest(saving_window_first=saving_window_first):
                gui.save_settings(gui.AppSettings(presets={"old": {"dpi": "10"}}))
                first, second = self.window(), self.window()
                self.save_preset(first, "proof", "72")
                second.preset_var.set("old")
                second.on_delete_preset()
                self.save_preset(second, "print", "600")
                self.close(first if saving_window_first else second)
                self.close(second if saving_window_first else first)
                presets = gui.load_settings().presets
                self.assertEqual({name: values["dpi"] for name, values in presets.items()},
                                 {"proof": "72", "print": "600"})

    def test_stale_preset_with_same_name_cannot_silently_replace_another_windows_value(self):
        first, second = self.window(), self.window()
        self.save_preset(first, "proof", "72")
        self.save_preset(second, "proof", "600")
        self.assertEqual(gui.load_settings().presets["proof"]["dpi"], "72")
        self.assertEqual(second._settings.presets["proof"]["dpi"], "72")
        # A fresh, explicitly confirmed edit is allowed.
        self.save_preset(second, "proof", "600")
        self.close(second)
        self.close(first)
        self.assertEqual(gui.load_settings().presets["proof"]["dpi"], "600")

    def test_temporarily_unreadable_settings_cannot_erase_another_windows_preset(self):
        gui.save_settings(gui.AppSettings(presets={"proof": {"dpi": "72"}}))
        with (
            patch.object(Path, "read_text", side_effect=PermissionError("locked")),
            self.assertRaises(PermissionError),
        ):
            gui.save_settings(gui.AppSettings(), previous_presets={})
        self.assertEqual(gui.load_settings().presets["proof"]["dpi"], "72")

    def test_progress_saves_are_coalesced_without_blocking_cancel_or_racing_a_new_batch(self):
        app = self.window()
        iid = self.insert(app, "poster")
        app._set_export_busy(True)
        app._write_recovery_session()
        entered, resume = threading.Event(), threading.Event()
        checks = []
        protect = jobs.protect_sources

        def slow_check(plans, sources):
            checks.append(threading.current_thread())
            entered.set()
            if checks[-1] is not threading.main_thread():
                resume.wait(5)
            protect(plans, sources)

        with patch.object(jobs, "protect_sources", side_effect=slow_check):
            try:
                for status in ("Processing", "Cancelled", "Interrupted"):
                    app._export_events.put(("job_state", iid, status, "pending"))
                    self.poll(app)
                    self.assertTrue(entered.wait(3))
                    self.assertNotIn(threading.main_thread(), checks)
                app.on_cancel_export()
                self.assertTrue(app._export_cancel_event.is_set())
                self.assertEqual(load_job(app._recovery_path)[0].output_status, "Ready")
                app._profiles[iid].output_status = "Pending"
            finally:
                resume.set()
            app._recovery_writer.flush()
            self.assertEqual(len(checks), 2)
            self.assertEqual(load_job(app._recovery_path)[0].output_status, "Interrupted")
        app._write_recovery_session()
        self.assertEqual(load_job(app._recovery_path)[0].output_status, "Pending")
        app._set_export_busy(False)
        self.close(app)
        self.assertFalse(app._recovery_path.exists())

    def test_clean_close_waits_for_inflight_publication(self):
        app = self.window()
        iid = self.insert(app, "poster")
        entered, release, published = threading.Event(), threading.Event(), threading.Event()
        save = gui.save_job

        def stalled_save(*args, **kwargs):
            entered.set()
            if threading.current_thread() is not threading.main_thread():
                release.wait(5)
            save(*args, **kwargs)
            published.set()

        with patch.object(gui, "save_job", side_effect=stalled_save):
            app._export_events.put(("job_state", iid, "Done", "valid"))
            self.poll(app)
            self.assertTrue(entered.wait(3))
            self.assertFalse(published.is_set())
            timer = threading.Timer(0.1, release.set)
            timer.start()
            self.close(app)
            timer.join()
            self.assertTrue(published.is_set())
            self.assertFalse(app._recovery_path.exists())

    def test_save_job_waits_for_pending_import_and_includes_both_sources(self):
        app = self.window()
        self.insert(app, "first")
        second = self.root / "second.pdf"
        second.write_bytes(self.source.read_bytes())
        job = self.root / "result.artboard-job"
        started, resume = threading.Event(), threading.Event()
        probe = gui.core_create_artwork_profiles

        def delayed_probe(*args, **kwargs):
            started.set()
            resume.wait(5)
            return probe(*args, **kwargs)

        with (
            patch.object(gui, "core_create_artwork_profiles", side_effect=delayed_probe),
            patch.object(gui.filedialog, "asksaveasfilename", return_value=str(job)),
        ):
            app._add_file_item(str(second))
            self.assertTrue(started.wait(3))
            try:
                app.on_save_job()
                self.assertFalse(job.exists(), "a partial job was written")
            finally:
                resume.set()
            deadline = time.monotonic() + 3
            while not job.exists() and time.monotonic() < deadline:
                app.update()
                time.sleep(0.01)
        # Windows may expand an 8.3 temporary directory alias during import.
        self.assertEqual(
            [Path(p.file_path).resolve(strict=True) for p in load_job(job)],
            [self.source.resolve(strict=True), second.resolve(strict=True)],
        )

    def test_size_reset_and_output_folder_edits_refresh_debounced_snapshot(self):
        app = self.window()
        iid = self.insert(app, "poster")
        app._profiles[iid].original_width_mm = 55
        app._profiles[iid].original_height_mm = 45
        app.update()
        app._write_recovery_session()
        self.assertEqual(load_job(app._recovery_path)[0].panel_widths, "100")
        app.on_reset_size()
        deadline = time.monotonic() + 2
        while app._recovery_save_after_id is not None and time.monotonic() < deadline:
            app.update()
            time.sleep(0.02)
        app._recovery_writer.flush()
        row = load_job(app._recovery_path)[0]
        self.assertEqual((row.panel_widths, row.height_mm), ("55", "45"))
        destination = self.root / "adjusted"
        app.outdir_var.set(str(destination))
        deadline = time.monotonic() + 2
        while app._recovery_save_after_id is not None and time.monotonic() < deadline:
            app.update()
            time.sleep(0.02)
        app._recovery_writer.flush()
        _, folder = jobs.load_recovery_job(app._recovery_path)
        self.assertEqual(folder, str(destination))

    def test_loaded_and_recovered_group_counts_match_retry_selection_and_no_op(self):
        job = self.root / "pages.artboard-job"
        save_job(job, [
            ArtworkProfile(str(self.source), output_name=str(i), source_page_index=i,
                           source_page_count=2, selected=True)
            for i in range(2)
        ])
        app = self.window()
        app.load_job_path(job)
        group = app.files_tree.get_children("")[0]
        self.assertEqual(app.files_tree.set(group, "status"), "2/2 selected")
        with patch.object(gui.messagebox, "showinfo"):
            app.on_retry_failed()
        self.assertTrue(all(p.selected for p in app._profiles.values()))
        self.assertEqual(app.files_tree.set(group, "status"), "2/2 selected")
        next(iter(app._profiles.values())).output_status = "Error"
        with patch.object(app, "on_start"):
            app.on_retry_failed()
        self.assertEqual(app.files_tree.set(group, "status"), "1/2 selected")
        app._write_recovery_session()
        self.close(app, clean=False)
        restored = self.window()
        restored._offer_session_recovery()
        group = restored.files_tree.get_children("")[0]
        self.assertEqual(restored.files_tree.set(group, "status"), "1/2 selected")
        self.assertEqual([p.selected for p in restored._profiles.values()], [True, False])

    def test_invalid_unchecked_path_is_reported_before_replacing_queue(self):
        app = self.window()
        self.insert(app, "original")
        job = self.root / "bad.artboard-job"
        for bad_name in ("x" * 300 + ".pdf", "invalid\x00.pdf"):
            job.write_text(json.dumps({"version": 1, "profiles": [
                {"file_path": str(self.source), "selected": True},
                {"file_path": str(self.root / bad_name), "output_name": "other", "selected": False},
            ]}), encoding="utf-8")
            with patch.object(gui.messagebox, "showerror") as error:
                self.assertFalse(app.load_job_path(job))
                self.assertIn("position 2", error.call_args.args[1])
            self.assertEqual([p.output_name for p in app._profiles.values()], ["original"])

    def test_retry_uses_the_recovered_output_folder_even_if_another_window_saved_last(self):
        # Keep process-wide rotating log handles out of our temporary profile.
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger", return_value=logging.getLogger()))
        for other_first in (True, False):
            with self.subTest(other_first=other_first):
                first = self.window()
                second = self.window()
                folder = self.root / f"client-a-{other_first}"
                wrong = self.root / f"client-b-{other_first}"
                first.outdir_var.set(str(folder))
                second.outdir_var.set(str(wrong))
                iid = self.insert(first, "panel")
                first._profiles[iid].output_status = "Pending"
                first._write_recovery_session()
                if other_first:
                    self.close(second)
                self.close(first, clean=False)
                if not other_first:
                    self.close(second)
                self.assertEqual(gui.load_settings().last_output_dir, str(wrong))
                restored = self.window()
                restored.outdir_var.set(str(wrong))
                with patch.object(gui.messagebox, "askyesno", return_value=True) as confirm:
                    self.assertTrue(restored._offer_session_recovery())
                    restored.on_retry_failed()
                    restored._export_thread.join(5)
                    self.assertFalse(restored._export_thread.is_alive())
                self.assertTrue((folder / "panel_1.pdf").is_file())
                self.assertFalse(wrong.exists())
                prompts = dict(call.args[:2] for call in confirm.call_args_list)
                self.assertIn(str(folder), prompts["Export preflight"])
                self.assertIn(str(folder), prompts["Recover previous session?"])
                self.close(restored)

    def test_recovery_without_a_saved_destination_requires_a_fresh_choice(self):
        save_job(default_recovery_job_path(), [ArtworkProfile(str(self.source), output_status="Pending")])
        restored = self.window()
        self.assertTrue(restored._offer_session_recovery())
        self.assertEqual(restored.outdir_var.get(), "")
        with self.assertRaisesRegex(ValueError, "Choose an output folder"):
            restored._preflight_output_plan(Path.cwd(), [])

    def test_manual_job_cannot_redirect_output_and_remains_portable(self):
        app = self.window()
        self.insert(app, "panel")
        job = self.root / "portable.artboard-job"
        with patch.object(gui.filedialog, "asksaveasfilename", return_value=str(job)):
            app.on_save_job()
        payload = json.loads(job.read_text(encoding="utf-8"))
        self.assertEqual(set(payload), {"profiles", "version"})
        payload["recovery_output_dir"] = str(self.root / "unexpected")
        job.write_text(json.dumps(payload), encoding="utf-8")
        self.assertTrue(app.load_job_path(job))
        self.assertEqual(app.outdir_var.get(), str(self.root / "output"))
