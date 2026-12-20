"""Check the queue, the approved source and the actual file that reaches print."""

import logging
import os
import tempfile
import threading
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageCms

import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core import source_state
from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.jobs import save_job
from src.artboard_cutter_core.output_io import OutputPlan, StagedOutputSet
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.source_state import (
    PreviewRequest,
    SourcePage,
    source_revision,
)
from src.artboard_cutter_core.verification import verify_pdf_output
from tests.test_queue_safety import QueueWindowTestCase


def edit_in_place(path, data):
    before = path.stat()
    assert len(data) == before.st_size
    path.write_bytes(data)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


class SourceFingerprintTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "poster.pdf"
        self.path.write_bytes(b"red")

    def test_same_length_and_timestamp_edit_prevents_publication(self):
        target = self.root / "old.pdf"
        target.write_bytes(b"approved")
        plan = replace(OutputPlan.capture([target], cleanup_stale=False),
                       source=(self.path, source_revision(self.path)))
        with StagedOutputSet([target], plan=plan, overwrite=True) as outputs:
            outputs.stage_paths[0].write_bytes(b"new")
            edit_in_place(self.path, b"tan")
            with self.assertRaisesRegex(RuntimeError, "Source changed"):
                outputs.commit()
        self.assertEqual(target.read_bytes(), b"approved")

    def test_digest_can_be_cancelled_mid_read(self):
        self.path.write_bytes(b"x" * (3 * 1024 * 1024))
        calls = []

        def cancel():
            calls.append(True)
            if len(calls) == 2:
                raise gui.PreflightCancelled

        with self.assertRaises(gui.PreflightCancelled):
            source_revision(self.path, check_cancelled=cancel)

    def test_direct_export_pins_the_source_before_opening_it(self):
        path = self.root / "artwork.png"
        dest = self.root / "artwork_1.pdf"
        Image.new("RGB", (144, 72), "red").save(path, compress_level=0)
        changed = self.root / "changed.png"
        Image.new("RGB", (144, 72), "tan").save(changed, compress_level=0)
        dest.write_bytes(b"previous")
        opts = ExportOptions(0, [50.8], 25.4, 0, 72, self.root, overwrite=True, preserve_vectors=True)
        called = []

        def replace_after_read(*args, **kwargs):
            result = verify_pdf_output(*args, **kwargs)
            edit_in_place(path, changed.read_bytes())
            called.append(True)
            return result

        with (
            patch("src.artboard_cutter_core.lossless_tiff_pdf.verify_pdf_output", replace_after_read),
            self.assertRaisesRegex(ExportError, "Source changed"),
        ):
            process_file(path, opts)
        self.assertEqual(called, [True])
        self.assertEqual(dest.read_bytes(), b"previous")

    def test_reusing_a_plan_cannot_export_a_different_source(self):
        a = self.root / "one.png"
        b = self.root / "two.png"
        Image.new("RGB", (72, 72), "red").save(a)
        Image.new("RGB", (72, 72), "blue").save(b)
        dest = self.root / "print_1.pdf"
        dest.write_bytes(b"approved")
        plan = replace(OutputPlan.capture([dest], cleanup_stale=False), source=(a, source_revision(a)))
        opts = ExportOptions(0, [25.4], 25.4, 0, 72, self.root, output_name="print", output_plan=plan, overwrite=True)
        with self.assertRaisesRegex(ExportError, "source|Source"):
            process_file(b, opts)
        self.assertEqual(dest.read_bytes(), b"approved")


