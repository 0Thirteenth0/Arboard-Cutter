"""Run the large-job path through a real, separately spawned interpreter."""
import os
from dataclasses import replace
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image, ImageCms

from src.artboard_cutter_ui.render_process import LARGE_FILE
from tests.qt_case import DesktopCase


class RendererTests(DesktopCase):
    def large_png(self):
        path = self.root / "Mural.png"
        Image.new("RGB", (1280, 640), (112, 52, 201)).save(path, compress_level=0)
        self.assertGreater(path.stat().st_size, LARGE_FILE)
        return path

    def test_large_import_preview_and_publication_use_one_child_and_close_cleanly(self):
        w = self.w
        source = self.large_png()
        w.add_files([source])
        self.wait()
        renderer = w.workers.renderer
        self.assertNotEqual(renderer.process.pid, os.getpid())
        child = renderer.process
        self.assertEqual(w.canvas.image.pixelColor(10, 10).getRgb(), (112, 52, 201, 255))
        self.assertEqual(w.profile.output_name, "Mural")
        self.queue(self.row(source, export_mode="PDF Preserve"))
        w.run.click()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertIs(child, renderer.process)
        self.assertEqual(w.progress.value(), 1)
        with fitz.open(self.out / "Mural_2.pdf") as document:
            self.assertEqual(document[0].get_pixmap().pixel(12, 12), (112, 52, 201))
        self.assertFalse(w.close())
        self.wait(lambda: w._closed)
        self.assertIsNone(renderer.process)
        self.assertFalse(w.session.path.exists())

    def test_renderer_releases_caches_on_clear_remove_and_expiry_without_losing_settings(self):
        w = self.w
        source = self.large_png()
        self.queue(self.row(source))
        self.assertIsNotNone(w.workers.renderer.process)
        w.clear()
        self.wait()
        self.assertIsNone(w.workers.renderer.process)
        self.queue(self.row(source))
        self.assertTrue(w.workers._expiry.isActive())
        w.workers._expiry.timeout.emit()
        self.wait()
        self.assertIsNone(w.workers.renderer.process)
        self.assertEqual(w.profile.panel_widths, "18 18")
        self.assertFalse(w.canvas.image.isNull())
        w.export()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertIsNotNone(w.workers.renderer.process)
        w.remove_selected()
        self.wait()
        self.assertIsNone(w.workers.renderer.process)

    def test_clear_then_reimport_does_not_race_the_retiring_renderer(self):
        w = self.w
        source = self.large_png()
        self.queue(self.row(source))
        w.clear()
        w.add_files([source])
        self.wait()
        self.assertEqual(w.profile.file_name, "Mural")
        self.assertEqual(w.canvas.image.pixelColor(5, 5).getRgb(), (112, 52, 201, 255))
        self.assertFalse(w._closing)

    def test_approval_protects_original_outputs_and_icc_data_across_the_pipe(self):
        w = self.w
        profile = self.root / "Press.icc"
        original = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        profile.write_bytes(original)
        source = self.large_png()
        row = self.row(source, export_format="TIFF", icc_mode="Convert", icc_profile_path=str(profile))
        self.queue(row)
        self.out.mkdir()
        target = self.out / "Mural_1.tif"
        target.write_bytes(b"original")

        def replace_behind_approval(title, message):
            if title == "Replace existing files?":
                target.write_bytes(b"third-party replacement")
            return True

        w.confirm = replace_behind_approval
        w.export()
        self.wait()
        self.assertEqual(w.profile.output_status, "Error")
        self.assertEqual(target.read_bytes(), b"third-party replacement")
        self.assertFalse((self.out / "Mural_2.tif").exists())

        def change_icc(title, message):
            if title == "Replace existing files?":
                profile.write_bytes(b"not the approved profile")
            return True

        w.confirm = change_icc
        w.retry()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertEqual(profile.read_bytes(), b"not the approved profile")
        with Image.open(target) as sheet:
            self.assertEqual(sheet.info["icc_profile"], original)

    def test_cancel_protects_existing_output_and_next_request_can_resume(self):
        w = self.w
        row = self.row(self.large_png(), panel_widths="130 130", height_mm="130", dpi="300",
                       export_format="TIFF")
        self.queue(row, self.row(self.png("Other")))
        self.out.mkdir()
        target = self.out / "Mural_1.tif"
        target.write_bytes(b"keep this print")
        w.export()
        self.wait(lambda: row.output_status == "Processing")
        w.cancel_export()
        self.wait()
        self.assertEqual([p.output_status for p in w.profiles.values()], ["Cancelled", "Interrupted"])
        self.assertEqual(target.read_bytes(), b"keep this print")
        self.assertEqual(list(self.out.iterdir()), [target])
        w.retry()
        self.wait()
        self.assertEqual([p.output_status for p in w.profiles.values()], ["Done", "Done"])
        with Image.open(target) as sheet:
            self.assertEqual(sheet.getpixel((60, 60)), (112, 52, 201))

    def test_interrupted_renderer_never_replays_writes_and_can_be_restarted(self):
        w = self.w
        self.queue(self.row(self.large_png()))
        renderer = w.workers.renderer
        self.out.mkdir()
        (self.out / "Mural_1.pdf").write_bytes(b"old")

        def lose_renderer(title, message):
            if title == "Replace existing files?":
                # Simulate transport failure after approval, before publication.
                renderer.pipe.close()
            return True

        w.confirm = lose_renderer
        w.export()
        self.wait()
        self.assertIn("renderer stopped", self.messages[-1][1])
        self.assertIsNone(renderer.process)
        self.assertEqual(w.profile.output_status, "Interrupted")
        self.assertEqual([p.read_bytes() for p in self.out.iterdir()], [b"old"])
        self.assertTrue(w.inspector.isEnabled())
        w.confirm = lambda *_: True
        w.retry()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertTrue((self.out / "Mural_1.pdf").exists())

    def test_child_creation_denied_uses_worker_thread_before_dispatch_only(self):
        w = self.w
        with patch.object(w.workers.renderer, "_start", side_effect=PermissionError("denied")), \
                self.assertLogs("artboard_cutter.gui", "WARNING"):
            w.add_files([self.large_png()])
            self.wait()
            self.assertFalse(w.canvas.image.isNull())
            self.queue(self.row(self.root / "Mural.png"))
            w.export()
            self.wait()
        self.assertIsNone(w.workers.renderer.process)
        self.assertEqual(w.profile.output_status, "Done")
        self.assertEqual(sorted(f.name for f in self.out.iterdir()), ["Mural_1.pdf", "Mural_2.pdf"])

    def test_close_during_large_batch_checkpoints_unfinished_work_after_child_has_exited(self):
        w = self.w
        row = self.row(self.large_png(), panel_widths="130 130", height_mm="130", dpi="300",
                       export_format="TIFF")
        self.queue(self.row(self.png("First")), row, self.row(self.png("Next")))
        w.export()
        self.wait(lambda: row.output_status == "Processing")
        done = self.out / "First_1.pdf"
        written = done.read_bytes()
        self.assertFalse(w.close())
        self.wait(lambda: w._closed)
        self.assertIsNone(w.workers.renderer.process)
        restored = self.open_window()
        restored.startup()
        self.wait(window=restored)
        self.assertEqual(restored.directory, self.out)
        self.assertEqual([p.output_status for p in restored.profiles.values()], ["Done", "Cancelled", "Interrupted"])
        restored.retry()
        self.wait(window=restored)
        self.assertEqual([p.selected for p in restored.profiles.values()], [False, True, True])
        self.assertEqual(done.read_bytes(), written)
        self.assertTrue(all(p.output_status == "Done" for p in restored.profiles.values()))

    def test_large_raster_from_small_source_is_isolated_but_small_proof_stays_local(self):
        w = self.w
        self.queue(self.row())
        w.export()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertIsNone(w.workers.renderer.process)
        row = replace(w.profile, panel_widths="200", height_mm="190", dpi="300", export_format="TIFF",
                      output_status="Ready", raster_export_format="TIFF")
        self.queue(row)
        w.export()
        self.wait()
        self.assertEqual(w.profile.output_status, "Done")
        self.assertIsNotNone(w.workers.renderer.process)
        with Image.open(self.out / "Wall_1.tif") as sheet:
            self.assertGreater(sheet.width * sheet.height, 4_000_000)
