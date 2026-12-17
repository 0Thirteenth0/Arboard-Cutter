import shutil
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from tools import package_release as release


class ReleasePackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_snapshot_contains_build_inputs_and_excludes_local_artwork_and_state(self):
        snapshot = self.base / "source.zip"
        release.create_snapshot(release.ROOT, snapshot)
        with ZipFile(snapshot) as archive:
            names = set(archive.namelist())
            self.assertIn("artboard_cutter_gui_advanced.py", names)
            self.assertIn("src/artboard_cutter_core/lossless_png.py", names)
            self.assertIn("tests/test_release_package.py", names)
            self.assertIn("packaging_hooks/pre_find_module_path/hook-tkinter.py", names)
            self.assertIn("installer/version.iss", names)
            self.assertIn("tools/test_installer.ps1", names)
            self.assertIn("assets/artboard_cutter.ico", names)
            self.assertFalse(any(n.startswith(("ai_logs/", "build/", ".venv/", ".boss/", "release/")) for n in names))
            self.assertFalse(any(n.endswith((".pdf", ".ai", ".artboard-job", ".log", ".pyc")) for n in names))
            archive.extractall(self.base / "copy")
        release.check_snapshot(self.base / "copy", snapshot)
        (self.base / "copy" / "artboard_cutter.py").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "artboard_cutter.py"):
            release.check_snapshot(self.base / "copy", snapshot)

    def test_damaged_upstream_archive_is_refused(self):
        for name in release.UPSTREAM:
            (self.base / name).write_bytes(b"not upstream source")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            release.verify_upstream(self.base)

    def test_paths_outside_source_tree_are_not_added(self):
        root = self.base / "source"
        root.mkdir()
        for name in release.source_inputs(release.ROOT):
            dst = root / name
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(release.ROOT / name, dst)
        for name in ("private.ai", "tools/secret.json", "assets/client.png", "tests/local-debug.py"):
            (root / name).write_text("private", encoding="utf-8")
        self.assertEqual(release.source_inputs(root), release.source_inputs(release.ROOT))