class QueueRevisionTests(QueueWindowTestCase):
    def test_missing_rows_loaded_from_job_or_recovery_are_retryable(self):
        row, = create_artwork_profiles(self.source)
        row.output_status, row.validation_state = "Done", "valid"
        job = self.root / "missing.artboard-job"
        save_job(job, [row])
        self.source.unlink()
        for recovered in (False, True):
            with self.subTest(recovered=recovered):
                app = self.window()
                if recovered:
                    app._restore_recovered_profiles([row])
                else:
                    self.assertTrue(app.load_job_path(job))
                loaded, = app._profiles.values()
                self.assertEqual(loaded.validation_state, "error")
                with patch.object(app, "on_start") as retry, patch.object(gui.messagebox, "showinfo"):
                    app.on_retry_failed()
                retry.assert_called_once()
                self.assertTrue(loaded.selected)
                self.close(app)

    def test_loaded_job_preserves_its_saved_digest_until_background_inspection(self):
        source = self.root / "small.tif"
        Image.new("RGB", (20, 10), "red").save(source)
        first, = create_artwork_profiles(source)
        first.selected = True
        job = self.root / "daily.artboard-job"
        save_job(job, [first])
        changed = self.root / "changed.tif"
        Image.new("RGB", (20, 10), "blue").save(changed)
        edit_in_place(source, changed.read_bytes())
        app = self.window()
        threads = []
        fingerprint = source_state._fingerprint

        def probe(*args):
            threads.append(threading.current_thread())
            return fingerprint(*args)

        with patch.object(source_state, "_fingerprint", side_effect=probe):
            self.assertTrue(app.load_job_path(job))
            restored, = app._profiles.values()
            self.assertEqual(first.source_revision, restored.source_revision)
            self.assertFalse(threads)
            with patch.object(gui.messagebox, "askyesno", return_value=False) as confirm:
                app.on_start()
            self.assertEqual(confirm.call_args.args[0], "Source artwork changed")
            self.assertEqual(len(threads), 1)
            self.assertNotIn(threading.main_thread(), threads)
            self.assertNotEqual(restored.source_revision, first.source_revision)

    def test_missing_after_success_becomes_retryable_and_only_available_jobs_start(self):
        app = self.window()
        good = self.insert(app, "ok")
        gone = self.insert(app, "gone")
        app._profiles[gone].file_path = str(self.root / "gone.pdf")
        for row in app._profiles.values():
            row.output_status, row.validation_state = "Done", "valid"
        with patch.object(app, "_launch_export") as launch:
            app.on_start()
        self.assertEqual([job.iid for job in launch.call_args.args[0]], [good])
        self.assertEqual(set(launch.call_args.args[1]), {good})
        self.assertEqual(app.files_tree.set(gone, "status"), "Error")
        self.assertEqual(app._profiles[gone].validation_state, "error")
        app._handle_export_event(("job_state", good, "Done", "valid"))
        app._handle_export_event(("done", 1, 0, self.root))
        with patch.object(app, "on_start") as retry:
            app.on_retry_failed()
        retry.assert_called_once()
        self.assertFalse(app._profiles[good].selected)
        self.assertTrue(app._profiles[gone].selected)

    def test_declining_to_skip_missing_sources_stops_the_whole_batch(self):
        app = self.window()
        good = self.insert(app, "ok")
        gone = self.insert(app, "gone")
        app._profiles[gone].file_path = str(self.root / "gone.pdf")
        with patch.object(gui.messagebox, "askyesno", return_value=False), patch.object(app, "_launch_export") as launch:
            app.on_start()
        launch.assert_not_called()
        self.assertEqual(app._profiles[good].output_status, "Ready")
        self.assertEqual(app._profiles[gone].output_status, "Error")
        self.assertFalse(app._export_running)

    def test_imported_source_edited_in_place_is_confirmed_on_preflight(self):
        app = self.window()
        source = self.root / "print.tif"
        other = self.root / "other.tif"
        Image.new("RGB", (72, 36), "red").save(source)
        Image.new("RGB", (72, 36), "blue").save(other)
        profile, = create_artwork_profiles(source)
        profile.selected = True
        app._insert_imported_profiles(str(source), [profile], None, {})
        edit_in_place(source, other.read_bytes())
        threads = []

        def probe(*args, **kwargs):
            threads.append(threading.current_thread())
            return source_revision(*args, **kwargs)

        with (
            patch.object(source_state, "source_revision", side_effect=probe),
            patch.object(gui.messagebox, "askyesno", return_value=False) as question,
        ):
            app.on_start()
        self.assertEqual(question.call_args.args[0], "Source artwork changed")
        self.assertTrue(threads)
        self.assertNotIn(threading.main_thread(), threads)

    def test_preview_accepted_during_export_refreshes_reset_size(self):
        app = self.window()
        iid = self.insert(app, "other", selected=False)
        app.on_tree_select()
        app._set_export_busy(True)
        req = PreviewRequest(iid, self.source, 0, SourcePage("new", 25.4, 76.2, 1))
        app._preview_request = req
        app._handle_export_event(("preview_ready", req, None, None))
        app._set_export_busy(False)
        app.on_reset_size()
        self.assertEqual((app.widths_var.get(), app.height_var.get()), ("25.4", "76.2"))

    def test_deferred_preview_does_not_downgrade_newer_fingerprint_or_done_state(self):
        app = self.window()
        iid = self.insert(app, "pending")
        app.on_tree_select()
        app._set_export_busy(True)
        stamp = source_state.source_stamp(self.source)
        req = PreviewRequest(iid, self.source, 0, SourcePage(stamp, 100, 60, 1))
        app._preview_request = req
        app._handle_export_event(("preview_ready", req, None, None))
        row = app._profiles[iid]
        approved = source_revision(self.source)
        row.refresh_source(SourcePage(approved, 100, 60, 1))
        app._handle_export_event(("job_state", iid, "Done", "valid"))
        app._set_export_busy(False)
        self.assertEqual((row.output_status, row.source_revision), ("Done", approved))

    def test_convert_reuses_the_approved_profile_after_file_changes(self):
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger", return_value=logging.getLogger()))
        app = self.window()
        profile = self.root / "printer.icc"
        approved = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        profile.write_bytes(approved)
        for name in ("a", "b"):
            row, = create_artwork_profiles(self.source, icc_mode="Convert", icc_profile_path=str(profile),
                                           export_format="TIFF", dpi="72")
            row.output_name, row.selected = name, True
            app._insert_imported_profiles(str(self.source), [row], None, {})
        original = gui.process_file

        def switch_profile(*args, **kwargs):
            result = original(*args, **kwargs)
            profile.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes())
            return result

        with patch.object(gui, "process_file", side_effect=switch_profile):
            app.on_start()
            app._export_thread.join(5)
            self.assertFalse(app._export_thread.is_alive())
        for name in ("a", "b"):
            with Image.open(self.root / f"output/{name}_1.tif") as image:
                self.assertEqual(image.info.get("icc_profile"), approved)

    def test_small_high_dpi_queue_has_accessible_commands_and_actions(self):
        init = tk.Tk.__init__

        def scale(widget, *args, **kwargs):
            init(widget, *args, **kwargs)
            previous = widget.tk.call("tk", "scaling")
            self.addCleanup(widget.tk.call, "tk", "scaling", previous)
            widget.tk.call("tk", "scaling", 2.5 * 4 / 3)

        with (
            patch.object(tk.Tk, "__init__", scale),
            patch.object(gui, "work_areas", return_value=[(0, 0, 1366, 768)]),
        ):
            app = self.window()
        app.geometry("1321x658")
        app.deiconify()
        iid = self.insert(app, "poster")
        app.update()
        app._show_drawer("queue")
        app.update()
        tree = app.files_tree
        self.assertEqual(tree.xview(), (0.0, 1.0))
        x, y, width, height = tree.bbox(iid, "actions")
        self.assertLessEqual(x + width, tree.winfo_width())
        self.assertLessEqual(y + height, tree.winfo_height())
        self.assertTrue(app._queue_more.winfo_ismapped())
        menu = app._queue_more.nametowidget(app._queue_more.cget("menu"))
        names = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)]
        self.assertIn("Remove", names)
        self.assertIn("Clear", names)
        for control in (app._drawer_toggle, app.theme_combo, app._queue_more):
            self.assertGreaterEqual(control.winfo_width(), control.winfo_reqwidth())
        app._set_export_busy(True)
        self.assertTrue(app._queue_more.instate(["disabled"]))
        app._set_export_busy(False)
        menu.invoke(names.index("Clear"))
        self.assertFalse(app._profiles)
