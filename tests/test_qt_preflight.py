"""The Qt preflight and publication path must keep the same safety boundary."""
import logging
from dataclasses import replace
from threading import Event
from unittest.mock import patch

from PIL import Image, ImageCms

from src.artboard_cutter_core.export import process_file
from src.artboard_cutter_core.source_state import inspect_sources
from tests.qt_case import DesktopCase


class PrintTests(DesktopCase):
    def test_preflight_reports_all_checked_rows_in_a_single_log_update(self):
        w = self.w
        self.queue(*[self.row(self.png(f"Group{i:02}")) for i in range(15)])
        w.confirm = lambda title, message: title != "Export preflight"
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
        self.assertNotIn("Export preflight", [title for title, text in self.messages])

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
        self.assertNotIn("Approve file changes?", [title for title, text in self.messages])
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
            if title == "Approve file changes?":
                reviewed.append(text)
                target.write_bytes(b"modified")
            return True
        w.confirm = confirm
        with self.assertLogs("artboard_cutter.gui", logging.ERROR):
            w.export()
            self.wait()
        self.assertIn("Replace  Wall_1.pdf", reviewed[0])
        self.assertIn("Delete  Wall_3.pdf", reviewed[0])
        self.assertEqual(target.read_bytes(), b"modified")
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertEqual(w.profile.output_status, "Error")
        self.assertEqual(set(self.out.iterdir()), {target, extra})

    def test_missing_job_then_resume_only_missing_output(self):
        w = self.w
        second = self.png("Later")
        a, b = self.queue(self.row(), self.row(second))
        content = second.read_bytes()
        second.unlink()
        w.export()
        self.wait()
        self.assertIn("Missing source artwork", [title for title, text in self.messages])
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

    def test_missing_or_changed_sources_cannot_print_without_consent(self):
        w = self.w
        path = self.png("B")
        self.queue(self.row(), self.row(path))
        path.unlink()
        w.confirm = lambda title, text: False
        w.export()
        self.wait()
        self.assertFalse(self.out.exists())
        self.png("B")
        requested = []
        w.confirm = lambda title, text: requested.append(title) or False
        w.export()
        self.wait()
        self.assertEqual(requested, ["Source artwork changed"])
        self.assertFalse(self.out.exists())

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

    def test_decline_changed_active_file_keeps_reviewable_layout(self):
        w = self.w
        self.queue()
        before = w.canvas.image.cacheKey()
        Image.new("RGB", (120, 80), (210, 80, 40)).save(self.source)
        requested = []
        w.confirm = lambda title, text: requested.append(title) or False
        w.export()
        self.wait()
        self.assertEqual(requested, ["Source artwork changed"])
        self.assertTrue(w.profile.source_changed)
        self.assertFalse(w.canvas.image.isNull())
        self.assertNotEqual(before, w.canvas.image.cacheKey())
        self.assertIsNotNone(w.canvas.options)
        self.assertEqual([p.width for p in w.canvas.panels], [18, 18])
        self.assertEqual(w.canvas.image.pixelColor(5, 5).getRgb()[:3], (210, 80, 40))
        self.assertFalse(self.out.exists())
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
