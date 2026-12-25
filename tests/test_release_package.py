import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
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
            self.assertIn("src/artboard_cutter_ui/window.py", names)
            for part in ("tick.svg", "look/icons/crop.svg", "look/icons/LICENSE", "look/fonts/Barlow-Regular.ttf", "look/fonts/OFL.txt"):
                self.assertIn(f"src/artboard_cutter_desk/{part}", names)
            self.assertIn("src/artboard_cutter_ui/render_process.py", names)
            self.assertIn("tests/test_qt_renderer.py", names)
            self.assertIn("tests/tk_reference.py", names)
            self.assertIn("tests/tk_style.py", names)
            self.assertIn("tools/ui_reference.py", names)
            self.assertIn("tools/compare_outputs.py", names)
            self.assertIn("src/artboard_cutter_core/batch.py", names)
            self.assertIn("docs/qt-migration.md", names)
            for view in ("studio", "manual", "led", "output"):
                self.assertIn(f"docs/screenshots/{view}-qt.png", names)
            for design in ("wave", "fold", "cut"):
                self.assertIn(f"assets/brand/{design}.svg", names)
            self.assertIn("docs/benchmarks/export-100.json", names)
            self.assertIn("docs/benchmarks/export-1000.json", names)
            self.assertIn("assets/licenses/lgpl-3.0.txt", names)
            self.assertIn("docs/examples/Harbor.pdf", names)
            self.assertFalse(any(n.startswith("packaging_hooks/") for n in names))
            self.assertIn("installer/version.iss", names)
            self.assertIn("installer/version_info.txt", names)
            self.assertIn("docs/update-manifest.example.json", names)
            self.assertIn("tools/test_installer.ps1", names)
            self.assertIn("assets/artboard_cutter.ico", names)
            self.assertFalse(any(n.startswith(("ai_logs/", "build/", ".venv/", ".boss/", "release/")) for n in names))
            self.assertFalse(any(n.endswith((".pdf", ".ai", ".artboard-job", ".log", ".pyc"))
                                 for n in names - {"docs/examples/Harbor.pdf"}))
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

    def test_mismatched_setup_or_portable_version_is_refused(self):
        # Changing the name of an old installer cannot make it the current release.
        fields = {"FileVersionMS": 0x10004, "ProductVersionMS": 0x10004,
                  "FileVersionLS": 0, "ProductVersionLS": 0}
        version_info = Mock()
        with (
            patch.object(release, "APP_VERSION", "1.4.0"),
            patch.dict("sys.modules", win32api=Mock(GetFileVersionInfo=version_info)),
        ):
            version_info.return_value = fields
            release.verify_binary_version(self.base / "ArtboardCutter.exe")
            for field in ("FileVersionMS", "ProductVersionMS", "FileVersionLS", "ProductVersionLS"):
                version_info.return_value = {**fields, field: fields[field] ^ 1}
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Expected 1.4.0"):
                    release.verify_binary_version(self.base / "ArtboardCutter-1.4.0-Setup.exe")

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
