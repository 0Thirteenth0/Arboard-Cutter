"""Activity log batching and fairness for background work on the Tk thread."""

from unittest.mock import patch

from src.artboard_cutter_core.jobs import load_job
from src.artboard_cutter_core.profiles import ArtworkProfile
from tests.test_queue_safety import QueueWindowTestCase


class EventResponsivenessTests(QueueWindowTestCase):
    @staticmethod
    def poll(app):
        app.after_cancel(app._poll_after_id)
        app._poll_export_events()

    def test_multi_page_import_appends_one_block_without_reentering_tk(self):
        app = self.window()
        pages = [
            ArtworkProfile(
                str(self.source), output_name=f"page{i}", source_page_index=i, source_page_count=100,
                original_width_mm=100, original_height_mm=60,
            )
            for i in range(100)
        ]
        idle = []
        idle_id = app.after_idle(lambda: idle.append(True))
        with patch.object(app.log, "insert", wraps=app.log.insert) as insert:
            app._insert_imported_profiles(str(self.source), pages, None, {})
        app.after_cancel(idle_id)
        self.assertEqual(idle, [], "Import ran unrelated pending Tk work during insertion")
        self.assertEqual(insert.call_count, 1)
        self.assertEqual(list(app._profiles.values()), pages)
        log = app.log.get("1.0", "end-1c").splitlines()
        self.assertEqual(len(log), 100)
        for number, line in enumerate(log, 1):
            self.assertIn(f"page {number}/100", line)
        self.assertEqual(app.log.cget("state"), "disabled")

    def test_backlog_yields_without_losing_completion_logs_or_recovery(self):
        app = self.window()
        iid = self.insert(app, "wall")
        app._set_export_busy(True)
        app._export_events.put(("job_state", iid, "Processing", "valid"))
        messages = [f"Artwork {i}" for i in range(512)]
        for index, message in enumerate(messages):
            app._export_events.put(("log", message))
            app._export_events.put(("progress", index))
        app._export_events.put(("job_state", iid, "Done", "valid"))
        app._export_events.put(("done", 1, 0, self.root))
        with patch.object(app.log, "insert", wraps=app.log.insert) as insert:
            self.poll(app)
            self.assertTrue(app._export_running, "The first poll monopolized the UI until completion")
            self.assertIsNotNone(app._poll_after_id)
            self.assertGreater(app.progress["value"], 0)
            app._recovery_writer.flush()
            self.assertEqual(load_job(app._recovery_path)[0].output_status, "Processing")
            for _ in range(1024):
                if app._export_events.empty():
                    break
                self.poll(app)
            self.assertLess(insert.call_count, len(messages))
        self.assertFalse(app._export_running)
        self.assertEqual(app.progress["value"], len(messages) - 1)
        self.assertIn("1 succeeded", app.status_var.get())
        lines = app.log.get("1.0", "end-1c").splitlines()
        self.assertEqual([line for line in lines if line.startswith("Artwork ")], messages)
        app._recovery_writer.flush()
        self.assertEqual(load_job(app._recovery_path)[0].output_status, "Done")

    def test_log_blocks_stop_at_callbacks_and_keep_their_order(self):
        app = self.window()
        observed = []

        def callback():
            observed.append(app.log.get("1.0", "end-1c"))
            app.log_print("callback")

        for event in (("log", "a"), ("log", "b"), ("call", callback), ("log", "c")):
            app._export_events.put(event)
        self.poll(app)
        self.assertEqual(observed, ["a\nb\n"])
        self.assertEqual(app.log.get("1.0", "end-1c"), "a\nb\ncallback\nc\n")
