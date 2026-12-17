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

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.lossless_png import (
    inspect_lossless_png,
    png_orientation,
    png_profile,
    read_lossless_png,
)
from src.artboard_cutter_core.pdf_io import open_pdf_robust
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

    def test_bad_icc_crc_is_rejected_and_orientation_checks_skip_icc_bytes(self):
        chunk = _chunk(b"iCCP", b"test\x00\x00" + zlib.compress(self.profile))
        damaged = chunk[:-1] + bytes([chunk[-1] ^ 1])
        self.png.write_bytes(self.original[:33] + damaged + self.original[33:])
        self.assertEqual(png_orientation(self.png), 1)
        with self.assertRaisesRegex(ValueError, "ICC profile"):
            inspect_lossless_png(self.png)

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
