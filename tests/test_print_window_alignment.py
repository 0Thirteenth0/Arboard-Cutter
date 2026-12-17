"""The selected encoder must not move artwork at window or strip boundaries."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core import raster_export
from src.artboard_cutter_core.export import ExportOptions, process_file


class PrintWindowAlignmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "test.png"
        self.profile = self.root / "sRGB.icc"
        self.profile.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())

    def export(self, fmt, height, mode):
        options = ExportOptions(
            0, [120 * 25.4 / 150], height * 25.4 / 150, 0, 150, self.root, export_fmt=fmt,
            overwrite=True, icc_mode=mode, icc_profile_path=str(self.profile),
        )
        output, = process_file(self.source, options).output_paths
        if fmt == "tiff":
            return tifffile.imread(output)
        with fitz.open(output) as pdf:
            xref = pdf[0].get_images()[0][0]
            return np.frombuffer(pdf.xref_stream(xref), np.uint8).reshape(height, 120, 3)

    def test_profiled_bitmap_thin_rule_keeps_full_ink_across_tiff_strips(self):
        artwork = np.full((1190, 120, 3), 255, np.uint8)
        artwork[16] = 0
        Image.fromarray(artwork).save(self.source, icc_profile=self.profile.read_bytes())
        pdf = self.export("pdf", 1156, "Embed only")
        self.assertEqual(pdf[16, 42, 0], 0)
        for rows in (127, 256, 320):
            with self.subTest(strip=rows), patch.object(raster_export, "TIFF_BAND_ROWS", rows):
                np.testing.assert_array_equal(self.export("tiff", 1156, "Embed only"), pdf)

    def test_large_panel_windowing_matches_between_tiff_and_pdf(self):
        # Simulate the same bounded draws as a wide print job without
        # allocating a full-size billboard in the test process.
        pixels = np.random.default_rng(51).integers(0, 256, (3006, 120, 3), np.uint8)
        Image.fromarray(pixels).save(self.source, icc_profile=self.profile.read_bytes())
        for mode in ("Off", "Embed only", "Convert"):
            with (
                self.subTest(mode=mode),
                patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 120 * 3 * 272),
            ):
                pdf = self.export("pdf", 2107, mode)
                self.assertGreater(pdf.max() - pdf.min(), 200)
                np.testing.assert_array_equal(self.export("tiff", 2107, mode), pdf)

    def test_profiled_bitmap_keeps_the_same_rows_in_unequal_panels_with_overlap(self):
        values = np.zeros((1190, 260, 3), np.uint8)
        values[:, :, 0] = np.arange(260) % 256
        values[:, :, 1] = np.arange(1190)[:, None] % 256
        values[:, :, 2] = np.arange(1190)[:, None] // 256
        Image.fromarray(values).save(self.source, icc_profile=self.profile.read_bytes())
        for mode in ("Embed only", "Convert"):
            options = ExportOptions(
                0.5, [14, 11], 114.6, 2, 254, self.root, export_fmt="tiff",
                overwrite=True, icc_mode=mode, icc_profile_path=str(self.profile),
            )
            with (
                self.subTest(mode=mode),
                patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 155 * 3 * 272),
            ):
                left, right = map(tifffile.imread, process_file(self.source, options).output_paths)
                self.assertEqual(left.shape, (1156, 155, 3))
                self.assertEqual(right.shape, (1156, 125, 3))
                np.testing.assert_array_equal(left[:, -20:], right[:, :20])
                self.assertEqual(left[0, -20, 0], 135)
