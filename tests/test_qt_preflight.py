"""The Qt preflight and publication path must keep the same safety boundary."""
import logging
from dataclasses import replace
from threading import Event
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image, ImageCms

from src.artboard_cutter_core.export import process_file
from src.artboard_cutter_core.source_state import inspect_sources
from tests.file_holders import delete
from tests.qt_case import DesktopCase


class PrintTests(DesktopCase):
    def test_preflight_reports_all_checked_rows_in_a_single_log_update(self):
        w = self.w
        self.queue(*[self.row(self.png(f"Group{i:02}")) for i in range(15)])
        with patch.object(w, "log", wraps=w.log) as record:
            w.export()
            self.wait()
        reports = [c.args[0] for c in record.call_args_list if c.args[0].startswith("[PREFLIGHT]")]
        self.assertEqual(len(reports), 1)
        for i in range(15):
            self.assertIn(f"[PREFLIGHT] Group{i:02}:", reports[0])

    def test_burst_log_is_complete_and_failure_does_not_strand_next_job(self):
        w = self.w
        self.queue(self.row(), self.row(self.png("Other")))

        def process(path, options, log_cb):
            if path == self.source:
                for i in range(95):
                    log_cb(f"Message {i:03}")
                raise OSError("Failed after the last message")
            return process_file(path, options, log_cb=log_cb)

        with patch("src.artboard_cutter_core.batch.process_file", side_effect=process), \
                self.assertLogs("artboard_cutter.gui", logging.ERROR):
            w.export()
            self.wait()
        log = w.drawer.log.toPlainText()
        self.assertIn("\n".join(f"Message {i:03}" for i in range(95)), log)
        self.assertLess(log.index("Message 094"), log.index("Failed after the last message"))
        self.assertLess(log.index("Failed after the last message"), log.index("1 completed"))
        self.assertEqual([p.output_status for p in w.profiles.values()], ["Error", "Done"])
        self.assertFalse((self.out / "Wall_1.pdf").exists())
        self.assertTrue((self.out / "Other_2.pdf").exists())

    def test_duplicate_names_block_before_any_approvals(self):
        w = self.w
        self.queue(self.row(), self.row(self.png("Other"), output_name="Wall"))
        w.export()
        self.wait()
        self.assertIn("same file", self.messages[-1][1])
        self.assertFalse(list(self.out.glob("*")))
        self.assertEqual(len(self.messages), 1)

    def test_approved_icc_bytes_do_not_change_between_jobs(self):
        w = self.w
        profile = self.root / "Press.icc"
        original = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        profile.write_bytes(original)
        rows = [self.row(self.png(name), export_format="TIFF", icc_mode="Convert", icc_profile_path=str(profile))
                for name in ("A", "B")]
        self.queue(*rows)

        def export(path, options, log_cb):
            profile.write_bytes(b"changed on disk")
            return process_file(path, options, log_cb=log_cb)

        with patch("src.artboard_cutter_core.batch.process_file", side_effect=export):
            w.export()
            self.wait()
        self.assertTrue(all(p.output_status == "Done" for p in rows))
        for name in ("A", "B"):
            with Image.open(self.out / f"{name}_2.tif") as image:
                self.assertEqual(image.info["icc_profile"], original)

    def test_unchecked_job_cannot_be_deleted_as_stale_artwork(self):
        w = self.w
        self.out.mkdir()
        other = self.out / "Wall_3.tif"
        Image.new("RGB", (24, 8), "brown").save(other)
        previous = other.read_bytes()
        self.queue(self.row(export_format="TIFF"), self.row(other, selected=False))
        w.export()
        self.wait()
        self.assertEqual(other.read_bytes(), previous)
        self.assertEqual(list(self.out.iterdir()), [other])
        self.assertIn("source", self.messages[-1][1].lower())

    def test_pending_import_is_protected_from_replacement(self):
        w = self.w
        self.queue(self.row(export_format="TIFF"))
        self.out.mkdir()
        path = self.out / "Wall_1.tif"
        Image.new("RGB", (60, 12), (255, 0, 0)).save(path)
        original = path.read_bytes()
        entered, release = Event(), Event()

        def delayed(path, **kwargs):
            entered.set()
            release.wait(5)
            return [self.row(path)]

        with patch("src.artboard_cutter_ui.library.create_artwork_profiles", side_effect=delayed):
            w.add_files([path])
            self.wait(entered.is_set)
            w.export()
            self.wait(lambda: not w.busy)
            release.set()
            self.wait()
        self.assertEqual(path.read_bytes(), original)
        self.assertNotIn("Replace existing files?", [title for title, text in self.messages])
        self.assertEqual(len(w.profiles), 2)

    def test_changed_output_after_approval_stops_publication(self):
        w = self.w
        self.queue()
        self.out.mkdir()
        target = self.out / "Wall_1.pdf"
        target.write_bytes(b"original")
        extra = self.out / "Wall_3.pdf"
        extra.write_bytes(b"keep")
        reviewed = []

        def confirm(title, text):
            if title == "Replace existing files?":
                reviewed.append(text)
                target.write_bytes(b"modified")
            return True
        w.confirm = confirm
        with self.assertLogs("artboard_cutter.gui", logging.ERROR):
            w.export()
            self.wait()
        self.assertIn("1 file will be replaced:\nWall_1.pdf", reviewed[0])
        self.assertIn("1 extra numbered file will be deleted. Check that you don't need it:\nWall_3.pdf", reviewed[0])
        self.assertEqual(len(reviewed), 1)
        self.assertEqual(target.read_bytes(), b"modified")
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertEqual(w.profile.output_status, "Error")
        self.assertEqual(set(self.out.iterdir()), {target, extra})

    def test_missing_job_then_resume_only_missing_output(self):
        w = self.w
        second = self.png("Later")
        a, b = self.queue(self.row(), self.row(second))
        content = second.read_bytes()
        delete(second)
        w.export()
        self.wait()
        self.assertFalse(self.messages)
        self.assertIn("1 artboard skipped because the file is missing", w.status.toolTip())
        self.assertIn("Later.png", w.drawer.log.toPlainText())
        self.assertEqual([p.output_status for p in w.profiles.values()], ["Done", "Error"])
        first = (self.out / "Wall_1.pdf").read_bytes()
        second.write_bytes(content)
        w.retry()
        self.wait()
        self.assertEqual(w.profiles[b].output_status, "Done")
        self.assertFalse(w.profiles[b].source_changed)
        self.assertEqual(w.tree.checked, {b})
        self.assertEqual(first, (self.out / "Wall_1.pdf").read_bytes())
        self.assertIn(a, w.profiles)

    def test_missing_and_changed_sources_are_said_but_not_asked_about(self):
        w = self.w
        path = self.png("B")
        _, b = self.queue(self.row(), self.row(path))
        w.confirm = lambda title, text: self.fail(title)
        Image.new("RGB", (98, 47), (10, 200, 30)).save(path)
        w.export()
        self.wait()
        self.assertIn("1 artboard had a changed file and used the new one", w.status.toolTip())
        with fitz.open(self.out / "B_1.pdf") as doc:
            self.assertEqual(doc[0].get_pixmap().pixel(5, 5), (10, 200, 30))
        delete(self.source)
        delete(path)
        w.set_directory(self.root / "nothing")
        w.export()
        self.wait()
        self.assertIn("Source file is missing", self.messages[-1][1])  # there is nothing left to export
        self.assertFalse(w.directory.exists())
        self.assertEqual(w.canvas.scene.levels[b], "severe")

    def test_many_existing_files_are_asked_about_once(self):
        w = self.w
        self.queue(*(self.row(self.png(f"Wall{i:02}")) for i in range(15)))
        w.export()
        self.wait()
        asked = []
        w.confirm = lambda title, text: asked.append((title, text)) or True
        w.export()
        self.wait()
        (title, text), = asked
        self.assertEqual(title, "Replace existing files?")
        self.assertIn("30 files will be replaced", text)
        self.assertIn("and 22 more", text)
        self.assertIn("[REPLACE] Wall14_2.pdf", w.drawer.log.toPlainText())
        self.assertTrue(all(p.output_status == "Done" for p in w.profiles.values()))
        w.confirm = lambda title, text: False
        before = (self.out / "Wall00_1.pdf").stat().st_mtime_ns
        w.export()
        self.wait()
        self.assertEqual((self.out / "Wall00_1.pdf").stat().st_mtime_ns, before)

    def test_preflight_can_be_cancelled_while_hashing(self):
        w = self.w
        self.queue()
        entered, resume = Event(), Event()

        def delayed(jobs, cancel):
            entered.set()
            resume.wait(5)
            return inspect_sources(jobs, cancel)

        with patch("src.artboard_cutter_ui.printing.inspect_sources", side_effect=delayed):
            w.run.click()
            self.wait(entered.is_set)
            w.run.click()
            self.assertFalse(w.run.isEnabled())
            resume.set()
            self.wait()
        self.assertFalse(self.out.exists())
        self.assertTrue(w.run.isEnabled())
        self.assertFalse(self.messages)

    def test_declining_to_replace_keeps_a_changed_file_reviewable(self):
        w = self.w
        self.queue()
        before = w.canvas.image.cacheKey()
        Image.new("RGB", (120, 80), (210, 80, 40)).save(self.source)
        requested = []
        w.confirm = lambda title, text: requested.append(title) or False
        self.out.mkdir()
        (self.out / "Wall_1.pdf").write_bytes(b"keep")
        w.export()
        self.wait()
        self.assertEqual(requested, ["Replace existing files?"])
        self.assertEqual((self.out / "Wall_1.pdf").read_bytes(), b"keep")
        self.assertTrue(w.profile.source_changed)
        self.assertFalse(w.canvas.image.isNull())
        self.assertNotEqual(before, w.canvas.image.cacheKey())
        self.assertIsNotNone(w.canvas.options)
        self.assertEqual([p.width for p in w.canvas.panels], [18, 18])
        self.assertEqual(w.canvas.image.pixelColor(5, 5).getRgb()[:3], (210, 80, 40))
        self.assertEqual(len(list(self.out.iterdir())), 1)
        self.assertIn("2 panels", w.run.toolTip())
        w.confirm = lambda title, text: True
        w.export()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertTrue((self.out / "Wall_2.pdf").exists())

    def test_lost_worker_start_never_leaves_pending_job_or_locked_ui(self):
        w = self.w
        self.queue()
        submit = w.workers.pool.submit

        def launch(action):
            if getattr(getattr(action, "func", None), "__name__", "") == "run_batch":
                raise RuntimeError("cannot start print worker")
            return submit(action)

        with patch.object(w.workers.pool, "submit", side_effect=launch):
            w.export()
            self.wait()
        self.assertEqual(w.profile.output_status, "Interrupted")
        self.assertTrue(w.inspector.isEnabled())
        self.assertIn("cannot start", self.messages[-1][1])
        self.assertFalse(list(self.out.glob("*")))

    def test_invalid_active_settings_do_not_block_valid_checked_artwork(self):
        w = self.w
        self.queue(replace(self.row(), selected=False, pending_panel_count="4", height_mm="."),
                   self.row(self.png("Ready")))
        self.assertTrue(w.run.isEnabled())
        w.run.click()
        self.wait()
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["Ready_1.pdf", "Ready_2.pdf"])

    def test_profile_edits_invalidate_done_without_changing_selection(self):
        w = self.w
        key, = self.queue(self.row(output_status="Done", validation_state="valid"))
        w.height_edit.setText("20")
        self.assertEqual(w.profile.output_status, "Ready")
        self.assertEqual(w.profile.validation_state, "pending")
        self.assertEqual(w.tree.checked, {key})
