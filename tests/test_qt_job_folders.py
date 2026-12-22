"""Job-specific destinations stay separate from other clients and recovery files."""
import json
from unittest.mock import patch

from src.artboard_cutter_core.jobs import load_job, load_recovery_job, save_job
from tests.qt_case import DesktopCase


class JobFolderTests(DesktopCase):
    def test_legacy_job_opens_in_its_own_print_folder_and_exports_there(self):
        job = self.root / "Client A" / "Print" / "Artwork.artboard-job"
        save_job(job, [self.row()])
        before = job.read_bytes()
        w = self.w
        w.startup(job)
        self.wait()
        self.assertEqual(w.directory, job.parent)
        self.assertEqual(w.folder.text(), str(job.parent))
        self.assertEqual(job.read_bytes(), before)
        w.export()
        self.wait()
        self.assertEqual(sorted(f.name for f in job.parent.glob("*.pdf")), ["Wall_1.pdf", "Wall_2.pdf"])
        self.assertFalse(self.out.exists())
        self.assertEqual(job.read_bytes(), before)

    def test_save_as_and_resave_capture_independent_destinations(self):
        w = self.w
        self.queue()
        first = self.root / "Files" / "First.artboard-job"
        second = first.with_name("Second.artboard-job.json")
        prints = self.root / "客户 A" / "Finished"
        w.set_directory(prints)
        w.save_job_path(first)
        self.wait()
        self.assertFalse(prints.exists())
        self.assertEqual(json.loads(first.read_text())["output_dir"], str(prints))
        self.assertEqual(load_recovery_job(first)[1], "")
        self.assertEqual(load_job(first)[0].file_path, str(self.source))
        w.set_directory(self.out)
        with patch("src.artboard_cutter_ui.session.QFileDialog.getSaveFileName",
                   return_value=(str(second), "")):
            w.save_job_as()
            self.wait()
        changed = self.root / "Client B" / "New prints"
        w.set_directory(changed)
        w.save_button.click()
        self.wait()
        w.set_directory(None)
        for job, folder in ((first, prints), (second, changed)):
            w.load_job_path(job)
            self.wait()
            self.assertEqual(w.directory, folder)
            self.assertEqual(w.job_revision.path, job)
            self.assertFalse(folder.exists())
            w.session.checkpoint(w.snapshot())
            self.assertEqual(load_recovery_job(w.session.path)[1], str(folder))

    def test_cancel_or_invalid_load_preserves_active_folder_and_save_target(self):
        w = self.w
        self.queue()
        active = self.root / "Active.artboard-job"
        w.save_job_path(active)
        self.wait()
        other = self.root / "Other" / "Artwork.artboard-job"
        save_job(other, [self.row(self.png("New"))])
        w.confirm = lambda *_: False
        for corrupt in (False, True):
            if corrupt:
                other.write_text("invalid")
            w.load_job_path(other)
            self.wait()
            self.assertEqual(w.directory, self.out)
            self.assertEqual(w.job_revision.path, active)
            self.assertEqual(w.profile.file_path, str(self.source))

    def test_reopen_in_fresh_window_uses_saved_directory_in_preflight_and_prints(self):
        self.queue()
        job = self.root / "Files" / "Poster.artboard-job"
        self.w.save_job_path(job)
        self.wait()
        other = self.open_window()
        previous = self.root / "Another client"
        other.set_directory(previous)
        other.startup(job)
        self.wait(window=other)
        self.assertEqual(other.directory, self.out)
        self.assertFalse(self.out.exists())
        other.export()
        self.wait(window=other)
        self.assertTrue(any(str(self.out) in text for title, text in self.messages if title == "Export preflight"))
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["Wall_1.pdf", "Wall_2.pdf"])
        self.assertFalse(previous.exists())
        self.assertFalse(list(job.parent.glob("*.pdf")))

    def test_cleared_and_malformed_destinations_never_inherit_another_client(self):
        w = self.w
        self.queue()
        path = self.root / "Empty.artboard-job"
        w.set_directory(None)
        w.save_job_path(path)
        self.wait()
        data = json.loads(path.read_text())
        self.assertEqual(data["output_dir"], "")
        for value in ("", None, 42, "../other", str(self.out) + "\0bad", str(self.out) + "\nother"):
            with self.subTest(value=value):
                data["output_dir"] = value
                path.write_text(json.dumps(data))
                w.set_directory(self.out)
                w.load_job_path(path)
                self.wait()
                self.assertIsNone(w.directory)
                self.assertFalse(w.folder.text())
                with patch.object(w, "select_folder", return_value=False) as choose:
                    w.export()
                    choose.assert_called_once()
                self.assertFalse(self.out.exists())

    def test_switching_clients_repeatedly_restores_each_destination_and_selection(self):
        w = self.w
        self.queue(self.row(), self.row(self.png("Second"), selected=False))
        entries = []
        for index in range(4):
            job = self.root / "jobs" / f"Client {index}.artboard-job"
            folder = self.root / f"Client {index}" / "Print"
            w.set_directory(folder)
            w.pick_board(list(w.profiles)[index % 2])
            w.save_job_path(job)
            self.wait()
            entries.append((job, folder, index % 2))
        for job, folder, selected in entries * 4:
            w.load_job_path(job)
            self.wait()
            self.assertEqual(w.directory, folder)
            self.assertEqual(w.tree.checked, {list(w.profiles)[selected]})
            self.assertFalse(folder.exists())
