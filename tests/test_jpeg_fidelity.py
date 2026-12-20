"""JPEG lossless output keeps the original DCT stream and the entire input profile."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageOps

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.output_io import StagedOutputSet
from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.vector_export import export_artboards_vector_uniform
from tests.test_lossless_16bit import _bundled_profile
from tests.test_pdf_pixel_grid import _poppler
from tests.test_transparency_rendering import _PDFTOPPM, _render_mupdf, _render_poppler


class JpegFidelityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "photo.jpg"
        self.opts = ExportOptions(0, [50.8], 25.4, 0, 72, self.root / "out", preserve_vectors=True, overwrite=True)

    def make_jpeg(self, mode, orientation, *, profile=None):
        channels = 4 if mode == "CMYK" else 3
        data = np.random.default_rng(59).integers(0, 256, (72, 144, channels), np.uint8)
        exif = Image.Exif()
        exif[274] = orientation
        image = Image.frombytes(mode, (144, 72), data.tobytes())
        image.save(self.src, icc_profile=profile, exif=exif, dpi=(72, 72), subsampling=0, quality=95)
        with Image.open(self.src) as im:
            return np.asarray(ImageOps.exif_transpose(im))

    def test_multisegment_cmyk_profile_and_original_inks_reach_all_outputs(self):
        icc = _bundled_profile(fitz.csCMYK)
        self.assertGreater(len(icc), 2 * 65519)
        for orientation in (1, 6):
            with self.subTest(orientation=orientation):
                expected = self.make_jpeg("CMYK", orientation, profile=icc)
                h, w = expected.shape[:2]
                opts = replace(self.opts, widths_mm=[w * 25.4 / 72], height_mm=h * 25.4 / 72)
                path, = process_file(self.src, opts).output_paths
                with fitz.open(path) as doc:
                    image = doc[0].get_images()[0][0]
                    self.assertEqual(doc.xref_stream_raw(image), self.src.read_bytes())
                    cs = doc.xref_get_key(image, "ColorSpace")[1]
                    if cs.endswith(" R"):
                        cs = doc.xref_object(int(cs.split()[0]))
                    embedded = doc.xref_stream(int(cs.strip("[] ").split()[1]))
                    self.assertEqual(len(embedded), len(icc))
                    self.assertEqual(embedded, icc)
                    pix = doc[0].get_pixmap(colorspace=fitz.csCMYK)
                    np.testing.assert_array_equal(np.frombuffer(pix.samples, np.uint8).reshape(h, w, 4), expected)
                with open_pdf_robust(self.src) as doc:
                    pix = doc.load_page(0).get_pixmap(colorspace=fitz.csCMYK)
                    np.testing.assert_array_equal(np.frombuffer(pix.samples, np.uint8).reshape(h, w, 4), expected)
                raster = replace(opts, export_fmt="tiff", preserve_vectors=False, color_mode="CMYK")
                path, = process_file(self.src, raster).output_paths
                np.testing.assert_array_equal(tifffile.imread(path), expected)

    def test_native_resolution_across_all_eight_exif_orientations(self):
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                expected = self.make_jpeg("RGB", orientation)
                h, w = expected.shape[:2]
                opts = replace(self.opts, widths_mm=[w * 25.4 / 144] * 2, height_mm=h * 25.4 / 72)
                for panel, path in enumerate(process_file(self.src, opts).output_paths):
                    reference = expected[:, panel * (w // 2):(panel + 1) * (w // 2)]
                    # JPEG decoder rounding can differ by one level.
                    np.testing.assert_allclose(_render_mupdf(path), reference, rtol=0, atol=1)
                    if _PDFTOPPM:
                        np.testing.assert_allclose(_render_poppler(path), reference, rtol=0, atol=2)

    def test_document_callers_retain_the_full_profile_and_can_keep_their_document_open(self):
        icc = _bundled_profile(fitz.csCMYK)
        self.make_jpeg("CMYK", 6, profile=icc)
        for memory in (False, True):
            doc = fitz.open("jpeg", self.src.read_bytes()) if memory else fitz.open(self.src)
            with self.subTest(memory=memory), doc:
                path, = export_artboards_vector_uniform(doc, [25.4], 50.8, 0, 0, "shared", "job", self.root, overwrite=True)
                self.assertEqual(doc.page_count, 1)
                with fitz.open(path) as pdf:
                    self.assertTrue(any(
                        pdf.xref_is_stream(xref) and pdf.xref_stream(xref) == icc for xref in range(1, pdf.xref_length())
                    ))

    def test_fitting_at_fractional_point_sizes_does_not_blur_aligned_jpeg_panels(self):
        rows, cols = np.indices((96, 256))
        pixels = np.repeat(((rows + cols) % 2 * 255).astype(np.uint8)[:, :, None], 3, axis=2)
        for orientation in (1, 6):
            exif = Image.Exif()
            exif[274] = orientation
            Image.fromarray(pixels).save(self.src, exif=exif, quality=100, dpi=(254, 254))
            with Image.open(self.src) as image:
                expected = np.asarray(ImageOps.exif_transpose(image))
            h, w = expected.shape[:2]
            for fit in ("width", "height"):
                opts = replace(self.opts, widths_mm=[w / 40] * 4, height_mm=h / 10, dpi=254, vector_fit_mode=fit)
                for index, path in enumerate(process_file(self.src, opts).output_paths):
                    reference = expected[:, index * w // 4:(index + 1) * w // 4]
                    with self.subTest(orientation=orientation, fit=fit, panel=index + 1):
                        with fitz.open(path) as doc:
                            pix = doc[0].get_pixmap(dpi=254)
                            mu = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
                        np.testing.assert_allclose(mu, reference, rtol=0, atol=1)
                        if _PDFTOPPM:
                            np.testing.assert_allclose(_poppler(path, "-r", 254), reference, rtol=0, atol=2)

    def test_truncated_jpeg_does_not_publish_gray_rows_even_with_an_embedded_thumbnail(self):
        self.make_jpeg("RGB", 1)
        photo = self.src.read_bytes()
        # An earlier EOI inside an APP segment is not the end of the main scan.
        photo = photo[:2] + b"\xff\xef\x00\x08\xff\xd8ab\xff\xd9" + photo[2:]
        for preserve in (True, False):
            with self.subTest(lossless=preserve):
                opts = replace(self.opts, preserve_vectors=preserve)
                self.src.write_bytes(photo + b"trailing metadata")
                path, = process_file(self.src, opts).output_paths
                prior = path.read_bytes()
                self.src.write_bytes(photo[:len(photo) * 2 // 3])
                with self.assertRaisesRegex(ExportError, "ncomplete JPEG"):
                    process_file(self.src, opts)
                self.assertEqual(path.read_bytes(), prior)

    def test_missing_profile_in_staged_jpeg_panels_blocks_publication(self):
        self.make_jpeg("RGB", 1, profile=_bundled_profile(fitz.csRGB))
        path, = process_file(self.src, self.opts).output_paths
        prior = path.read_bytes()

        snapshot = StagedOutputSet.snapshot_for_verification

        def damage(outputs, path, **kwargs):
            with fitz.open(path) as doc:
                doc.xref_set_key(doc[0].get_images()[0][0], "ColorSpace", "/DeviceRGB")
                doc.saveIncr()
            return snapshot(outputs, path, **kwargs)

        with (
            patch.object(StagedOutputSet, "snapshot_for_verification", damage),
            self.assertRaisesRegex(ExportError, "ICC"),
        ):
            process_file(self.src, self.opts)
        self.assertEqual(path.read_bytes(), prior)
