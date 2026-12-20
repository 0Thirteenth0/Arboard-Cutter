"""Compare exported panels with known samples independent of panel rendering."""

import tempfile
import unittest
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core import raster_export
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import mm_to_pt
from tests.helpers import make_color_stripe_pdf


class RasterSamplingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.input = self.root / "chart.png"
        self.opt = ExportOptions(0, [1200], 50, 0, 254, self.root / "out", export_fmt="tif", overwrite=True)

    def test_horizontal_filter_does_not_restart_inside_a_panel(self):
        # The source repeats every two columns. At 5x the same gray must
        # recur every ten, even at boundaries inside a large image.
        pixels = np.broadcast_to((np.arange(2400) % 2 * 255).astype(np.uint8)[None, :, None], (100, 2400, 3))
        Image.fromarray(pixels).save(self.input, dpi=(254, 254))
        for fmt, tolerance in (("tif", 2), ("jpg", 6)):
            with self.subTest(fmt=fmt):
                path, = process_file(self.input, replace(self.opt, export_fmt=fmt)).output_paths
                with Image.open(path) as panel:
                    self.assertEqual(panel.size, (12000, 500))
                    row = np.asarray(panel)[100, :, 0].astype(np.int16)
                self.assertGreater(np.ptp(row), 240)
                self.assertLessEqual(np.abs(row[20:-10] - row[10:-20]).max(), tolerance)

    def test_print_only_photo_is_sampled_at_native_resolution(self):
        data = np.random.default_rng(78).integers(0, 256, (77, 16377, 3), np.uint8)
        Image.fromarray(data).save(self.input)
        source = self.root / "print.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(1637.7), height=mm_to_pt(7.7))
            oc = doc.add_ocg("Ink", on=True)
            doc.xref_set_key(oc, "Usage/Print/PrintState", "/ON")
            doc.xref_set_key(oc, "Usage/View/ViewState", "/OFF")
            doc.xref_set_key(doc.pdf_catalog(), "OCProperties/D/AS",
                             f"[<< /Event /Print /Category [/Print] /OCGs [{oc} 0 R] >> "
                             f"<< /Event /View /Category [/View] /OCGs [{oc} 0 R] >>]")
            page.insert_image(page.rect, filename=self.input, keep_proportion=False, oc=oc)
            doc.save(source)
        opts = replace(self.opt, widths_mm=[409.6] * 3 + [408.9], height_mm=7.7)
        panels = [tifffile.imread(p) for p in process_file(source, opts).output_paths]
        np.testing.assert_array_equal(np.concatenate(panels, axis=1), data)

    def test_vertical_pattern_stays_continuous_when_streamed_in_bands(self):
        pixels = np.broadcast_to((np.arange(2400) % 2 * 255).astype(np.uint8)[:, None, None], (2400, 8, 3))
        Image.fromarray(pixels).save(self.input, dpi=(254, 254))
        opts = replace(self.opt, widths_mm=[4], height_mm=1200)
        with patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 40 * 3 * 10666):
            path, = process_file(self.input, opts).output_paths
        column = tifffile.imread(path)[:, 10, 0].astype(np.int16)
        self.assertGreater(np.ptp(column), 240)
        self.assertLessEqual(np.abs(column[20:-10] - column[10:-20]).max(), 4)

    def test_enlarged_images_stay_registered_to_the_first_repeat_across_the_whole_sheet(self):
        # Adjacent repeats can look almost identical while a fixed-point
        # resampler drifts several pixels by the other end of a large print.
        for vertical in (False, True):
            w, h = (8, 2400) if vertical else (2400, 8)
            pattern = (np.arange(2400) % 2 * 255).astype(np.uint8)
            pattern = pattern[:, None] if vertical else pattern[None, :]
            image = Image.fromarray(np.broadcast_to(pattern[:, :, None], (h, w, 3)))
            image.save(self.input, dpi=(254, 254))
            jpg = self.input.with_suffix(".jpg")
            image.save(jpg, quality=100, dpi=(254, 254))
            pdf = self.input.with_suffix(".pdf")
            with fitz.open() as doc:
                doc.new_page(width=w, height=h).insert_image((0, 0, w, h), filename=self.input)
                doc.save(pdf)
            for source in (self.input, jpg, pdf):
                with self.subTest(vertical=vertical, source=source.suffix):
                    opts = replace(self.opt, widths_mm=[w * .5], height_mm=h * .5)
                    path, = process_file(source, opts).output_paths
                    pixels = tifffile.imread(path)
                    line = pixels[:, 10, 0] if vertical else pixels[10, :, 0]
                    repeats = line[10:-10].reshape(-1, 10).astype(np.int16)
                    self.assertGreater(np.ptp(repeats[0]), 240)
                    self.assertLessEqual(np.abs(repeats - repeats[0]).max(), 2)

    def test_enlarging_a_jpeg_does_not_change_filter_between_regions(self):
        data = np.random.default_rng(112).integers(0, 256, (800, 1200, 3), np.uint8)
        src = self.input.with_suffix(".jpg")
        Image.fromarray(data).save(src, quality=96, subsampling=0, dpi=(72, 72))
        with fitz.open(src) as doc:
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(2, 2))
            reference = np.frombuffer(pix.samples, np.uint8).reshape(1600, 2400, 3)
        # Exactly representable 2x scaling should use the ordinary full
        # filter. A partial decode can silently select nearest-neighbor.
        path, = process_file(src, replace(self.opt, widths_mm=[240], height_mm=160)).output_paths
        np.testing.assert_allclose(tifffile.imread(path), reference, rtol=0, atol=1)

    def test_large_composite_uses_bands_instead_of_redecoding_images_for_every_region(self):
        source = self.root / "photos.pdf"
        src = self.input.with_suffix(".jpg")
        with fitz.open() as doc:
            page = doc.new_page(width=1600, height=640)
            for i, color in enumerate(("red", "blue")):
                Image.new("RGB", (800, 640), color).save(src, quality=100)
                page.insert_image((800 * i, 0, 800 * (i + 1), 640), filename=src)
            doc.save(source)
        draws = []
        render = fitz.DisplayList.get_pixmap

        def count(commands, *args, **kwargs):
            draws.append(kwargs.get("clip"))
            return render(commands, *args, **kwargs)

        opts = replace(self.opt, widths_mm=[240], height_mm=96)
        with (
            patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 2_400_000),
            patch.object(fitz.DisplayList, "get_pixmap", count),
        ):
            path, = process_file(source, opts).output_paths
        pixels = tifffile.imread(path)
        self.assertEqual(pixels.shape, (960, 2400, 3))
        self.assertGreater(pixels[480, 300, 0], 250)
        self.assertGreater(pixels[480, 2100, 2], 250)
        self.assertLessEqual(len(draws), 8)

    def test_covered_image_or_remote_logo_does_not_discolor_vector_edges(self):
        base = self.root / "stripes.pdf"
        make_color_stripe_pdf(base, 100.1, 10)
        Image.new("RGB", (10, 10), "white").save(self.input)
        opts = replace(self.opt, widths_mm=[25.025] * 4, height_mm=10, dpi=150)
        for underlay in (True, False):
            with self.subTest(underlay=underlay):
                source = self.root / "mixed.pdf"
                with fitz.open(base) as doc:
                    page = doc[0]
                    rect = page.rect if underlay else fitz.Rect(3, 3, 9, 9)
                    page.insert_image(rect, filename=self.input, keep_proportion=False, overlay=not underlay)
                    doc.save(source)
                for path in process_file(source, opts).output_paths:
                    panel = tifffile.imread(path)
                    self.assertTrue((panel[:, [0, -1]] == panel[30, 30]).all())

    def test_print_layer_under_vector_cuts_on_a_wide_sheet(self):
        source = self.root / "wide.pdf"
        make_color_stripe_pdf(source, 2500.1, 2)
        Image.new("RGB", (10, 10), "white").save(self.input)
        with fitz.open(source) as doc:
            page = doc[0]
            layer = doc.add_ocg("Underlay", on=True)
            page.insert_image(page.rect, filename=self.input, keep_proportion=False, overlay=False, oc=layer)
            doc.save(self.root / "layered.pdf")
        opts = replace(self.opt, widths_mm=[2500.1 / 4] * 4, height_mm=2, dpi=300)
        for file in process_file(self.root / "layered.pdf", opts).output_paths:
            panel = tifffile.imread(file)
            self.assertTrue((panel == panel[10, 10]).all())

    def test_foreground_photo_across_vector_cuts_keeps_its_samples(self):
        data = np.random.default_rng(19).integers(0, 256, (80, 1001, 3), np.uint8)
        Image.fromarray(data).save(self.input)
        source = self.root / "photo.pdf"
        make_color_stripe_pdf(source, 100.1, 8)
        with fitz.open(source) as doc:
            page = doc[0]
            page.insert_image(page.rect, filename=self.input, keep_proportion=False)
            doc.save(self.root / "foreground.pdf")
        opt = replace(self.opt, widths_mm=[25.025] * 4, height_mm=8)
        paths = process_file(self.root / "foreground.pdf", opt).output_paths
        np.testing.assert_array_equal(np.concatenate([tifffile.imread(p) for p in paths], axis=1), data)
        with fitz.open(self.root / "foreground.pdf") as doc:
            page = doc[0]
            for i in range(4):
                box = (page.rect.width * i / 4, 0, page.rect.width * (i + 1) / 4, page.rect.height)
                page.draw_rect(box, color=None, fill=(1, 1, 1), fill_opacity=0)
            doc.save(self.root / "clear.pdf")
        paths = process_file(self.root / "clear.pdf", opt).output_paths
        np.testing.assert_array_equal(np.concatenate([tifffile.imread(p) for p in paths], axis=1), data)

    def test_resized_native_tiff_repeats_every_overlap_value(self):
        source = self.root / "tiny.tif"
        pixels = np.random.default_rng(81).integers(0, 256, (92, 284, 3), np.uint8)
        tifffile.imwrite(source, pixels, photometric="rgb")
        opts = replace(self.opt, widths_mm=[20.875] * 4, height_mm=6.3, overlap_mm=2.5)
        for budget in (64_000_000, 25_000):
            with self.subTest(budget=budget), patch.object(raster_export, "MAX_TIFF_BAND_BYTES", budget):
                panels = [tifffile.imread(p) for p in process_file(source, opts).output_paths]
                for left, right in pairwise(panels):
                    np.testing.assert_array_equal(left[:, -25:], right[:, :25])

    def test_clipped_fills_do_not_move_the_underlying_photo(self):
        data = np.random.default_rng(19).integers(0, 256, (80, 1001, 3), np.uint8)
        Image.fromarray(data).save(self.input)
        source = self.root / "photo.pdf"
        make_color_stripe_pdf(source, 100.1, 8)
        with fitz.open(source) as doc:
            page = doc[0]
            for stream in page.get_contents():
                doc.update_stream(stream, b"q 0 0 280 2 re W n\n" + doc.xref_stream(stream) + b"\nQ")
            page.insert_image(page.rect, filename=self.input, keep_proportion=False, overlay=False)
            doc.save(self.root / "clipped.pdf")
        opt = replace(self.opt, widths_mm=[25.025] * 4, height_mm=8)
        paths = process_file(self.root / "clipped.pdf", opt).output_paths
        pixels = np.concatenate([tifffile.imread(p) for p in paths], axis=1)
        np.testing.assert_array_equal(pixels[:60], data[:60])

    def test_narrow_panels_reuse_the_rendered_sheet(self):
        # The entire RGB sheet fits in one render budget. Count real
        # rendered pixels instead of asserting a machine-specific time.
        Image.fromarray(np.random.default_rng(17).integers(0, 256, (80, 1200, 3), np.uint8)).save(self.input)
        opts = replace(self.opt, widths_mm=[60] * 20, height_mm=13.5)
        draw = raster_export.print_pixmap
        sizes = []

        def record(*args, **kwargs):
            result = draw(*args, **kwargs)
            sizes.append(result.width * result.height)
            return result

        with (
            patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 6_400_000),
            patch.object(raster_export, "print_pixmap", record),
        ):
            panels = process_file(self.input, opts).output_paths
        self.assertEqual(len(panels), 20)
        self.assertLessEqual(sum(sizes), 12000 * 135 * 2)
