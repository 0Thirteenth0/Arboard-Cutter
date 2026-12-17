"""The legacy entry point must publish a complete approved set or leave files alone."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf as fitz


class CommandOutputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "wall.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            page.insert_text((10, 30), "artwork")
            doc.save(self.src)
        self.first = self.root / "wall_1.pdf"
        self.second = self.root / "wall_2.pdf"
        self.first.write_bytes(b"existing client artwork")

    def command(self, *args):
        cli = Path(__file__).resolve().parents[1] / "artboard_cutter.py"
        return subprocess.run(
            [sys.executable, cli, self.src, "--b", "0", "--h", "25.4", "--widths", "25.4", "25.4",
             "--dpi", "72", "-o", self.root, *args],
            capture_output=True, check=False, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def test_existing_files_require_explicit_approval(self):
        result = self.command()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.first.read_bytes(), b"existing client artwork")
        self.assertFalse(self.second.exists())
        self.assertIn(b"--overwrite", result.stderr)

    def test_invalid_dimensions_never_replace_a_panel(self):
        for args in (("--dpi", "0"), ("--dpi", "-72"), ("--b", "-3"),
                     ("--b", "5", "--widths", "-1"), ("--b", "5", "--h", "0")):
            with self.subTest(args=args):
                result = self.command("--overwrite", *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"Export failed", result.stderr)
                self.assertEqual(self.first.read_bytes(), b"existing client artwork")
                self.assertFalse(self.second.exists())

    def test_explicit_replacement_publishes_both_panels(self):
        result = self.command("--overwrite")
        self.assertEqual(result.returncode, 0, result.stderr)
        for panel in (self.first, self.second):
            with fitz.open(panel) as pdf:
                self.assertEqual(pdf[0].rect, fitz.Rect(0, 0, 72, 72))

    def test_command_renders_print_only_marks_and_omits_screen_notes(self):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            for x, flags in ((0, 0), (72, fitz.PDF_ANNOT_IS_PRINT | fitz.PDF_ANNOT_IS_NO_VIEW)):
                mark = page.add_rect_annot((x + 8, 8, x + 64, 64))
                mark.set_colors(fill=(1, 0, 0))
                mark.set_flags(flags)
                mark.update()
            doc.save(self.src)
        result = self.command("--overwrite")
        self.assertEqual(result.returncode, 0, result.stderr)
        with fitz.open(self.first) as left, fitz.open(self.second) as right:
            self.assertEqual(left[0].get_pixmap().pixel(36, 36), (255, 255, 255))
            self.assertEqual(right[0].get_pixmap().pixel(36, 36), (255, 0, 0))

    def test_late_conflict_preserves_the_whole_set(self):
        self.second.mkdir()
        for flags in ([], ["--overwrite"]):
            with self.subTest(flags=flags):
                self.assertNotEqual(self.command(*flags).returncode, 0)
                self.assertEqual(self.first.read_bytes(), b"existing client artwork")
                self.assertEqual(set(self.root.iterdir()), {self.src, self.first, self.second})
