"""Error handling at the job, recovery and log boundaries."""

import json
import logging
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from src.artboard_cutter_core.jobs import load_job, load_recovery_job
from src.artboard_cutter_core.logging_config import JsonFormatter
from src.artboard_cutter_core.recovery import RecoveryWriter


class StateBoundaryTests(unittest.TestCase):
    def test_failed_save_and_error_notification_do_not_strand_later_snapshots(self):
        def fail_save():
            raise PermissionError("snapshot locked")

        def fail_notification(_message):
            raise RuntimeError("window unavailable")

        writer = RecoveryWriter(fail_notification)
        with tempfile.TemporaryDirectory() as td, self.assertLogs(
            "src.artboard_cutter_core.recovery", level="ERROR"
        ) as logged:
            snapshot = Path(td) / "session.json"
            writer.submit(fail_save)
            writer.flush()
            writer.submit(lambda: snapshot.write_text("newer", encoding="utf-8"))
            writer.flush()
            self.assertTrue(snapshot.is_file())
            self.assertEqual(snapshot.read_text(encoding="utf-8"), "newer")
        trace = "\n".join(logged.output)
        self.assertIn("snapshot locked", trace)
        self.assertIn("window unavailable", trace)

    def test_job_and_recovery_keep_validation_context_for_malformed_rows(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "malformed.artboard-job"
            valid = {"file_path": "art.pdf"}
            for malformed in (None, [], {**valid, "panel_widths": []}, {**valid, "source_page_index": True}):
                path.write_text(json.dumps({"version": 1, "profiles": [valid, malformed]}), encoding="utf-8")
                for load in (load_job, load_recovery_job):
                    with self.subTest(load=load.__name__, bad=malformed), self.assertRaisesRegex(
                        ValueError, "position 2"
                    ) as error:
                        load(path)
                    self.assertIsInstance(error.exception.__cause__, TypeError)

    def test_log_timestamp_identifies_the_instant_and_local_wall_time(self):
        record = logging.LogRecord("test", logging.INFO, __file__, 0, "message", (), None)
        # Include winter and summer so the offset is determined at the time of
        # the event, even on hosts that use daylight saving.
        for created in (1704067200, 1719792000):
            with self.subTest(created=created):
                record.created = created
                stamp = datetime.fromisoformat(json.loads(JsonFormatter().format(record))["timestamp"])
                self.assertIsNotNone(stamp.utcoffset())
                self.assertEqual(stamp.timestamp(), created)
                self.assertEqual(stamp.utcoffset(), stamp.astimezone().utcoffset())
