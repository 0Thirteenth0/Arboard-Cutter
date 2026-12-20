"""The assembled raster is rounded once, including fractional seam positions."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.layout import compute_panel_layout
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.raster_export import panel_pixel_grids
from src.artboard_cutter_core.units import mm_to_pt
from tests.helpers import make_color_stripe_pdf


class RasterPanelGridTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "roll.png"
        Image.new("RGB", (1000, 25), "teal").save(self.source)
        self.options = ExportOptions(0, [50] * 100, 2.54, 0, 150, self.root / "out", overwrite=True)

    def estimate(self, opts):
        return estimate_export_job(
            widths_mm=opts.widths_mm, height_mm=opts.height_mm, bleed_mm=opts.bleed_mm,
            overlap_mm=opts.overlap_mm, overlap_mode=opts.overlap_mode, dpi=opts.dpi,
            color_mode="RGB", export_format=opts.export_fmt, preserve_vectors=False,
        )

    def test_one_hundred_panels_stay_within_half_a_pixel_of_five_metres(self):
        for fmt in ("tif", "jpg"):
            with self.subTest(fmt=fmt):
                opts = replace(self.options, export_fmt=fmt)
                widths = []
                for file in process_file(self.source, opts).output_paths:
                    with Image.open(file) as img:
                        self.assertEqual(img.info["dpi"], (150, 150))
                        widths.append(img.width)
                self.assertEqual(sum(widths), 29528)
                self.assertEqual(widths.count(296), 28)
                self.assertEqual(widths.count(295), 72)
                for n in range(1, 101):
                    self.assertLessEqual(abs(sum(widths[:n]) - 50 * n * 150 / 25.4), 0.5)

    def test_preflight_reports_real_assembled_grid_and_residual_error(self):
        est = self.estimate(replace(self.options, export_fmt="tif"))
        self.assertEqual(est.estimated_raw_bytes, 29528 * 15 * 3)
        self.assertEqual(est.largest_panel_pixels, 296 * 15)
        details = " ".join(est.summary_lines())
        self.assertIn("5,000.075", details)
        self.assertIn("+0.075", details)

    def test_long_runs_round_every_edge_from_the_exact_decimal_position(self):
        # 113.03 mm is exactly 667.5 px at 150 DPI. Accumulated additions
        # used to round half-pixel positions down from the 329th panel on.
        for microns, dpi in ((113030, 150), (752461, 600), (10033, 300)):
            for mode in ("left", "shared"):
                with self.subTest(microns=microns, dpi=dpi, mode=mode):
                    widths = [microns / 1000] * 999
                    layout, _, _ = compute_panel_layout(widths, 0, 0, mode)
                    grids = panel_pixel_grids([(mm_to_pt(widths[0]), 72)] * 999, dpi, layout)
                    expected = [(microns * i * dpi + 12700) // 25400 for i in range(1000)]
                    self.assertEqual([g.right for g in grids], expected[1:])
                    self.assertEqual([g.left for g in grids], expected[:-1])

    def test_fractional_joins_repeat_identical_source_columns(self):
        source = self.root / "columns.tif"
        data = np.random.default_rng(44).integers(0, 256, (100, 1001, 3), np.uint8)
        tifffile.imwrite(source, data, resolution=(254, 254), photometric="rgb")
        for mode, spans in (
            ("shared", ((0, 355), (312, 691), (648, 1001))),
            ("left", ((0, 334), (291, 669), (627, 1001))),
        ):
            opts = ExportOptions(1, [32.37, 33.56, 32.17], 8, 4.25, 254, self.root / mode,
                                 overlap_mode=mode, export_fmt="tif")
            paths = process_file(source, opts).output_paths
            for path, (start, stop) in zip(paths, spans, strict=True):
                with self.subTest(mode=mode, start=start):
                    np.testing.assert_array_equal(tifffile.imread(path), data[:, start:stop])

    def test_resized_photos_have_the_same_pixels_on_both_sides_of_each_join(self):
        rng = np.random.default_rng(36)
        photo = self.root / "photo.jpg"
        Image.fromarray(rng.integers(0, 256, (97, 723, 3), np.uint8)).save(photo, dpi=(254, 254))
        pdf = self.root / "photo.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(100.1), height=mm_to_pt(10))
            page.insert_image(page.rect, filename=photo, keep_proportion=False)
            doc.save(pdf)
        for source in (photo, pdf):
            for dpi, mode in ((150, "left"), (254, "shared"), (300, "shared")):
                with self.subTest(source=source, dpi=dpi, mode=mode):
                    opts = ExportOptions(1, [32.37, 33.56, 32.17], 8, 4.25, dpi, self.root / "photo",
                                         overlap_mode=mode, export_fmt="tif", overwrite=True)
                    ref, = process_file(source, replace(opts, widths_mm=[98.1], overlap_mm=0)).output_paths
                    whole = tifffile.imread(ref)
                    starts = [0, 29.12, 62.68] if mode == "left" else [0, 31.245, 64.805]
                    for path, start in zip(process_file(source, opts).output_paths, starts, strict=True):
                        panel = tifffile.imread(path)
                        x = int(start * dpi / 25.4 + 0.5)
                        np.testing.assert_array_equal(panel, whole[:, x:x + panel.shape[1]])

    def test_no_overlap_keeps_the_precise_vector_boundary_between_solid_colors(self):
        source = self.root / "colors.pdf"
        make_color_stripe_pdf(source, 100.1, 10)
        for width, height, dpi in ((25.025, 10, 150), (25.025, 12.7, 254), (147.789 / 4, 12.7, 300)):
            opts = ExportOptions(0, [width] * 4, height, 0, dpi, self.root / f"solid-{dpi}", export_fmt="tif")
            for path in process_file(source, opts).output_paths:
                panel = tifffile.imread(path)
                with self.subTest(panel=path.name, dpi=dpi):
                    np.testing.assert_array_equal(panel, np.full_like(panel, panel[5, 5]))

    def test_fractional_pdf_page_height_does_not_leave_a_pale_row_on_solid_panels(self):
        source = self.root / "fractional.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=283.7480163574219, height=28.34646)
            for i in range(4):
                left, right = i * page.rect.width / 4, (i + 1) * page.rect.width / 4
                page.draw_rect((left, 0, right, page.rect.height), color=None, fill=(i % 2, 1 - i % 2, 0))
            doc.save(source)
        opts = ExportOptions(0, [25.025] * 4, 12.7, 0, 254, self.root / "fractional", export_fmt="tif")
        for path in process_file(source, opts).output_paths:
            panel = tifffile.imread(path)
            np.testing.assert_array_equal(panel, np.full_like(panel, panel[5, 5]))

    def test_wide_resampled_bitmap_matches_the_unsplit_sheet(self):
        source = self.root / "wide.png"
        pixels = np.random.default_rng(78).integers(0, 256, (77, 16377, 3), np.uint8)
        Image.fromarray(pixels).save(source, dpi=(254, 254))
        for dpi in (150, 300):
            opts = ExportOptions(0, [409.6, 409.6, 409.6, 408.9], 7.7, 4.5, dpi, self.root / str(dpi),
                                 export_fmt="tif", overwrite=True)
            ref, = process_file(source, replace(opts, widths_mm=[1637.7], overlap_mm=0)).output_paths
            whole = tifffile.imread(ref)
            for i, path in enumerate(process_file(source, opts).output_paths):
                with self.subTest(dpi=dpi, panel=i + 1):
                    panel = tifffile.imread(path)
                    start = int((409.6 * i - 2.25) * dpi / 25.4 + 0.5) if i else 0
                    np.testing.assert_array_equal(panel, whole[:, start:start + panel.shape[1]])

    def test_join_crossing_two_render_tiles_stays_aligned_in_each_row_band(self):
        source = self.root / "columns.png"
        data = np.random.default_rng(287).integers(0, 256, (97, 8500, 3), np.uint8)
        Image.fromarray(data).save(source, dpi=(254, 254))
        for dpi in (150, 254, 300):
            with self.subTest(dpi=dpi), patch("src.artboard_cutter_core.raster_export.MAX_TIFF_BAND_BYTES",
                                              9000 * 4 * 40):
                opts = ExportOptions(0, [409.6, 440.4], 9.7, 5.2, dpi, self.root / f"tiles-{dpi}", export_fmt="tif")
                first, last = map(tifffile.imread, process_file(source, opts).output_paths)
                overlap = first.shape[1] + last.shape[1] - round(850 * dpi / 25.4)
                self.assertGreater(overlap, 0)
                np.testing.assert_array_equal(first[:, -overlap:], last[:, :overlap])
                whole, = process_file(source, replace(opts, widths_mm=[850], overlap_mm=0,
                                                       output_root=self.root / f"whole-{dpi}")).output_paths
                np.testing.assert_array_equal(np.concatenate((first, last[:, overlap:]), axis=1),
                                              tifffile.imread(whole))
                if dpi == 254:
                    np.testing.assert_array_equal(first, data[:, :4122])
                    np.testing.assert_array_equal(last, data[:, 4070:])

    def test_no_overlap_does_not_resample_an_already_aligned_photo_inside_pdf(self):
        data = np.random.default_rng(78).integers(0, 256, (77, 16377, 3), np.uint8)
        Image.fromarray(data).save(self.source, dpi=(254, 254))
        pdf = self.root / "aligned.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(1637.7), height=mm_to_pt(7.7))
            page.insert_image(page.rect, filename=self.source, keep_proportion=False)
            doc.save(pdf)
        opts = ExportOptions(0, [409.6] * 3 + [408.9], 7.7, 0, 254, self.root / "aligned",
                             export_fmt="tif", overwrite=True)
        for budget in (64_000_000, 1_459_600):
            with self.subTest(budget=budget), patch("src.artboard_cutter_core.raster_export.MAX_TIFF_BAND_BYTES",
                                                   budget):
                panels = [tifffile.imread(path) for path in process_file(pdf, opts).output_paths]
                np.testing.assert_array_equal(np.concatenate(panels, axis=1), data)

    def test_subpixel_overlap_does_not_drop_a_mark_on_the_last_column(self):
        Image.new("RGB", (200, 60), "white").save(self.source)
        opts = ExportOptions(1, [19, 19], 10, 0.01, 127, self.root / "edge", export_fmt="tif",
                             overlap_marks=True, overlap_mark_opacity=100)
        first, last = map(tifffile.imread, process_file(self.source, opts).output_paths)
        self.assertEqual(first.shape, (60, 100, 3))
        for panel, x in ((first, -1), (last, 0)):
            self.assertTrue((panel[[0, -1], x] == 0).all())
            self.assertTrue((panel[5:-5] == 255).all())
        self.assertIn("overlap", " ".join(self.estimate(opts).warnings).lower())

    def test_equal_panels_share_rounded_boundaries_instead_of_rounding_individually(self):
        for mm, dpi, expected in (
            (10.033, 300, [119, 118, 119]),
            (752.461, 150, [4444, 4443, 4444]),
        ):
            with self.subTest(mm=mm):
                opts = replace(self.options, export_fmt="tif", dpi=dpi, widths_mm=[mm] * 3)
                paths = process_file(self.source, opts).output_paths
                self.assertEqual([tifffile.imread(path).shape[1] for path in paths], expected)

    def test_jpeg_limits_use_the_actual_largest_rounded_span(self):
        # Each panel alone rounds to 118 px at 300 DPI but the sheet is 237 px.
        opts = replace(self.options, export_fmt="jpg", dpi=300, widths_mm=[10.026, 10.026])
        with patch("src.artboard_cutter_core.raster_export.MAX_JPEG_DIMENSION", 118):
            self.assertEqual(self.estimate(opts).effective_dpi, 299)
            for path in process_file(self.source, opts).output_paths:
                with Image.open(path) as image:
                    self.assertEqual(image.info["dpi"], (299, 299))
                    self.assertEqual(image.width, 118)
