import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from artboard_cutter_gui_advanced import App, PreflightCancelled
from src.artboard_cutter_core import output_io
from src.artboard_cutter_core.errors import ExportCancelled, ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.output_io import OutputConflictError, StagedOutputSet
from src.artboard_cutter_core.profiles import ArtworkProfile
from src.artboard_cutter_core.workflow import PendingExportJob
from tests.helpers import make_grid_pdf


class OutputSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = SimpleNamespace(
            outdir_var=Mock(), log_print=Mock(), _profiles={}, _pending_import_paths=set()
        )
        self.app.outdir_var.get.return_value = str(self.root)
        confirm = patch("artboard_cutter_gui_advanced.messagebox.askyesno", return_value=True)
        self.confirm = confirm.start()
        self.addCleanup(confirm.stop)

    def job(self, name):
        source = self.root / f"{name}.pdf"
        make_grid_pdf(source, 100, 50)
        profile = ArtworkProfile(
            file_path=str(source), output_name=name, panel_widths="100", height_mm="50", selected=True
        )
        self.app._profiles[name] = profile
        return PendingExportJob(name, source, name, 0, App._validate_profile_for_export(None, profile))

    def test_blocks_queued_source_as_output_or_stale_even_if_unchecked(self):
        job = self.job("Wall")
        for suffix in ("1", "2"):
            with self.subTest(suffix=suffix):
                other = self.job("Wall_" + suffix)
                self.app._profiles[other.iid].selected = False
                original = other.source_path.read_bytes()
                with self.assertRaisesRegex(OutputConflictError, "source artwork"):
                    App._preflight_output_plan(self.app, self.root, [job])
                self.assertEqual(original, other.source_path.read_bytes())
                self.confirm.assert_not_called()
                del self.app._profiles[other.iid]
                other.source_path.unlink()

    def test_blocks_hard_link_to_source(self):
        job = self.job("Wall")
        alias = self.root / "Wall_1.pdf"
        try:
            alias.hardlink_to(job.source_path)
        except PermissionError as exc:
            self.skipTest(f"Host disallows creating the test hard link: {exc}")
        with self.assertRaisesRegex(OutputConflictError, "hard link"):
            App._preflight_output_plan(self.app, self.root, [job])

    def test_direct_export_cannot_overwrite_or_remove_own_source(self):
        for name in ("Wall_1", "Wall_2"):
            with self.subTest(name=name):
                source = self.job(name).source_path
                original = source.read_bytes()
                options = ExportOptions(
                    0, [100], 50, 0, 72, self.root, output_name="Wall", overwrite=True, cleanup_stale=True
                )
                with self.assertRaisesRegex(ExportError, "source artwork"):
                    process_file(source, options)
                self.assertEqual(source.read_bytes(), original)

    def test_pending_import_and_add_during_export_protect_sources(self):
        job = self.job("Wall")
        pending = self.root / "Wall_2.pdf"
        pending.write_bytes(b"artwork being imported")
        self.app._pending_import_paths.add(str(pending))
        with self.assertRaisesRegex(OutputConflictError, "source artwork"):
            App._preflight_output_plan(self.app, self.root, [job])
        self.app._pending_import_paths.clear()
        self.app._active_output_plans = App._preflight_output_plan(self.app, self.root, [job])
        with patch("artboard_cutter_gui_advanced.messagebox.showwarning") as warning:
            self.assertIsNone(App._add_file_item(self.app, str(pending)))
            warning.assert_called_once()
        self.assertEqual(pending.read_bytes(), b"artwork being imported")

    def test_preflight_accepts_lossless_unsigned_16_bit_tiff(self):
        import numpy as np
        import tifffile

        source = self.root / "16-bit.tif"
        profile = ArtworkProfile(
            file_path=str(source), panel_widths="8", height_mm="8", export_mode="Lossless PDF"
        )
        job = PendingExportJob("1", source, "16-bit", 0, App._validate_profile_for_export(None, profile))
        self.assertTrue(job.values.preserve_vectors)
        for extras in ((), ("unassalpha",), ("assocalpha",)):
            with self.subTest(extras=extras):
                pixels = np.zeros((8, 8, 3 + len(extras)), dtype=np.uint16)
                tifffile.imwrite(source, pixels, photometric="rgb", extrasamples=extras)
                self.assertIn("1", App._preflight_output_plan(self.app, self.root, [job]))
        tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="unspecified")
        with self.assertRaisesRegex(ValueError, "tagged alpha"):
            App._preflight_output_plan(self.app, self.root, [job])

    def test_preflight_blocks_unsupported_depth_before_overwrite_approval(self):
        import numpy as np
        import tifffile

        source = self.root / "float.tif"
        tifffile.imwrite(source, np.zeros((8, 8, 3), dtype=np.float32), photometric="rgb")
        previous = self.root / "float_1.pdf"
        previous.write_bytes(b"previous output")
        profile = ArtworkProfile(
            file_path=str(source), panel_widths="8", height_mm="8", export_mode="PDF Preserve"
        )
        job = PendingExportJob("1", source, "float", 0, App._validate_profile_for_export(None, profile))
        with self.assertRaisesRegex(ValueError, "32-bit TIFF"):
            App._preflight_output_plan(self.app, self.root, [job])
        self.confirm.assert_not_called()
        self.assertEqual(previous.read_bytes(), b"previous output")

    def test_ambiguous_8bit_channels_never_fall_back_to_generic_conversion(self):
        import numpy as np
        import tifffile

        source = self.root / "extra.tif"
        profile = ArtworkProfile(
            file_path=str(source), panel_widths="8", height_mm="8", export_mode="Lossless PDF"
        )
        job = PendingExportJob("1", source, "extra", 0, App._validate_profile_for_export(None, profile))
        for big in (False, True):
            for photo, n in (("minisblack", 1), ("rgb", 3), ("separated", 4)):
                for tags in (("unspecified",), ("unassalpha", "unassalpha")):
                    with self.subTest(big=big, photo=photo, extras=tags):
                        pixels = np.zeros((8, 8, n + len(tags)), dtype=np.uint8)
                        pixels[:, :, -1] = np.arange(8) * 35
                        tifffile.imwrite(source, pixels, photometric=photo, bigtiff=big, extrasamples=tags)
                        with self.assertRaisesRegex(ValueError, "tagged alpha"):
                            App._preflight_output_plan(self.app, self.root, [job])
                        with self.assertRaisesRegex(ExportError, "tagged alpha"):
                            process_file(source, ExportOptions(0, [8], 8, 0, 72, self.root, preserve_vectors=True))
        self.confirm.assert_not_called()
        self.assertFalse((self.root / "extra_1.pdf").exists())

    def test_batch_approval_does_not_cover_later_files(self):
        jobs = [self.job("A"), self.job("B")]
        (self.root / "A_1.pdf").write_bytes(b"approved")
        plans = App._preflight_output_plan(self.app, self.root, jobs)
        later = self.root / "B_1.pdf"
        extra = self.root / "B_2026.pdf"
        later.write_bytes(b"new")
        extra.write_bytes(b"unrelated")
        with self.assertRaisesRegex(ExportError, "appeared during export"):
            process_file(jobs[1].source_path, ExportOptions(
                0, [100], 50, 0, 72, self.root, output_plan=plans["B"], overwrite=True, cleanup_stale=True
            ))
        self.assertEqual(later.read_bytes(), b"new")
        self.assertEqual(extra.read_bytes(), b"unrelated")

    def test_never_rescans_for_unapproved_deletions(self):
        final = self.root / "A_1.pdf"
        stale = self.root / "A_2.pdf"
        stale.write_bytes(b"old")
        with StagedOutputSet([final], overwrite=True, cleanup_stale=True) as outputs:
            later = self.root / "A_2026.pdf"
            later.write_bytes(b"unrelated")
            outputs.stage_paths[0].write_bytes(b"good")
            outputs.commit()
        self.assertFalse(stale.exists())
        self.assertEqual(later.read_bytes(), b"unrelated")
        self.assertEqual(final.read_bytes(), b"good")

    def test_changed_approved_files_abort_before_install(self):
        final, stale = self.root / "A_1.pdf", self.root / "A_2.pdf"
        for target in (final, stale):
            with self.subTest(target=target):
                final.write_bytes(b"old")
                stale.write_bytes(b"extra")
                with StagedOutputSet([final], overwrite=True, cleanup_stale=True) as outputs:
                    outputs.stage_paths[0].write_bytes(b"export")
                    target.write_bytes(b"updated after approval")
                    with self.assertRaisesRegex(OutputConflictError, "changed after preflight"):
                        outputs.commit()
                self.assertEqual(target.read_bytes(), b"updated after approval")
                self.assertTrue(stale.exists() and final.exists())

    def test_same_size_edits_with_preserved_timestamp_survive_publication(self):
        first, extra = self.root / "A_1.pdf", self.root / "A_2.pdf"
        for target in (first, extra):
            with self.subTest(target=target):
                first.write_bytes(b"old")
                extra.write_bytes(b"old")
                with StagedOutputSet([first], overwrite=True, cleanup_stale=True) as outputs:
                    outputs.stage_paths[0].write_bytes(b"replacement")
                    original = target.stat()
                    target.write_bytes(b"NEW")
                    os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
                    with self.assertRaisesRegex(OutputConflictError, "changed"):
                        outputs.commit()
                self.assertEqual(target.read_bytes(), b"NEW")
                self.assertEqual((extra if target == first else first).read_bytes(), b"old")
                self.assertEqual(set(self.root.iterdir()), {first, extra})

    def test_failure_restores_replaced_and_extra_files(self):
        first, second, extra = (self.root / f"A_{i}.pdf" for i in range(1, 4))
        first.write_bytes(b"first")
        extra.write_bytes(b"extra")
        with StagedOutputSet([first, second], overwrite=True, cleanup_stale=True) as outputs:
            for path in outputs.stage_paths:
                path.write_bytes(b"new")

            def install(source, destination):
                if destination == second:
                    raise OSError("simulated install failure")
                source.rename(destination)

            with (
                patch("src.artboard_cutter_core.output_io._install_new", side_effect=install),
                self.assertRaisesRegex(OSError, "install failure"),
            ):
                outputs.commit()
        self.assertEqual(first.read_bytes(), b"first")
        self.assertEqual(extra.read_bytes(), b"extra")
        self.assertEqual(set(self.root.iterdir()), {first, extra})

    def test_edit_or_cancellation_before_last_install_restores_all_prior_files(self):
        first, second, extra = (self.root / f"late_{i}.pdf" for i in range(1, 4))
        for path in (first, second, extra):
            path.write_bytes(path.name.encode())
        install_new = output_io._install_new
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                cancelled = threading.Event()
                with StagedOutputSet([first, second], overwrite=True, cleanup_stale=True) as outputs:
                    for stage in outputs.stage_paths:
                        stage.write_bytes(b"verified")
                        outputs.snapshot_for_verification(stage)

                    def install(source, destination, *, cancel=cancel, outputs=outputs, cancelled=cancelled):
                        install_new(source, destination)
                        if source == outputs.stage_paths[0]:
                            if cancel:
                                cancelled.set()
                            else:
                                last = outputs.stage_paths[1]
                                info = last.stat()
                                last.write_bytes(b"tampered")
                                os.utime(last, ns=(info.st_atime_ns, info.st_mtime_ns))

                    with (
                        patch.object(output_io, "_install_new", side_effect=install),
                        self.assertRaises(ExportCancelled if cancel else OutputConflictError),
                    ):
                        outputs.commit(cancel_check=cancelled.is_set)
                self.assertEqual(set(self.root.iterdir()), {first, second, extra})
                for path in (first, second, extra):
                    self.assertEqual(path.read_bytes(), path.name.encode())

    def test_rollback_preserves_same_size_edit_to_a_published_panel(self):
        install_new = output_io._install_new
        for existing in (False, True):
            with self.subTest(existing=existing):
                first = self.root / f"wall-{existing}_1.pdf"
                second = self.root / f"wall-{existing}_2.pdf"
                if existing:
                    first.write_bytes(b"prior output")
                with StagedOutputSet([first, second], overwrite=True) as outputs:
                    for path in outputs.stage_paths:
                        path.write_bytes(b"staged")

                    def fail_after_edit(source, destination, *, first=first, second=second):
                        if destination == second:
                            info = first.stat()
                            first.write_bytes(b"edited")
                            os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns))
                            raise OSError("second installation failed")
                        install_new(source, destination)

                    with (
                        patch.object(output_io, "_install_new", side_effect=fail_after_edit),
                        self.assertRaises((OutputConflictError, OSError)) as error,
                    ):
                        outputs.commit()
                self.assertTrue(first.is_file())
                self.assertEqual(first.read_bytes(), b"edited")
                self.assertIsInstance(error.exception, OutputConflictError)
                self.assertIn("Preserved concurrent changes", str(error.exception))
                self.assertIn(str(first), str(error.exception))
                self.assertFalse(second.exists())
                if existing:
                    backup = outputs._backup_paths[0]
                    self.assertEqual(backup.read_bytes(), b"prior output")
                    self.assertIn(str(backup), str(error.exception))

    def test_prompt_identifies_every_change_and_decline_aborts(self):
        job = self.job("Wall")
        names = [f"Wall_{i}.pdf" for i in range(1, 15)]
        for name in names:
            (self.root / name).write_bytes(b"old")
        self.confirm.side_effect = [True, True, False]
        with self.assertRaises(PreflightCancelled):
            App._preflight_output_plan(self.app, self.root, [job])
        messages = "\n".join(call.args[1] for call in self.confirm.call_args_list)
        self.assertIn("Replace  Wall_1.pdf", messages)
        for name in names[1:]:
            self.assertIn("Delete  " + name, messages)
        self.assertTrue(all((self.root / name).read_bytes() == b"old" for name in names))
