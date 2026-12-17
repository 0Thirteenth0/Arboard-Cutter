"""End-to-end queue, source revision, cancellation, and legacy CLI regression cases."""

import json
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

import artboard_cutter as cli
import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core import illustrator_integration as illustrator
from src.artboard_cutter_core.jobs import load_job, save_job
from src.artboard_cutter_core.output_io import FileRevision, OutputPlan, StagedOutputSet
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.source_state import source_revision
from tests.helpers import make_grid_pdf
from tests.test_queue_safety import QueueWindowTestCase


class PreflightTests(QueueWindowTestCase):
    def test_large_drop_queues_imports_and_reports_worker_start_failure(self):
        app = self.window()
        other = self.root / "other.pdf"
        other.write_bytes(self.source.read_bytes())
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("out of threads")) as start:
            app._add_file_item(str(self.source))
            app._add_file_item(str(other))
            self.assertEqual(start.call_count, 1)
            for _ in range(2):
                app._handle_export_event(app._export_events.get_nowait())
        self.assertFalse(app._pending_import_paths)
        self.assertIsNone(app._active_import)
        self.assertEqual([row.output_status for row in app._profiles.values()], ["Probe failed"] * 2)

    def test_replaced_source_refreshes_dimensions_and_requires_approval(self):
        for saved in (True, False):
            with self.subTest(saved_job=saved):
                app = self.window()
                make_grid_pdf(self.source, 100, 60)
                profile, = create_artwork_profiles(self.source, export_mode="PDF Preserve")
                profile.selected = True
                job = self.root / "poster.artboard-job"
                if saved:
                    save_job(job, [profile])
                else:
                    app._insert_imported_profiles(str(self.source), [profile], None, {})
                new = self.root / "updated.pdf"
                make_grid_pdf(new, 60, 100)
                new.replace(self.source)
                if saved:
                    self.assertTrue(app.load_job_path(job))
                with patch.object(gui.messagebox, "askyesno", side_effect=[True, False]) as confirm:
                    app.on_start()
                self.assertEqual([call.args[0] for call in confirm.call_args_list],
                                 ["Source artwork changed", "Non-uniform artwork stretch"])
                self.assertIn("166.7% / Y 60.0%", confirm.call_args.args[1])
                current, = app._profiles.values()
                self.assertAlmostEqual(current.original_width_mm, 60, places=3)
                self.assertAlmostEqual(current.original_height_mm, 100, places=3)
                self.assertAlmostEqual(float(current.panel_widths), 100, places=3)
                self.assertFalse(app._export_running)
                self.assertFalse((self.root / "output/wall_1.pdf").exists())
                self.close(app)

    def test_worker_start_failure_restores_retry_and_close(self):
        app = self.window()
        iid = self.insert(app, "poster")
        start = threading.Thread.start

        def fail_export(worker):
            if worker is app._export_thread:
                raise RuntimeError("no worker")
            return start(worker)

        with (
            patch.object(threading.Thread, "start", fail_export),
            patch.object(gui.messagebox, "showerror") as dialog,
        ):
            app.on_start()
        self.assertIn("no worker", dialog.call_args.args[1])
        self.assertEqual(app._profiles[iid].output_status, "Interrupted")
        self.assertFalse(app._export_running)
        self.assertIsNone(app._export_thread)
        self.assertFalse(app._active_output_plans)
        self.assertEqual(load_job(app._recovery_path)[0].output_status, "Interrupted")
        with patch.object(app, "_close_cleanly") as close:
            app._on_close()
        close.assert_called_once()

    def test_hashing_is_cancellable_while_tk_remains_responsive(self):
        app = self.window()
        self.insert(app, "wall")
        existing = self.root / "output/wall_1.pdf"
        existing.parent.mkdir()
        existing.write_bytes(b"retain me")
        started = threading.Event()
        threads = []
        read = FileRevision.read

        def slow_read(path, **kwargs):
            if path == existing:
                threads.append(threading.current_thread())
                started.set()
                app._export_cancel_event.wait(3)
            return read(path, **kwargs)

        def cancel():
            if started.is_set():
                app.on_cancel_export()
            else:
                app.after(10, cancel)

        app.after(10, cancel)
        with patch.object(FileRevision, "read", side_effect=slow_read), patch.object(gui, "process_file") as export:
            app.on_start()
        self.assertTrue(threads)
        self.assertNotIn(threading.main_thread(), threads)
        self.assertFalse(app._export_running)
        self.assertIn("cancelled", app.status_var.get())
        export.assert_not_called()
        self.assertEqual(existing.read_bytes(), b"retain me")

    def test_edit_invalidates_completed_job_but_navigation_does_not(self):
        app = self.window()
        iid = self.insert(app, "poster")
        app._active_iid = iid
        app._load_profile_into_settings(iid)
        row = app._profiles[iid]
        row.output_status, row.validation_state = "Done", "valid"
        app._save_selected_profile_settings()
        self.assertEqual(row.output_status, "Done")
        app.widths_var.set("invalid")
        self.assertEqual((row.output_status, row.validation_state), ("Ready", "pending"))
        self.assertEqual(app.files_tree.set(iid, "status"), "Ready")

    def test_invalid_job_choices_do_not_replace_the_current_queue(self):
        app = self.window()
        iid = self.insert(app, "keep")
        path = self.root / "bad.artboard-job"
        for field, value in (("export_mode", "Lossless PFD"), ("color_mode", "CMKY"),
                             ("icc_mode", "Assgin"), ("export_format", "TFF")):
            with self.subTest(field=field), patch.object(gui.messagebox, "showerror") as error:
                path.write_text(json.dumps({"version": 1, "profiles": [{"file_path": str(self.source), field: value}]}))
                self.assertFalse(app.load_job_path(path))
                self.assertIn(field, error.call_args.args[1])
                self.assertEqual(list(app._profiles), [iid])
        path.write_text(json.dumps({"version": 1, "profiles": [{"file_path": str(self.source), "export_mode": "Vector"}]}))
        self.assertTrue(load_job(path)[0].preserve_vectors)


class OutputContractTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_source_changed_during_render_prevents_replacement(self):
        path = self.root / "prior.pdf"
        path.write_bytes(b"approved")
        src = self.root / "source.pdf"
        src.write_bytes(b"input")
        plan = replace(OutputPlan.capture([path], cleanup_stale=False), source=(src, source_revision(src)))
        with StagedOutputSet([path], overwrite=True, plan=plan) as outputs:
            outputs.stage_paths[0].write_bytes(b"new")
            src.write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "Source changed"):
                outputs.commit()
        self.assertEqual(path.read_bytes(), b"approved")

    def test_packaged_timeout_drops_late_results_and_bounds_outstanding_calls(self):
        release = threading.Event()
        finished = threading.Event()

        def blocked(*args, **kwargs):
            release.wait(3)
            finished.set()
            return ["late name"]

        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "platform", "win32"),
            patch.object(illustrator, "_get_illustrator_artboard_names_direct", side_effect=blocked) as lookup,
        ):
            try:
                for _ in range(2):
                    self.assertIsNone(illustrator.get_illustrator_artboard_names(Path("input.ai"), timeout_seconds=0.03))
                self.assertFalse(finished.is_set())
                lookup.assert_called_once()
            finally:
                release.set()
                self.assertTrue(finished.wait(2))
                with illustrator._packaged_lookup:
                    pass

    def test_cli_renders_each_25mm_panel_on_its_own_pixel_grid(self):
        source = self.root / "test.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=288, height=144)
            page.draw_rect((0, 0, 144, 144), color=None, fill=(1, 0, 0))
            page.draw_rect((144, 0, 288, 144), color=None, fill=(0, 1, 0))
            doc.save(source)
        args = ["crop", str(source), "--b", "0", "--h", "25.4", "--widths", "25", "25", "-o", str(self.root)]
        with patch.object(sys, "argv", args):
            cli.main()
        for index, color in enumerate(((255, 0, 0), (0, 255, 0)), 1):
            with fitz.open(self.root / f"test_{index}.pdf") as doc:
                image = fitz.Pixmap(doc, doc[0].get_images()[0][0])
                self.assertEqual((image.width, image.height), (295, 300))
                self.assertEqual(image.samples, bytes(color) * (295 * 300))

    def test_large_cli_job_is_bounded_before_first_raster(self):
        source = self.root / "billboard.pdf"
        make_grid_pdf(source, 100, 60)
        args = ["crop", str(source), "--b", "0", "--h", "2000", "--widths", *(["1000"] * 6), "-o", str(self.root)]
        with (
            patch.object(sys, "argv", args),
            patch.object(cli, "_render_crop", side_effect=RuntimeError("stop before allocation")) as render,
            self.assertRaisesRegex(RuntimeError, "stop before allocation"),
        ):
            cli.main()
        _, clip, width, height, _ = render.call_args.args
        self.assertAlmostEqual(clip.width * 25.4 / 72, 100 / 6, places=3)
        self.assertLessEqual(width * height, 150_000_000)
        self.assertFalse(list(self.root.glob("billboard_*.pdf")))
