"""Alignment ticks on vector pages, streamed TIFF bands and ordinary raster output."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
from PIL import Image

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.layout import compute_panel_layout
from src.artboard_cutter_core.overlap_marks import panel_marks
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.units import pt_to_mm
from tests.helpers import make_grid_pdf


class OverlapMarkTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "art.pdf"
        make_grid_pdf(self.source, 110, 40)

    def test_mark_positions_follow_neighbor_edges_on_unequal_panels(self):
        for mode, expected in (("shared", [(31,), (8, 40), (8,)]), ("left", [(27,), (40,), ()])):
            panels, _, _ = compute_panel_layout([30, 40, 30], 5, 8, mode)
            for i, positions in enumerate(expected):
                with self.subTest(mode=mode, panel=i):
                    marks = panel_marks(panels, i, 5, enabled=True)
                    self.assertEqual(marks.positions_mm if marks else (), positions)

    def test_no_marks_without_a_join_bleed_and_overlap(self):
        for widths, bleed, overlap, enabled in (
            ([30], 5, 8, True), ([30, 40], 0, 8, True),
            ([30, 40], 5, 0, True), ([30, 40], 5, 8, False),
        ):
            panels, _, _ = compute_panel_layout(widths, bleed, overlap)
            for i in range(len(panels)):
                self.assertIsNone(panel_marks(panels, i, bleed, enabled=enabled))

    def test_too_little_bleed_for_jpeg_warns_and_keeps_artwork_unchanged(self):
        estimate = estimate_export_job(
            widths_mm=[45, 45], height_mm=30, bleed_mm=1, overlap_mm=8, overlap_mode="shared",
            overlap_marks=True, dpi=150, color_mode="RGB", export_format="jpg", preserve_vectors=False,
        )
        self.assertIn("Overlap marks will be skipped", " ".join(estimate.warnings))
        options = ExportOptions(1, [45, 45], 30, 8, 150, self.root / "plain", export_fmt="jpg")
        plain = process_file(self.source, options).output_paths
        marked = process_file(self.source, replace(
            options, output_root=self.root / "marked", overlap_marks=True,
        )).output_paths
        for a, b in zip(plain, marked, strict=True):
            self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_pdf_strokes_only_reach_into_bleed_on_the_receiving_panels(self):
        for preserve, fit in ((False, "stretch"), (True, "stretch"), (True, "width"), (True, "height")):
            for mode, expected in (("shared", [(31,), (8, 40), (8,)]), ("left", [(27,), (40,), ()])):
                options = ExportOptions(
                    5, [30, 40, 30], 30, 8, 150, self.root / f"{preserve}-{fit}-{mode}",
                    overlap_mode=mode, overlap_marks=True, preserve_vectors=preserve, vector_fit_mode=fit,
                )
                paths = process_file(self.source, options).output_paths
                for path, positions in zip(paths, expected, strict=True):
                    with self.subTest(path=path), fitz.open(path) as doc:
                        page = doc[0]
                        strokes = [d for d in page.get_drawings() if d["stroke_opacity"] < 1]
                        self.assertEqual(len(strokes), 2 if positions else 0)
                        for stroke in strokes:
                            self.assertLessEqual(stroke["stroke_opacity"], 0.21)
                            seen = []
                            for op, p1, p2 in stroke["items"]:
                                self.assertEqual(op, "l")
                                self.assertAlmostEqual(p1.x, p2.x)
                                self.assertTrue(max(p1.y, p2.y) < page.rect.height / 8 or
                                                min(p1.y, p2.y) > 7 * page.rect.height / 8)
                                seen.append(round(pt_to_mm(p1.x), 3))
                            self.assertEqual(sorted(seen), sorted(positions * 2))

    def test_raster_marks_respect_color_mode_and_bottom_strip_offset(self):
        # Ten pixels/mm. The finished artwork begins after 30 pixels,
        # deliberately partway through both a JPEG block and a TIFF band.
        for fmt in ("tiff", "jpg"):
            for color in ("RGB", "CMYK"):
                options = ExportOptions(
                    3, [30, 40, 30], 30, 8, 254, self.root / f"{fmt}-{color}",
                    export_fmt=fmt, color_mode=color, overlap_mode="left",
                )
                with self.subTest(fmt=fmt, color=color), patch(
                    "src.artboard_cutter_core.raster_export._draw_window_size", return_value=(31, 4)
                ):
                    plain = process_file(self.source, options).output_paths
                    marked = process_file(self.source, replace(
                        options, output_root=options.output_root / "marked", overlap_marks=True,
                    )).output_paths
                    for a, b, x in zip(plain, marked, (250, 400, None), strict=True):
                        with Image.open(a) as original, Image.open(b) as result:
                            self.assertEqual(result.mode, color)
                            self.assertEqual(original.size, result.size)
                            diff = np.abs(np.asarray(original, dtype=int) - np.asarray(result)).max(axis=2)
                        if x is None:
                            self.assertFalse(diff.any())
                            continue
                        self.assertFalse(diff[30:-30].any())
                        self.assertFalse(diff[:, :x - 10].any() or diff[:, x + 10:].any())
                        for bleed in (diff[:30], diff[-30:]):
                            self.assertGreater(bleed[:, x - 1:x + 1].max(), 10)
                            self.assertLess(bleed.max(), 85)
