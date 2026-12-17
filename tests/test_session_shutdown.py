"""Interleavings between Windows close, startup, import and export events."""

from unittest.mock import patch

import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core.jobs import default_recovery_job_path, load_job, save_job
from src.artboard_cutter_core.profiles import ArtworkProfile
from tests.test_queue_safety import QueueWindowTestCase


class SessionShutdownTests(QueueWindowTestCase):
    def test_cancel_and_close_reopens_just_unfinished_work_on_retry(self):
        app = self.window()
        rows = [self.insert(app, name) for name in ("finished", "active", "later")]
        self.assertIsNone(app._write_recovery_session(pending_iids=rows))
        app._set_export_busy(True)
        app._on_close()
        self.assertTrue(app._export_cancel_event.is_set())
        for iid, state in zip(rows, ("Done", "Cancelled", "Interrupted"), strict=True):
            app._export_events.put(("job_state", iid, state, "valid" if state == "Done" else "pending"))
        app._export_events.put(("cancelled", 1, 0, self.root))
        app.after_cancel(app._poll_after_id)
        app._poll_export_events()
        self.assertTrue(app._destroyed)
        self.windows.remove(app)
        restored = self.window()
        self.assertTrue(restored._offer_session_recovery())
        self.assertEqual(restored.outdir_var.get(), str(self.root / "output"))
        with patch.object(restored, "on_start"):
            restored.on_retry_failed()
        self.assertEqual([p.output_name for p in restored._profiles.values() if p.selected], ["active", "later"])
        self.close(restored)
        self.assertFalse(app._recovery_path.exists())

    def test_failed_final_checkpoint_retains_window_and_last_good_snapshot(self):
        app = self.window()
        self.insert(app, "poster")
        self.assertIsNone(app._write_recovery_session())
        app._set_export_busy(True)
        app._on_close()
        with patch.object(gui, "save_job", side_effect=OSError("Disk full")):
            app._handle_export_event(("cancelled", 0, 0, self.root))
        if app._destroyed:
            self.windows.remove(app)
        self.assertFalse(app._destroyed)
        self.assertFalse(app._close_after_export)
        self.assertFalse(app._export_running)
        self.assertEqual(load_job(app._recovery_path)[0].output_name, "poster")

    def test_export_can_finish_while_close_prompt_is_open(self):
        app = self.window()
        self.insert(app, "poster")
        app._set_export_busy(True)

        def finish(*args, **kwargs):
            app._handle_export_event(("done", 1, 0, self.root))
            return True

        with patch.object(gui.messagebox, "askyesno", side_effect=finish):
            app._on_close()
        if app._destroyed:
            self.windows.remove(app)
        self.assertTrue(app._destroyed)
        self.assertTrue(app._recovery_path.exists())

    def test_delayed_recovery_does_not_mix_an_import_into_an_old_batch(self):
        path = default_recovery_job_path()
        save_job(path, [ArtworkProfile(str(self.source), output_name="old")])
        app = self.window()
        app._pending_import_paths.add(str(self.source))
        self.assertFalse(app._offer_session_recovery())
        self.assertFalse(app._profiles)
        self.assertEqual(load_job(path)[0].output_name, "old")

    def test_loading_a_job_requires_consent_to_discard_inflight_imports(self):
        path = self.root / "queue.artboard-job"
        save_job(path, [ArtworkProfile(str(self.source), output_name="old")])
        app = self.window(path)
        app._pending_import_paths.add(str(self.source))
        with patch.object(gui.messagebox, "askyesno", return_value=False):
            app._load_startup_job()
            self.assertFalse(app.load_job_path(path))
        self.assertEqual(app._pending_import_paths, {str(self.source)})
        self.assertFalse(app._profiles)
