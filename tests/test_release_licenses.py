import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.collect_licenses import collect_licenses, is_license_file


class ReleaseLicenseTests(unittest.TestCase):
    def test_recognizes_notices_and_embedded_license_directories(self):
        for name in ('pkg.dist-info/licenses/LICENSE', 'pkg/COPYING',
                     'pkg/NOTICE.md', 'pkg/licenses/PATENTS-rav1e'):
            self.assertTrue(is_license_file(Path(name)), name)
        self.assertFalse(is_license_file(Path('pkg/license_check.py')))

    def test_collects_installed_runtime_notices_without_absolute_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'licenses'
            manifest = collect_licenses(target)
            self.assertTrue((target / 'Python' / 'LICENSE.txt').is_file())
            self.assertTrue((target / 'Qt' / 'lgpl-3.0.txt').is_file())
            self.assertNotIn('tkinterdnd2', manifest['distributions'])
            self.assertIn('PySide6-Essentials', manifest['distributions'])
            self.assertIn('shiboken6', manifest['distributions'])
            self.assertIn('PyMuPDF', manifest['distributions'])
            self.assertEqual(manifest['distributions']['PyMuPDF']['version'], '1.28.2')
            expected = {'manifest.json', *manifest['runtime_files']}
            self.assertIn('Qt/gpl-3.0.txt', expected)
            self.assertIn('Qt/lgpl-3.0.txt', expected)
            for entry in manifest['distributions'].values():
                self.assertTrue(entry['files'])
                expected.update(entry['files'])
                for relative in entry['files']:
                    self.assertFalse(Path(relative).is_absolute())
                    self.assertTrue((target / relative).is_file())
            self.assertEqual(json.loads((target / 'manifest.json').read_text()), manifest)
            self.assertEqual(expected, {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()})
            self.assertEqual(collect_licenses(target), manifest)

    def test_unexpected_files_do_not_enter_a_rebuilt_license_package(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'licenses'
            target.mkdir()
            extra = target / 'leftover.txt'
            extra.write_bytes(b'old build')
            with self.assertRaisesRegex(RuntimeError, 'leftover.txt'):
                collect_licenses(target)
            self.assertEqual(extra.read_bytes(), b'old build')
            self.assertFalse((target / 'manifest.json').exists())

    def test_notice_links_do_not_reference_old_application_downloads(self):
        from src.artboard_cutter_core.version import APP_VERSION

        root = Path(__file__).resolve().parents[1]
        notice = (root / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
        versions = re.findall(r'ArtboardCutter-([0-9.]+)-(?:Source|Licenses)\.zip', notice)
        self.assertTrue(all(version == APP_VERSION for version in versions), versions)

    def test_missing_dependency_notices_fail_the_build(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch('tools.collect_licenses.metadata.files', return_value=[]),
            self.assertRaisesRegex(RuntimeError, 'No license'),
        ):
            collect_licenses(Path(directory) / 'licenses')

    def test_installer_and_executable_include_legal_notices(self):
        root = Path(__file__).resolve().parents[1]
        installer = (root / 'installer' / 'ArtboardCutter.iss').read_text()
        spec = (root / 'ArtboardCutter.spec').read_text()
        for name in ('LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md'):
            self.assertIn(name, installer)
            self.assertIn(name, spec)
        self.assertIn('build\\qt\\licenses', installer)
        self.assertIn('build/qt/licenses', spec)

    def test_executable_bundles_dynamically_imported_tiff_decoders(self):
        root = Path(__file__).resolve().parents[1]
        spec = (root / 'ArtboardCutter.spec').read_text()

        for codec in ('imcd', 'jpeg8', 'jpeg2k', 'jpegxl', 'jpegxr', 'lerc',
                      'lzma', 'png', 'webp', 'zlib', 'zstd', 'deflate'):
            with self.subTest(codec=codec):
                self.assertIn(f'imagecodecs._{codec}', spec)


if __name__ == '__main__':
    unittest.main()
