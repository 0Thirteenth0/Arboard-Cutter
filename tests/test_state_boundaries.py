"""Error handling at the job, recovery and log boundaries."""

import json
import logging
import os
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from src.artboard_cutter_core.jobs import load_job, load_recovery_job
from src.artboard_cutter_core.logging_config import JsonFormatter, get_logger
from src.artboard_cutter_core.recovery import RecoveryWriter


class StateBoundaryTests(unittest.TestCase):
    def test_repeated_locked_log_retries_preserve_archives_until_successful_rotation(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        logger = get_logger("shared_history_test", folder, "shared.log")
        handler, = logger.handlers
        self.addCleanup(handler.close)
        self.addCleanup(logger.removeHandler, handler)
        logger.info("original")
        active = folder / "shared.log"
        archives = [folder / f"shared.log.{i}" for i in range(1, 6)]
        for i, path in enumerate(archives):
            path.write_text(str(i), encoding="utf-8")
        handler.maxBytes = 1
        # Windows prevents renaming the active log while a peer has it open.
        # Simulate the failed rename on platforms that allow it.
        locked = nullcontext() if os.name == "nt" else patch.object(handler, "rotate", side_effect=PermissionError)
        with patch("src.artboard_cutter_core.logging_config.time.monotonic") as clock:
            with active.open("ab"), locked:
                for i in range(6):
                    clock.return_value = 61 * i
                    logger.info("retry %d", i)
                for i, path in enumerate(archives):
                    self.assertEqual(path.read_text(encoding="utf-8"), str(i))
            clock.return_value = 61 * 6
            logger.info("rotated")
        messages = [json.loads(line)["message"] for line in archives[0].read_text(encoding="utf-8").splitlines()]
        self.assertEqual(messages, ["original", *(f"retry {i}" for i in range(6))])
        for i, path in enumerate(archives[1:]):
            self.assertEqual(path.read_text(encoding="utf-8"), str(i))
        self.assertEqual(json.loads(active.read_text(encoding="utf-8"))["message"], "rotated")
        self.assertEqual(set(folder.iterdir()), {active, *archives})

    def test_locked_log_keeps_export_status_at_rollover(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        logger = get_logger("shared_log_test", folder, "shared.log")
        handler, = logger.handlers
        self.addCleanup(handler.close)
        self.addCleanup(logger.removeHandler, handler)
        logger.info("first panel")
        handler.maxBytes = 1
        with (
            patch.object(handler, "rotate", side_effect=PermissionError("open in another process")) as rotate,
            patch.object(handler, "handleError") as failed,
        ):
            logger.info("second panel")
            logger.info("complete")
            failed.assert_not_called()
            rotate.assert_called_once()
        lines = (folder / "shared.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["message"] for line in lines], ["first panel", "second panel", "complete"])

    @unittest.skipUnless(os.name == "nt", "Windows blocks renaming an open archive")
    def test_locked_archive_rolls_back_the_backup_chain(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        logger = get_logger("locked_archive_test", folder, "active.log")
        handler, = logger.handlers
        self.addCleanup(handler.close)
        self.addCleanup(logger.removeHandler, handler)
        logger.info("original")
        handler.maxBytes = 1
        archives = [folder / f"active.log.{i}" for i in range(1, 6)]
        for i, path in enumerate(archives):
            path.write_text(str(i), encoding="utf-8")
        with archives[1].open("rb"):
            logger.info("retry")
        for i, path in enumerate(archives):
            self.assertEqual(path.read_text(encoding="utf-8"), str(i))
        lines = (folder / "active.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["message"] for line in lines], ["original", "retry"])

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
