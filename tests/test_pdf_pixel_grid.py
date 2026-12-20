"""An aligned one-pixel line chart stays aligned at its original resolution."""

import shutil
import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.units import pt_to_mm

_PDFTOPPM = shutil.which("pdftoppm")


def _poppler(path, *args):
    result = subprocess.run(
        [_PDFTOPPM, "-singlefile", *map(str, args), path],
        check=True, timeout=30, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with Image.open(BytesIO(result.stdout)) as image:
        return np.asarray(image)


class PdfPixelGridTests(unittest.TestCase):
    def test_subpoint_sheets_cannot_replace_a_valid_pdf_even_with_verification_disabled(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for suffix in ("jpg", "png", "tiff", "pdf"):
            src = root / f"small.{suffix}"
            Image.new("RGB", (16, 48), "orange").save(src)
            for preserve in (True, False):
                with self.subTest(suffix=suffix, lossless=preserve):
                    opts = ExportOptions(0, [.1], 12, 0, 300, root / "out",
                                         preserve_vectors=preserve, overwrite=True, verify_outputs=False)
                    prior = root / "out" / "small_1.pdf"
                    prior.parent.mkdir(exist_ok=True)
                    prior.write_bytes(b"previous output")
                    with self.assertRaisesRegex(ExportError, "one point"):
                        process_file(src, opts)
                    self.assertEqual(prior.read_bytes(), b"previous output")

    def test_pdf_preflight_checks_outer_size_including_bleed_and_overlap(self):
        def estimate(widths, bleed, overlap, preserve):
            return estimate_export_job(
                widths_mm=widths, height_mm=10, bleed_mm=bleed, overlap_mm=overlap, overlap_mode="shared",
                dpi=300, color_mode="RGB", export_format="PDF", preserve_vectors=preserve,
            )

        for preserve in (True, False):
            with self.assertRaisesRegex(ValueError, "one point"):
                estimate([1, .1, 1], 2, 0, preserve)
            self.assertEqual(estimate([.1], .2, 0, preserve).panel_count, 1)
            self.assertEqual(estimate([1, .25, 1], 0, .2, preserve).panel_count, 3)
            self.assertEqual(estimate([pt_to_mm(1)], 0, 0, preserve).panel_count, 1)

    def test_large_vector_page_retains_path_positions_when_reduced_to_a_small_proof(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        src = root / "large.pdf"
        w, h = 72000, 57000
        with fitz.open() as doc:
            page = doc.new_page(width=w, height=h)
            page.draw_rect((w * .78, h * .13, w * .97, h * .94), color=None, fill=(1, 0, 0))
            doc.save(src)
        for fit in ("stretch", "width"):
            with self.subTest(fit=fit):
                width = 57.5
                height = 100.125 if fit == "stretch" else width * h / w
                opts = ExportOptions(0, [pt_to_mm(width)], pt_to_mm(height), 0, 72, root / "out",
                                     preserve_vectors=True, vector_fit_mode=fit, overwrite=True)
                path, = process_file(src, opts).output_paths
                with fitz.open(path) as doc:
                    bounds = tuple(doc[0].get_drawings()[0]["rect"])
                    expected = width * .78, height * .13, width * .97, height * .94
                    np.testing.assert_allclose(bounds, expected, rtol=0, atol=.0001)

    def test_embedded_pdf_image_retains_fine_columns_across_panels(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        src = root / "lines.pdf"
        rows, cols = np.indices((96, 256))
        pixels = np.repeat(((rows + cols) % 2 * 255).astype(np.uint8)[:, :, None], 3, axis=2)
        for dpi in (72, 254):
            with fitz.open() as doc:
                page = doc.new_page(width=256 * 72 / dpi, height=96 * 72 / dpi)
                pix = fitz.Pixmap(fitz.csRGB, 256, 96, pixels.tobytes(), False)
                page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
                doc.save(src)
            opts = ExportOptions(0, [64 * 25.4 / dpi] * 4, 96 * 25.4 / dpi, 0, dpi, root / "out",
                                 preserve_vectors=True, overwrite=True)
            # Enumerating images via the text extractor can take much longer
            # than placing the original page on complex Illustrator files.
            with patch.object(fitz.Page, "get_image_info", side_effect=AssertionError("full-page scan")):
                paths = process_file(src, opts).output_paths
            for i, path in enumerate(paths):
                with self.subTest(dpi=dpi, panel=i + 1):
                    expected = pixels[:, i * 64:(i + 1) * 64]
                    with fitz.open(path) as doc:
                        pix = doc[0].get_pixmap(dpi=dpi)
                        actual = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
                        np.testing.assert_array_equal(actual, expected)
                    if _PDFTOPPM:
                        np.testing.assert_array_equal(_poppler(path, "-r", dpi), expected)

    def _check(self, reader):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for dpi, w, h in ((72, 203, 91), (127, 536, 1024), (150, 643, 223), (300, 319, 181)):
            y, x = np.indices((h, w))
            pixels = (255 * np.stack([x % 2, y % 2, (x + y) % 2], axis=-1)).astype(np.uint8)
            for kind in ("png", "tiff", "alpha", "raster"):
                with self.subTest(dpi=dpi, kind=kind):
                    expected = pixels
                    src = root / "art.tif"
                    if kind == "png":
                        src = src.with_suffix(".png")
                        Image.fromarray(pixels).save(src)
                    elif kind == "alpha":
                        alpha = np.where((x + 2 * y) % 7, 65535, 0).astype(np.uint16)
                        colors = np.where(alpha[:, :, None], pixels.astype(np.uint16) * 257, 0)
                        expected = np.where(alpha[:, :, None], pixels, 255)
                        tifffile.imwrite(src, np.dstack([colors, alpha]), photometric="rgb", extrasamples="assocalpha")
                    else:
                        tifffile.imwrite(src, pixels, photometric="rgb", resolution=(dpi, dpi))
                    opts = ExportOptions(0, [w * 25.4 / dpi], h * 25.4 / dpi, 0, dpi, root / "out",
                                         preserve_vectors=kind != "raster", overwrite=True)
                    path, = process_file(src, opts).output_paths
                    with fitz.open(path) as doc:
                        page = doc[0]
                        self.assertAlmostEqual(page.rect.width, w * 72 / dpi, delta=0.0002)
                        self.assertAlmostEqual(page.rect.height, h * 72 / dpi, delta=0.0002)
                        if reader == "mupdf":
                            pix = page.get_pixmap(dpi=dpi)
                            image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
                            np.testing.assert_array_equal(image, expected)
                    if reader == "poppler":
                        np.testing.assert_array_equal(_poppler(path, "-r", dpi), expected)
                        np.testing.assert_array_equal(_poppler(path, "-scale-to-x", w, "-scale-to-y", h), expected)

    def test_mupdf_retains_native_rows_and_columns(self):
        self._check("mupdf")

    @unittest.skipUnless(_PDFTOPPM, "Install Poppler to test native-size PDF rendering.")
    def test_poppler_retains_native_rows_and_columns(self):
        self._check("poppler")
