"""A true solid must survive verification and reach every output edge."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
from PIL import Image

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.output_io import StagedOutputSet
from src.artboard_cutter_core.units import mm_to_pt


class SolidFidelityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "blue.pdf"
        self.options = ExportOptions(0, [72], 33, 0, 254, self.root / "out", overwrite=True)

    def make_source(self, width, height, *, underlay=False):
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(width), height=mm_to_pt(height))
            if underlay:
                image = self.root / "underlay.png"
                Image.new("RGB", (52, 31), "yellow").save(image)
                page.insert_image(page.rect, filename=image, keep_proportion=False)
            page.draw_rect(page.rect, color=None, fill=(0.1, 0.2, 0.4))
            doc.save(self.src)

    def assert_solid(self, file):
        if file.suffix == ".pdf":
            with fitz.open(file) as doc:
                pix = fitz.Pixmap(doc, doc[0].get_images()[0][0])
                pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
        else:
            with Image.open(file) as im:
                pixels = np.asarray(im)
        self.assertTrue((pixels == pixels[0, 0]).all(), "a solid has discolored edge pixels")
        np.testing.assert_allclose(pixels[0, 0], (25, 51, 102), rtol=0, atol=2 if file.suffix == ".jpg" else 0)

    def test_fractional_diagnostic_edges_do_not_disqualify_a_solid_panel(self):
        self.make_source(72, 33)
        for fmt in ("pdf", "tif", "jpg"):
            with self.subTest(fmt=fmt):
                path, = process_file(self.src, replace(self.options, export_fmt=fmt)).output_paths
                self.assert_solid(path)

    def test_lossless_probe_handles_the_last_fractional_panel(self):
        self.make_source(100.1, 55)
        opts = replace(self.options, widths_mm=[50.05] * 2, height_mm=55, preserve_vectors=True)
        files = process_file(self.src, opts).output_paths
        self.assertEqual(len(files), 2)
        for path in files:
            with fitz.open(path) as doc:
                self.assertTrue(doc[0].get_drawings())
                self.assertEqual(doc[0].get_pixmap().pixel(50, 50), (25, 51, 102))

    def test_bottom_edge_reaches_the_last_pixel_with_and_without_a_photo_behind_it(self):
        for mixed in (False, True):
            self.make_source(72, 17, underlay=mixed)
            for fmt in ("pdf", "tif", "jpg"):
                for widths, overlap in (([72], 0), ([36, 36], 2)):
                    with self.subTest(mixed=mixed, fmt=fmt, overlap=overlap):
                        opts = replace(self.options, widths_mm=widths, height_mm=17, dpi=300, overlap_mm=overlap,
                                       export_fmt=fmt)
                        for path in process_file(self.src, opts).output_paths:
                            self.assert_solid(path)

    def test_lost_solid_at_high_resolution_blocks_publication_even_with_marks(self):
        self.make_source(25.4, 25.4)
        original = fitz.Page.get_pixmap

        def lose_blue(page, **kwargs):
            pix = original(page, **kwargs)
            if kwargs.get("matrix") and kwargs["matrix"].a > 1:
                pix.clear_with(255)
            return pix

        for fmt in ("pdf", "tif", "jpg"):
            for marked in (False, True):
                with self.subTest(fmt=fmt, marked=marked), patch.object(fitz.Page, "get_pixmap", lose_blue):
                    opts = replace(self.options, widths_mm=[25.4], height_mm=25.4, export_fmt=fmt, dpi=150)
                    if marked:
                        opts = replace(opts, widths_mm=[10.7] * 2, bleed_mm=2, height_mm=21.4, overlap_mm=2,
                                       overlap_marks=True)
                    with self.assertRaisesRegex(ExportError, "blank"):
                        process_file(self.src, opts)
                    self.assertFalse(list(opts.output_root.glob("*")))

    def test_full_bleed_background_does_not_shift_pixel_aligned_interior_artwork(self):
        with fitz.open() as doc:
            page = doc.new_page(width=200, height=200)
            page.draw_rect(page.rect, color=None, fill=(0.1, 0.2, 0.4))
            page.draw_rect((50, 66, 90, 86), color=None, fill=(1, 0, 0))
            doc.save(self.src)
        expected = np.zeros((200, 200), dtype=bool)
        expected[66:86, 50:90] = True
        for widths, overlap in (([20], 0), ([10, 10], 2)):
            with self.subTest(overlap=overlap):
                opts = replace(self.options, widths_mm=widths, height_mm=20, overlap_mm=overlap, export_fmt="tif")
                path = process_file(self.src, opts).output_paths[0]
                with Image.open(path) as im:
                    red = (np.asarray(im) == (255, 0, 0)).all(axis=2)
                np.testing.assert_array_equal(red, expected[:, :red.shape[1]])

    def test_encoded_solid_cannot_be_replaced_by_a_different_color(self):
        self.make_source(25.4, 25.4)

        snapshot = StagedOutputSet.snapshot_for_verification

        def lose_blue(outputs, path, **kwargs):
            with Image.open(path) as image:
                size = image.size
                dpi = image.info["dpi"]
            Image.new("RGB", size, "white").save(path, dpi=dpi)
            return snapshot(outputs, path, **kwargs)

        for fmt in ("jpg", "tif"):
            with self.subTest(fmt=fmt), patch.object(StagedOutputSet, "snapshot_for_verification", lose_blue):
                opts = replace(self.options, widths_mm=[25.4], height_mm=25.4, export_fmt=fmt)
                with self.assertRaisesRegex(ExportError, "color|pixels|samples"):
                    process_file(self.src, opts)
                self.assertFalse(list(opts.output_root.glob("*")))

    def test_changed_pixel_in_a_nonuniform_tiff_is_rejected_before_replacement(self):
        source = self.root / "striped.png"
        image = Image.new("RGB", (250, 300), "red")
        image.paste("blue", (0, 150, 250, 300))
        image.save(source, dpi=(254, 254))
        snapshot = StagedOutputSet.snapshot_for_verification

        def lose_pixel(outputs, path, **kwargs):
            with Image.open(path) as encoded:
                copy = encoded.copy()
            copy.putpixel((249, 299), (0, 0, 0))
            copy.save(path, dpi=(254, 254))
            return snapshot(outputs, path, **kwargs)

        opts = replace(self.options, widths_mm=[25], height_mm=30, export_fmt="tif")
        path, = process_file(source, opts).output_paths
        before = path.read_bytes()
        with (
            patch.object(StagedOutputSet, "snapshot_for_verification", lose_pixel),
            self.assertRaisesRegex(ExportError, "pixels|samples"),
        ):
            process_file(source, opts)
        self.assertEqual(path.read_bytes(), before)
