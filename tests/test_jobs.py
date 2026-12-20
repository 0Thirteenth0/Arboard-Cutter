import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from artboard_cutter_gui_advanced import App
from src.artboard_cutter_core.jobs import (
    is_job_file_path,
    load_job,
    save_job,
    startup_job_path,
)
from src.artboard_cutter_core.output_io import OutputConflictError
from src.artboard_cutter_core.profiles import ArtworkProfile


class JobFileTests(unittest.TestCase):
    def test_pending_count_requires_a_reader_that_will_block_the_old_layout(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "pending.artboard-job"
            profile = ArtworkProfile(str(Path(td) / "art.pdf"), panel_widths="25 25", height_mm="15")
            for draft, version in (("4", 2), ("", 2), (None, 1)):
                with self.subTest(draft=draft):
                    profile.pending_panel_count = draft
                    save_job(path, [profile])
                    self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], version)
                    self.assertEqual(load_job(path)[0].pending_panel_count, draft)

    def test_saving_a_job_cannot_replace_artwork_even_after_dialog_confirmation(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "original.pdf"
            source.write_bytes(b"%PDF-original")
            pending = Path(td) / "importing.artboard-job"
            pending.write_bytes(b"pending artwork")
            app = SimpleNamespace(
                _profiles={"1": ArtworkProfile(str(source))}, _pending_import_paths={str(pending)},
                _export_running=False, _save_selected_profile_settings=lambda: None, status_var=Mock(),
            )
            for destination in (source, pending):
                with (
                    self.subTest(path=destination),
                    patch("artboard_cutter_gui_advanced.filedialog.asksaveasfilename", return_value=str(destination)),
                    patch("artboard_cutter_gui_advanced.messagebox.showerror"),
                ):
                    App.on_save_job(app)
                    self.assertEqual(destination.read_bytes(), b"%PDF-original" if destination == source else b"pending artwork")

    def test_writer_rejects_non_job_paths_and_queued_source_aliases(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            job = root / "source.artboard-job"
            job.write_bytes(b"queued source")
            profiles = [ArtworkProfile(str(root / "other" / ".." / job.name))]
            with self.assertRaisesRegex(ValueError, "artboard-job"):
                save_job(root / "unrelated.pdf", profiles)
            with self.assertRaises(OutputConflictError):
                save_job(job, profiles)
            self.assertEqual(job.read_bytes(), b"queued source")
            self.assertEqual(list(root.iterdir()), [job])

    def test_writer_rejects_hard_link_to_source(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "source.ai"
            source.write_bytes(b"source artwork")
            alias = Path(td) / "alias.artboard-job"
            try:
                alias.hardlink_to(source)
            except PermissionError as exc:
                self.skipTest(f"Host disallows creating the test hard link: {exc}")
            with self.assertRaises(OutputConflictError):
                save_job(alias, [ArtworkProfile(str(source))])
            self.assertTrue(alias.samefile(source))
            self.assertEqual(source.read_bytes(), b"source artwork")

    def test_legacy_and_current_job_files_can_be_updated(self):
        with tempfile.TemporaryDirectory() as td:
            for name in ("wall.artboard-job.json", "wall.ARTBOARD-JOB"):
                path = Path(td) / name
                save_job(path, [ArtworkProfile("old.pdf")])
                save_job(path, [ArtworkProfile("new.pdf")])
                self.assertEqual(load_job(path)[0].file_path, "new.pdf")

    def test_startup_job_path_accepts_new_and_legacy_extensions(self):
        self.assertEqual(
            startup_job_path([r"C:\Artwork Jobs\wall.artboard-job"]),
            Path(r"C:\Artwork Jobs\wall.artboard-job"),
        )
        self.assertEqual(
            startup_job_path([r"C:\Artwork Jobs\legacy.artboard-job.json"]),
            Path(r"C:\Artwork Jobs\legacy.artboard-job.json"),
        )
        self.assertIsNone(startup_job_path(["--self-test", r"C:\Artwork Jobs\notes.json"]))
        self.assertTrue(is_job_file_path("WALL.ARTBOARD-JOB"))

    def test_non_object_job_json_is_rejected_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.artboard-job.json"
            path.write_text("[]", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "invalid Artboard Cutter job"):
                load_job(path)

    def test_job_round_trip_preserves_queue_profile_settings(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "wall.artboard-job"
            original = ArtworkProfile(
                file_path="C:/Artwork/wall.pdf",
                output_name="Lobby Wall",
                source_page_index=2,
                source_page_count=4,
                panel_widths="100 100 100",
                height_mm="240",
                bleed_mm="5",
                overlap_mm="10",
                dpi="300",
                color_mode="CMYK",
                export_format="TIFF",
                selected=True,
            )
            save_job(path, [original])

            loaded = load_job(path)

            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0], original)
            self.assertEqual(list(path.parent.glob(f".{path.name}.*.tmp")), [])

    def test_invalid_job_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.json"
            path.write_text(json.dumps({"version": 999, "profiles": []}), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Unsupported or invalid"):
                load_job(path)

    def test_inconsistent_page_index_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad-page.json"
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "profiles": [
                            {"file_path": "source.pdf", "output_name": "source", "source_page_index": 2, "source_page_count": 1}
                        ],
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "source page values"):
                load_job(path)

    def test_non_boolean_selection_state_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad-selection.json"
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "profiles": [{"file_path": "source.pdf", "output_name": "source", "selected": "false"}],
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "selected must"):
                load_job(path)

    def test_invalid_original_dimension_type_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad-dimension.json"
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "profiles": [{"file_path": "source.pdf", "original_width_mm": "not-a-number"}],
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "original_width_mm"):
                load_job(path)


if __name__ == "__main__":
    unittest.main()
