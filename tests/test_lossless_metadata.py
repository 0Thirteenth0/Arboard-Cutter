"""Direct stream checks for PNG metadata and legacy TIFF callers."""

import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core.errors import ExportCancelled, ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.lossless_png import (
    inspect_lossless_png,
    inspect_raster_png,
    png_orientation,
    png_profile,
    read_lossless_png,
)
from src.artboard_cutter_core.pdf_io import checked_png_page, open_pdf_robust
from src.artboard_cutter_core.vector_export import export_artboards_vector_uniform


def _chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def _large_profile(rgb):
    # Extend a real working profile with a large private data tag.
    directory = bytearray(rgb[128:132 + int.from_bytes(rgb[128:132], "big") * 12])
    for i in range(8, len(directory), 12):
        directory[i:i + 4] = (int.from_bytes(directory[i:i + 4], "big") + 12).to_bytes(4, "big")
    directory[:4] = (int.from_bytes(directory[:4], "big") + 1).to_bytes(4, "big")
    tag = b"data" + bytes(1_200_008)
    offset = len(rgb) + 12
    size = (offset + len(tag)).to_bytes(4, "big")
    return (
        size + rgb[4:84] + bytes(16) + rgb[100:128] + directory + struct.pack(">4sII", b"tesT", offset, len(tag))
        + rgb[128 + len(directory):] + tag
    )


class LosslessMetadataTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.png = self.root / "art.png"
        self.profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        self.image = Image.new("RGB", (144, 72), (63, 128, 234))
        self.image.save(self.png)
        self.original = self.png.read_bytes()

    def export(self, source):
        options = ExportOptions(
            0, [50.8], 25.4, 0, 72, self.root, preserve_vectors=True, overwrite=True, vector_fit_mode="width",
        )
        return process_file(source, options).output_paths[0]

    def test_malformed_profile_fails_before_publishing(self):
        panel = self.export(self.png)
        previous = panel.read_bytes()
        compressed = zlib.compress(self.profile)
        for payload in (b"not compressed", compressed[:-1], compressed + b"x", zlib.compress(b"")):
            with self.subTest(size=len(payload)):
                icc = _chunk(b"iCCP", b"test\x00\x00" + payload)
                self.png.write_bytes(self.original[:33] + icc + self.original[33:])
                with self.assertRaisesRegex(ExportError, "ICC profile"):
                    self.export(self.png)
                self.assertEqual(panel.read_bytes(), previous)

    def test_profile_without_red_curve_fails_for_both_native_formats(self):
        broken = self.profile.replace(b"rTRC", b"xxxx")
        self.image.save(self.png, icc_profile=broken)
        tiff = self.root / "art.tif"
        tifffile.imwrite(tiff, np.asarray(self.image), photometric="rgb", iccprofile=broken)
        for source in (self.png, tiff):
            with self.subTest(source=source.suffix), self.assertRaisesRegex(ExportError, "ICC profile"):
                self.export(source)
        self.assertFalse(list(self.root.glob("*.pdf")))

    def test_large_profile_survives_exactly_and_inflation_is_bounded(self):
        profile = _large_profile(self.profile)
        self.image.save(self.png, icc_profile=profile)
        self.assertEqual(png_profile(self.png), profile)
        self.assertEqual(inspect_lossless_png(self.png).icc_profile, profile)
        with fitz.open(self.export(self.png)) as doc:
            image = doc[0].get_images()[0][0]
            ref = doc.xref_get_key(image, "ColorSpace")[1].split()[1]
            self.assertEqual(doc.xref_stream(int(ref)), profile)
            self.assertEqual(doc.xref_stream(image), self.image.tobytes())
        with (
            patch("src.artboard_cutter_core.lossless_png._MAX_PROFILE_BYTES", 1_000_000),
            self.assertRaisesRegex(ValueError, "ICC profile.*exceeds"),
        ):
            inspect_lossless_png(self.png)

    def test_unitless_density_keeps_pixel_aspect(self):
        for unit in (0, 1):
            with self.subTest(unit=unit):
                chunk = _chunk(b"pHYs", struct.pack(">IIB", 2000, 1000, unit))
                self.png.write_bytes(self.original[:33] + chunk + self.original[33:])
                with fitz.open(self.export(self.png)) as doc:
                    self.assertEqual(doc[0].rect, fitz.Rect(0, 0, 144, 144))

    def test_unitless_tiff_preserves_relative_density_in_preview_and_width_fit(self):
        source = self.root / "aspect.tif"
        samples = np.full((50, 100, 3), (123, 456, 789), dtype=np.uint16)
        for ratio, height in (((2, 1), 144), ((600, 300), 144), ((1, 2), 36), ((72, 72), 72)):
            with self.subTest(ratio=ratio):
                tifffile.imwrite(source, samples, photometric="rgb", resolution=ratio, resolutionunit="NONE")
                with open_pdf_robust(source) as doc:
                    rect = doc.load_page(0).rect
                    self.assertAlmostEqual(rect.height / rect.width, height / 144)
                    if ratio[0] == ratio[1]:
                        self.assertEqual(rect.width, 75)
                with fitz.open(self.export(source)) as doc:
                    self.assertEqual(doc[0].rect, fitz.Rect(0, 0, 144, height))
                    image = doc[0].get_images()[0][0]
                    self.assertEqual(doc.xref_stream(image), samples.astype(">u2").tobytes())

    def test_conflicting_tiff_ink_count_cannot_replace_existing_cmyk_panel(self):
        source = self.root / "separated.tif"
        samples = np.full((50, 100, 4), 321, dtype=np.uint16)
        tifffile.imwrite(source, samples, photometric="separated", extratags=[(334, "H", 1, 4, False)])
        output = self.export(source)
        previous = output.read_bytes()
        tifffile.imwrite(source, samples, photometric="separated", extratags=[(334, "H", 1, 3, False)])
        for preserve in (True, False):
            with self.subTest(lossless=preserve):
                options = ExportOptions(0, [50.8], 25.4, 0, 72, self.root, preserve_vectors=preserve, overwrite=True)
                with self.assertRaisesRegex(ExportError, "CMYK inks"):
                    process_file(source, options)
                self.assertEqual(output.read_bytes(), previous)

    def test_bad_icc_crc_is_rejected_and_orientation_checks_skip_icc_bytes(self):
        chunk = _chunk(b"iCCP", b"test\x00\x00" + zlib.compress(self.profile))
        damaged = chunk[:-1] + bytes([chunk[-1] ^ 1])
        self.png.write_bytes(self.original[:33] + damaged + self.original[33:])
        self.assertEqual(png_orientation(self.png), 1)
        with self.assertRaisesRegex(ValueError, "ICC profile"):
            inspect_lossless_png(self.png)

    def test_raster_rejects_corrupt_png_pixels_and_profiles_before_replacing_output(self):
        opts = ExportOptions(0, [50.8], 25.4, 0, 72, self.root, export_fmt="tiff", overwrite=True)
        panel, = process_file(self.png, opts).output_paths
        previous = panel.read_bytes()
        compressed = zlib.compress((b"\0" + b"\xff\x00\x00" * 144) * 72)
        profile = _chunk(b"iCCP", b"test\x00\x00" + zlib.compress(self.profile))
        chunks = {
            "broken checksum": _chunk(b"IDAT", compressed)[:-4] + bytes(4),
            "broken payload": _chunk(b"IDAT", compressed[:-1] + bytes([compressed[-1] ^ 1])),
            "incomplete stream": _chunk(b"IDAT", compressed[:-2]),
            "missing rows": _chunk(b"IDAT", zlib.compress(b"\0" * (144 * 3 + 1))),
            "bad filter": _chunk(b"IDAT", zlib.compress((b"\x05" + bytes(144 * 3)) * 72)),
            "bad transparency": _chunk(b"tRNS", b"\0") + _chunk(b"IDAT", compressed),
            "unknown critical chunk": _chunk(b"TEST", b"") + _chunk(b"IDAT", compressed),
            "broken profile": profile[:-4] + bytes(4) + _chunk(b"IDAT", compressed),
        }
        for label, data in chunks.items():
            with self.subTest(label=label):
                self.png.write_bytes(self.original[:33] + data + _chunk(b"IEND", b""))
                with self.assertRaisesRegex(ExportError, "PNG"):
                    process_file(self.png, opts)
                self.assertEqual(panel.read_bytes(), previous)

    def test_adam7_split_across_individual_bytes_and_cancellable(self):
        header = _chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 3, 8, 0, 0, 0, 1))
        # A 3x3 square skips the two passes that start at x=4 or y=4.
        encoded = zlib.compress(bytes([0, 1, 0, 3, 0, 7, 9, 0, 2, 0, 8, 0, 4, 5, 6]))
        chunks = b"".join(_chunk(b"IDAT", bytes([n])) for n in encoded)
        self.png.write_bytes(self.original[:8] + header + chunks + _chunk(b"IEND", b""))
        with self.assertRaises(ExportCancelled):
            inspect_raster_png(self.png, cancel_check=lambda: True)
        side = 3 * 25.4 / 72
        opts = ExportOptions(0, [side], side, 0, 72, self.root, export_fmt="tiff")
        panel, = process_file(self.png, opts).output_paths
        np.testing.assert_array_equal(tifffile.imread(panel)[:, :, 0], np.arange(1, 10).reshape(3, 3))

    def test_indexed_png_requires_a_complete_palette(self):
        header = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 1, 3, 0, 0, 0))
        data = _chunk(b"IDAT", zlib.compress(b"\0\0")) + _chunk(b"IEND", b"")
        for palette in (b"", _chunk(b"PLTE", b"abcde"), _chunk(b"PLTE", b"abc" * 3)):
            self.png.write_bytes(self.original[:8] + header + palette + data)
            with self.subTest(palette=palette), self.assertRaisesRegex(ValueError, "palette"):
                inspect_raster_png(self.png)
            with self.subTest(palette=palette), self.assertRaisesRegex(ValueError, "palette"):
                inspect_lossless_png(self.png)

    def test_raster_ignores_padding_after_the_zlib_checksum_inside_idat(self):
        payload = zlib.compress((bytes([0]) + bytes([42]) * (144 * 3)) * 72)
        source = self.original[:33] + _chunk(b"IDAT", payload + bytes(6)) + _chunk(b"IEND", b"")
        self.png.write_bytes(source)
        with open_pdf_robust(self.png) as doc, checked_png_page(doc.load_page(0), self.png) as (page, _):
            self.assertEqual(page.get_pixmap().pixel(5, 5), (42, 42, 42))
        opts = ExportOptions(0, [50.8], 25.4, 0, 72, self.root, export_fmt="tiff")
        panel, = process_file(self.png, opts).output_paths
        self.assertTrue((tifffile.imread(panel) == 42).all())
        self.assertEqual(self.png.read_bytes(), source)

    def test_missing_palette_entry_cannot_be_silently_replaced_by_black(self):
        palette = _chunk(b"PLTE", bytes((32, 146, 220)))
        for depth in (1, 2, 4, 8):
            header = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, depth, 3, 0, 0, 0))
            body = zlib.compress(bytes((0, 1 << (8 - depth))))
            self.png.write_bytes(self.original[:8] + header + palette + _chunk(b"IDAT", body) + _chunk(b"IEND", b""))
            for lossless in (False, True):
                with self.subTest(depth=depth, lossless=lossless), self.assertRaisesRegex(ExportError, "palette"):
                    process_file(self.png, ExportOptions(0, [25.4], 25.4, 0, 72, self.root,
                                                         preserve_vectors=lossless, overwrite=True))
        self.assertFalse(list(self.root.glob("*.pdf")))

    def test_short_palette_with_valid_indexes_keeps_large_profile_and_alpha(self):
        profile = _large_profile(self.profile)
        image = Image.new("P", (8, 8))
        image.putpalette(bytes([11, 12, 13, 78, 89, 90]))
        image.putpixel((7, 7), 1)
        image.save(self.png, icc_profile=profile, transparency=0, bits=8)
        self.assertEqual(inspect_raster_png(self.png)[0], profile)
        spec, _, blocks = read_lossless_png(self.png, 0)
        self.assertEqual(spec.icc_profile, profile)
        _, block = next(blocks())
        np.testing.assert_array_equal(block[7, 7], (78, 89, 90, 255))
        np.testing.assert_array_equal(block[0, 0], (11, 12, 13, 0))

    def test_png_with_early_exif_still_requires_a_complete_end_chunk(self):
        exif = Image.Exif()
        exif[274] = 1
        self.image.save(self.png, exif=exif)
        self.png.write_bytes(self.png.read_bytes()[:-4])
        for lossless in (False, True):
            with self.subTest(lossless=lossless), self.assertRaisesRegex(ExportError, "PNG"):
                process_file(self.png, ExportOptions(0, [50.8], 25.4, 0, 72, self.root,
                                                     preserve_vectors=lossless, overwrite=True))

    def test_raster_budget_is_checked_before_pixel_decode(self):
        with (
            patch("src.artboard_cutter_core.lossless_png.imagecodecs.png_decode") as decode,
            self.assertRaisesRegex(ValueError, "too large"),
        ):
            read_lossless_png(self.png, 0, max_pixels=144 * 72 - 1)
        decode.assert_not_called()

    def test_orientation_and_animation_checks_survive_metadata_reader(self):
        exif = Image.Exif()
        exif[274] = 6
        self.image.save(self.png, exif=exif)
        self.assertEqual(png_orientation(self.png), 6)
        with self.assertRaisesRegex(ValueError, "orientation"):
            inspect_lossless_png(self.png)
        late_exif = _chunk(b"eXIf", exif.tobytes()[6:])
        self.png.write_bytes(self.original[:-12] + late_exif + self.original[-12:])
        self.assertEqual(png_orientation(self.png), 6)
        self.image.save(self.png, save_all=True, append_images=[Image.new("RGB", self.image.size)])
        with self.assertRaisesRegex(ValueError, "single-frame"):
            inspect_lossless_png(self.png)

    def test_legacy_document_paths_preserve_original_tiff_depth_and_profile(self):
        source = self.root / "image.tiff"
        samples = np.random.default_rng(7).integers(0, 65536, (72, 144, 3), dtype=np.uint16)
        tifffile.imwrite(source, samples, photometric="rgb", iccprofile=self.profile)
        args = ([50.8], 25.4, 0, 0, "shared", "out", self.root)
        for opener in (fitz.open, open_pdf_robust):
            with self.subTest(opener=opener.__name__), opener(source) as doc:
                panel, = export_artboards_vector_uniform(doc, *args, overwrite=True)
                with fitz.open(panel) as pdf:
                    image = pdf[0].get_images()[0]
                    self.assertEqual(image[4], 16)
                    self.assertEqual(pdf.xref_stream(image[0]), samples.astype(">u2").tobytes())
                    ref = pdf.xref_get_key(image[0], "ColorSpace")[1].split()[1]
                    self.assertEqual(pdf.xref_stream(int(ref)), self.profile)
        with fitz.open("tiff", source.read_bytes()) as doc, self.assertRaisesRegex(ValueError, "original TIFF"):
            export_artboards_vector_uniform(doc, *args, overwrite=True)
