"""Compare finished raster files against source samples and a full-frame control."""

import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import imagecodecs
import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core import raster_export
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.profiles import create_artwork_profiles
from tests.test_lossless_16bit import _bundled_profile


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def _pixels(path):
    if path.suffix == ".pdf":
        with fitz.open(path) as pdf:
            xref, _, width, height = pdf[0].get_images()[0][:4]
            return np.frombuffer(pdf.xref_stream(xref), np.uint8).reshape(height, width, -1)
    with Image.open(path) as image:
        return np.asarray(image)


class RasterPrecisionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.png = self.root / "print.png"
        self.srgb = self.root / "sRGB.icc"
        self.srgb.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())

    def export(self, source, width, height, fmt="tiff", panels=1, **kwargs):
        opts = ExportOptions(
            0, [width * 25.4 / 300 / panels] * panels, height * 25.4 / 300,
            0, 300, self.root / "out", export_fmt=fmt, overwrite=True, **kwargs,
        )
        return process_file(source, opts).output_paths

    def placed_pdf(self):
        path = self.root / "placed.pdf"
        with fitz.open() as doc, Image.open(self.png) as src:
            page = doc.new_page(width=src.width, height=src.height)
            page.insert_image(page.rect, filename=str(self.png))
            doc.save(path)
        return path

    def test_png_rgb_transparency_key_compares_all_sixteen_bits_before_icc(self):
        for key in [(18500, 8000, 41234), (0, 0, 0)]:
            pixels = np.full((32, 96, 3), key, np.uint16)
            pixels[:, 32:64, 0] += 1
            pixels[:, 64:] = [65535, 0, 0]
            raw = imagecodecs.png_encode(pixels)
            icc = _chunk(b"iCCP", b"sRGB\0\0" + zlib.compress(self.srgb.read_bytes()))
            transparency = _chunk(b"tRNS", struct.pack(">3H", *key))
            self.png.write_bytes(raw[:33] + icc + transparency + raw[33:])
            for fmt, mode in [("tiff", "Embed only"), ("pdf", "Convert"), ("jpg", "Embed only")]:
                with self.subTest(key=key, output=fmt, mode=mode):
                    out, = self.export(self.png, 96, 32, fmt, icc_mode=mode, icc_profile_path=str(self.srgb))
                    expected = [[255] * 3, [v >> 8 for v in key], [255, 0, 0]]
                    np.testing.assert_allclose(
                        _pixels(out)[16, [16, 48, 80]], expected, rtol=0, atol=2 if fmt == "jpg" else 0,
                    )

    def test_tiff_strip_size_cannot_remove_fine_rules_at_fractional_reductions(self):
        data = np.full((800, 300, 3), 255, np.uint8)
        data[[341, 685]] = 0
        data[50:80, :45] = 0
        Image.fromarray(data).save(self.png)
        for source in (self.png, self.placed_pdf()):
            control, = self.export(source, 300, 600, "pdf")
            expected = _pixels(control)
            self.assertEqual(np.flatnonzero(expected[:, 150, 0] < 128).tolist(), [256, 514])
            for rows in (127, 256, 300):
                with self.subTest(source=source.suffix, rows=rows), patch.object(raster_export, "TIFF_BAND_ROWS", rows):
                    output, = self.export(source, 300, 600)
                    with tifffile.TiffFile(output) as tif:
                        self.assertEqual(tif.pages[0].rowsperstrip, rows)
                        np.testing.assert_array_equal(tif.asarray(), expected)

    def test_tiff_guard_rows_and_partial_strips_do_not_change_the_rendered_grid(self):
        pixels = np.random.default_rng(12).integers(0, 256, (800, 300, 3), np.uint8)
        Image.fromarray(pixels).save(self.png)
        placed = self.placed_pdf()
        control, = self.export(placed, 300, 600, "pdf")
        expected = _pixels(control)
        # Force draws into windows of 256 interior rows with 8 rows of
        # overscan, and make the encoder consume different-sized strips.
        for rows in (113, 256, 269):
            with (
                self.subTest(rows=rows),
                patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 300 * 3 * 272),
                patch.object(raster_export, "TIFF_BAND_ROWS", rows),
            ):
                output, = self.export(placed, 300, 600)
                np.testing.assert_array_equal(_pixels(output), expected)

    def test_gray_16_alpha_is_composited_in_gray_before_conversion(self):
        data = np.full((32, 96, 2), [70 * 257, 70 * 257], np.uint16)
        data[:, :32, 1] = 0
        data[:, 64:, 1] = 65535
        raw = imagecodecs.png_encode(data)
        icc = _chunk(b"iCCP", b"gray\0\0" + zlib.compress(_bundled_profile(fitz.csGRAY)))
        self.png.write_bytes(raw[:33] + icc + raw[33:])
        out, = self.export(self.png, 96, 32, icc_mode="Convert", icc_profile_path=str(self.srgb))
        np.testing.assert_array_equal(_pixels(out)[16, [16, 48, 80]], [[255] * 3, [204] * 3, [70] * 3])

    def test_cmyk_assignment_keeps_the_default_black_separation(self):
        ink = self.root / "press.icc"
        ink.write_bytes(_bundled_profile(fitz.csCMYK))
        colors = np.zeros((32, 64, 3), np.uint8)
        colors[:, 32:] = (128, 128, 128)
        for ext in ("png", "jpg", "tiff"):
            with self.subTest(source=ext):
                src = self.root / f"input.{ext}"
                Image.fromarray(colors).save(src, icc_profile=self.srgb.read_bytes())
                output, = self.export(src, 64, 32, color_mode="CMYK")
                off = _pixels(output)
                output, = self.export(
                    src, 64, 32, color_mode="CMYK", icc_mode="Embed only", icc_profile_path=str(ink)
                )
                np.testing.assert_array_equal(_pixels(output), off)
                self.assertGreater(off[16, 16, 3], 0)
                with Image.open(output) as im:
                    self.assertEqual(im.info["icc_profile"], ink.read_bytes())

    def test_adjacent_bitmap_panels_have_no_neighboring_ink_in_the_blank_check(self):
        colors = np.zeros((300, 600, 3), np.uint8)
        colors[:, :300, 0] = 255
        colors[:, 300:, 1] = 255
        Image.fromarray(colors).save(self.png)
        for src in (self.png, self.placed_pdf()):
            for fmt in ("tiff", "jpg", "pdf"):
                with self.subTest(source=src.suffix, fmt=fmt):
                    panels = self.export(src, 600, 300, fmt, panels=2)
                    actual = np.concatenate([_pixels(path) for path in panels], axis=1)
                    np.testing.assert_allclose(actual, colors, rtol=0, atol=2 if fmt == "jpg" else 0)

    def test_oriented_png_import_preview_and_raster_agree(self):
        colors = np.zeros((36, 72, 3), np.uint8)
        colors[:18, :36, 0] = 255
        colors[:18, 36:, 1] = 255
        colors[18:, :36, 2] = 255
        corners = ("ABCD", "BADC", "DCBA", "CDAB", "ACBD", "CADB", "DBCA", "BDAC")
        palette = dict(zip("ABCD", colors[[1, 1, -2, -2], [1, -2, 1, -2]], strict=True))
        for orientation, order in enumerate(corners, 1):
            with self.subTest(orientation=orientation):
                exif = Image.Exif()
                exif[274] = orientation
                Image.fromarray(colors).save(self.png, exif=exif, dpi=(72, 72), icc_profile=self.srgb.read_bytes())
                w, h = (72, 36) if orientation < 5 else (36, 72)
                expected = [palette[key] for key in order]
                profile, = create_artwork_profiles(self.png)
                self.assertAlmostEqual(profile.original_width_mm, w * 25.4 / 72, places=2)
                self.assertAlmostEqual(profile.original_height_mm, h * 25.4 / 72, places=2)
                with open_pdf_robust(self.png) as doc:
                    pix = doc.load_page(0).get_pixmap(dpi=72)
                    self.assertEqual((pix.width, pix.height), (w, h))
                    preview = np.frombuffer(pix.samples, np.uint8).reshape(h, w, 3)
                    np.testing.assert_array_equal(preview[[1, 1, -2, -2], [1, -2, 1, -2]], expected)
                for mode in ("Off", "Convert", "Embed only"):
                    panels = self.export(
                        self.png, w, h, panels=2, icc_mode=mode, icc_profile_path=str(self.srgb)
                    )
                    actual = np.concatenate([_pixels(path) for path in panels], axis=1)
                    np.testing.assert_array_equal(actual[[1, 1, -2, -2], [1, -2, 1, -2]], expected)
