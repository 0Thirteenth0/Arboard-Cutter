"""Standalone adapter tests, runnable without Qt or the production GUI."""

import os
import re
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core.errors import ExportCancelled
from src.artboard_cutter_core.units import pt_to_mm
from src.artboard_cutter_ui.backend import (
    SAMPLE_PATH,
    export_document,
    load_document,
    validate,
)


class DesktopBackendTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "Output"
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger"))

    def test_bundled_sample_matches_published_panels(self):
        document = load_document(SAMPLE_PATH)
        self.assertEqual(document.image.size, (1600, 806))
        profile = document.profile
        self.assertFalse(document.lossless_error)
        self.assertAlmostEqual(profile.original_width_mm, 3020, places=3)
        self.assertAlmostEqual(profile.original_height_mm, 1520, places=3)
        options = validate(profile)
        self.assertEqual(options.widths_mm, [1000, 1000, 1000])
        self.assertEqual((options.bleed_mm, options.overlap_mm, options.overlap_mode), (10, 40, "shared"))
        self.assertTrue(options.preserve_vectors and options.overlap_marks)
        self.assertEqual(options.overlap_mark_opacity, 20)
        paths = export_document(profile, self.output, lambda: False)
        self.assertEqual(len(paths), 3)
        for i, path in enumerate(paths, 1):
            self.assertEqual(path.name, f"Harbor_{i}.pdf")
            with fitz.open(path) as pdf:
                self.assertEqual(pdf.page_count, 1)
                page = pdf[0]
                self.assertAlmostEqual(pt_to_mm(page.rect.width), 1040 if i == 2 else 1030, places=3)
                self.assertAlmostEqual(pt_to_mm(page.rect.height), 1520, places=3)
                pix = page.get_pixmap(matrix=fitz.Matrix(.1, .1))
                with Image.open(SAMPLE_PATH.parents[1] / "screenshots" / f"harbor-{i}.png") as expected:
                    self.assertEqual((pix.width, pix.height), expected.size)
                    self.assertTrue(pix.samples == expected.convert("RGB").tobytes(), path.name)

    def test_selected_page_keeps_its_natural_size_and_content(self):
        path = self.root / "Pages.pdf"
        with fitz.open() as pdf:
            pdf.new_page(width=144, height=72).insert_text((8, 16), "First")
            pdf.new_page(width=288, height=72).insert_text((8, 16), "Second")
            pdf.save(path)
        profile = load_document(path, 1).profile
        self.assertEqual((profile.source_page_index, profile.source_page_count), (1, 2))
        options = validate(profile)
        self.assertAlmostEqual(options.widths_mm[0], 101.6)
        self.assertAlmostEqual(options.height_mm, 25.4)
        target, = export_document(profile, self.output, lambda: False)
        with fitz.open(target) as pdf:
            self.assertEqual(pdf[0].get_text().strip(), "Second")
        for index in (-1, 2):
            with self.assertRaisesRegex(ValueError, "Choose a page"):
                load_document(path, index)

    def test_only_bundled_sample_receives_preset_and_source_changes_block_export(self):
        path = self.root / SAMPLE_PATH.name
        shutil.copyfile(SAMPLE_PATH, path)
        profile = load_document(path).profile
        self.assertEqual(len(validate(profile).widths_mm), 1)
        before = path.stat()
        path.write_bytes(path.read_bytes().replace(b"%PDF", b"!PDF"))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(RuntimeError, "Source changed"):
            export_document(profile, self.output, lambda: False)
        self.assertFalse(self.output.exists())

    def test_cancellation_and_collisions_never_replace_user_files(self):
        profile = load_document(SAMPLE_PATH).profile
        with self.assertRaises(ExportCancelled):
            export_document(profile, self.output, lambda: True)
        self.assertFalse(self.output.exists())
        self.output.mkdir()
        files = {self.output / f"Harbor_{i}.pdf": bytes([i]) for i in (2, 4)}
        for path, data in files.items():
            path.write_bytes(data)
        with self.assertRaisesRegex(FileExistsError, "Harbor_2.pdf"):
            export_document(profile, self.output, lambda: False)
        self.assertEqual({p: p.read_bytes() for p in self.output.iterdir()}, files)

    def test_raster_formats_read_pixels_from_original_artwork(self):
        path = self.root / "Stripe.png"
        image = Image.new("RGB", (120, 60), "red")
        image.paste("blue", (60, 0, 120, 60))
        image.save(path)
        document = load_document(path)
        document.image.paste("white", (0, 0, *document.image.size))
        for fmt, extension in (("TIFF", ".tif"), ("JPG", ".jpg"), ("PDF", ".pdf")):
            with self.subTest(fmt=fmt):
                profile = replace(document.profile, export_mode="Raster", export_format=fmt, dpi="72")
                target, = export_document(profile, self.output, lambda: False)
                self.assertEqual(target.suffix, extension)
                with fitz.open(target) as pdf:
                    pix = pdf[0].get_pixmap()
                    self.assertGreater(pix.pixel(pix.width // 4, pix.height // 2)[0], 220)
                    self.assertGreater(pix.pixel(3 * pix.width // 4, pix.height // 2)[2], 220)

    def test_unsupported_native_layout_does_not_silently_fall_back(self):
        path = self.root / "Palette.tif"
        Image.new("P", (32, 32)).save(path)
        document = load_document(path)
        self.assertIn("TIFF", document.lossless_error)
        self.assertFalse(validate(document.profile).preserve_vectors)
        document.profile.export_mode = "PDF Preserve"
        with self.assertRaisesRegex(ValueError, "TIFF"):
            export_document(document.profile, self.output, lambda: False)
        self.assertFalse(self.output.exists())

    def test_lossless_export_keeps_original_16_bit_premultiplied_tiff_and_icc(self):
        path = self.root / "Print.tif"
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        alpha = np.linspace(0, 65535, 40 * 24, dtype=np.uint16).reshape(24, 40)
        rgba = np.stack((alpha, alpha // 2, alpha // 3, alpha), axis=2)
        tifffile.imwrite(path, rgba, photometric="rgb", extrasamples="assocalpha", iccprofile=icc)
        document = load_document(path)
        self.assertFalse(document.lossless_error)
        self.assertEqual(document.image.mode, "RGB")
        target, = export_document(document.profile, self.output, lambda: False)
        with fitz.open(target) as pdf:
            display, = pdf[0].get_images()
            # The display image is straight alpha. The embedded alternate
            # holds the original premultiplied values, including its own mask.
            alternates = pdf.xref_get_key(display[0], "Alternates")[1]
            original = int(re.search(r"/Image\s+(\d+)\s+0\s+R", alternates)[1])
            mask = int(pdf.xref_get_key(original, "SMask")[1].split()[0])
            color_space = pdf.xref_get_key(original, "ColorSpace")[1]
            profile = int(re.search(r"/ICCBased\s+(\d+)\s+0\s+R", color_space)[1])
            self.assertEqual(pdf.xref_get_key(original, "BitsPerComponent"), ("int", "16"))
            self.assertEqual(pdf.xref_stream(original), rgba[:, :, :3].astype(">u2").tobytes())
            self.assertEqual(pdf.xref_stream(mask), alpha.astype(">u2").tobytes())
            self.assertEqual(pdf.xref_stream(profile), icc)

    def test_raster_preflight_rejects_unachievable_dpi_before_writing(self):
        profile = replace(load_document(SAMPLE_PATH).profile, export_mode="Raster", export_format="JPG", dpi="2400")
        with patch("src.artboard_cutter_ui.backend.process_file") as writer, self.assertRaisesRegex(ValueError, "DPI"):
            export_document(profile, self.output, lambda: False)
        writer.assert_not_called()
        self.assertEqual(list(self.output.iterdir()), [])

    def test_controls_validate_without_file_io_or_hidden_rounding(self):
        profile = load_document(SAMPLE_PATH).profile
        profile.panel_widths = "333.3333333333333 666.6666666666667"
        profile.overlap_mode = "Left"
        profile.overlap_mm = ""
        with patch("pathlib.Path.open", side_effect=AssertionError("I/O during validation")):
            options = validate(profile)
            self.assertEqual(options.widths_mm, [333.3333333333333, 666.6666666666667])
            self.assertEqual((options.overlap_mode, options.overlap_mm), ("left", 20))
            for invalid in (
                {"height_mm": "nan"}, {"panel_widths": "1 1"}, {"bleed_mm": "-1"},
                {"overlap_mark_opacity": "100.5"}, {"pending_panel_count": "4"},
                {"export_mode": "Raster", "dpi": "0"},
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    validate(replace(profile, **invalid))
