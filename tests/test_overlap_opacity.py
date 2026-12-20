"""Check the actual printed extent and strength of the top and bottom marks."""

import re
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
from src.artboard_cutter_core.overlap_marks import mark_length_mm, raster_mark_ranges
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.units import pt_to_mm
from src.artboard_cutter_core.verification import verify_pdf_output


class OverlapOpacityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.png = self.root / "white.png"
        Image.new("RGB", (500, 280), "white").save(self.png)
        self.pdf = self.root / "source.pdf"
        with fitz.open() as doc:
            doc.new_page(width=500, height=280).draw_rect((5, 5, 495, 275), fill=(1, 1, 1), color=None)
            doc.save(self.pdf)
        self.opts = ExportOptions(
            4, [21, 21], 20, 6, 254, self.root / "out", overlap_marks=True, overwrite=True,
        )

    def test_half_bleed_with_outside_endpoints(self):
        for bleed in (0, 0.1, 1, 3.175, 4, 20):
            self.assertEqual(mark_length_mm(bleed), bleed / 2)
        for jpeg in (False, True):
            self.assertEqual(raster_mark_ranges(4, 28, 280, jpeg=jpeg), ((0, 20), (260, 280)))
            self.assertEqual(raster_mark_ranges(3, 36, 360, jpeg=jpeg), ((0, 15), (345, 360)))

    def test_invalid_opacity_cannot_publish_marks(self):
        for value in (-1, 101, 10.5, True, "NaN"):
            with self.subTest(value=value), self.assertRaisesRegex(ExportError, "opacity"):
                process_file(self.png, replace(self.opts, overlap_mark_opacity=value))

    def test_partial_final_jpeg_block_cannot_leave_a_one_row_bottom_mark(self):
        # 105 rows, of which 8.51 at each end are bleed. The last JPEG
        # block only has one row. Extending into its neighbor would hit trim.
        self.assertEqual(raster_mark_ranges(3, 37, 105, jpeg=True), ())
        self.assertEqual(raster_mark_ranges(3, 37, 105, jpeg=False), ((0, 4), (101, 105)))
        estimate = estimate_export_job(
            widths_mm=[40, 40], height_mm=31, bleed_mm=3, overlap_mm=10, overlap_mode="shared",
            overlap_marks=True, dpi=72, color_mode="RGB", export_format="jpg", preserve_vectors=False,
        )
        self.assertIn("Overlap marks will be skipped", " ".join(estimate.warnings))

    def test_fitted_pdf_cannot_silently_omit_or_misregister_requested_marks(self):
        # Both sources are 500 x 280. At 28 mm high they cover 50 mm,
        # leaving 6 mm unfilled on the last panel of a 56 mm layout.
        # Fitting to a 10 mm width leaves less height than two 4 mm bleeds.
        for source in (self.pdf, self.png):
            for fit, widths, overlap in (("height", [24, 24], 6), ("width", [1, 1], 0.5)):
                for mode in ("shared", "left"):
                    with self.subTest(source=source, fit=fit, mode=mode):
                        options = replace(
                            self.opts, preserve_vectors=True, vector_fit_mode=fit, widths_mm=widths,
                            overlap_mm=overlap, overlap_mode=mode,
                        )
                        paths = process_file(source, replace(options, overlap_mark_opacity=0)).output_paths
                        previous = [p.read_bytes() for p in paths]
                        with self.assertRaisesRegex(ExportError, "Overlap marks"):
                            process_file(source, options)
                        self.assertEqual([p.read_bytes() for p in paths], previous)

    def test_every_pdf_writer_draws_two_half_bleed_strokes_at_selected_opacity(self):
        for source, preserve in ((self.pdf, False), (self.pdf, True), (self.png, True)):
            for percent in (0, 1, 20, 37, 100):
                with self.subTest(source=source, preserve=preserve, percent=percent):
                    options = replace(self.opts, preserve_vectors=preserve, overlap_mark_opacity=percent)
                    paths = process_file(source, options).output_paths
                    for path in paths:
                        with fitz.open(path) as doc:
                            lines = [d for d in doc[0].get_drawings() if d["type"] == "s"]
                            self.assertEqual(len(lines), 2 if percent else 0)
                            for drawing, opacity in zip(lines, (percent * 0.007, percent / 100)):
                                self.assertAlmostEqual(drawing["stroke_opacity"], opacity, places=5)
                                bounds = []
                                for op, p, q in drawing["items"]:
                                    self.assertEqual(op, "l")
                                    bounds.append(sorted(round(pt_to_mm(y), 4) for y in (p.y, q.y)))
                                self.assertEqual(sorted(bounds), [[0, 2], [26, 28]])

    def test_pixel_outputs_follow_opacity_and_stay_at_both_outer_edges(self):
        for fmt in ("tif", "jpg"):
            for percent in (0, 10, 37, 100):
                with self.subTest(fmt=fmt, percent=percent):
                    options = replace(self.opts, export_fmt=fmt, overlap_mark_opacity=percent)
                    for i, path in enumerate(process_file(self.png, options).output_paths):
                        with Image.open(path) as image:
                            pixels = np.asarray(image)[:, :, 0]
                        x = (220, 60)[i]
                        self.assertEqual(pixels.shape, (280, 280))
                        if not percent:
                            self.assertTrue((pixels == 255).all())
                            continue
                        for y in (0, 19, 260, 279):
                            self.assertAlmostEqual(
                                int(pixels[y, x]), 255 * (1 - percent / 100), delta=7 if fmt == "jpg" else 1,
                            )
                        # DCT quantization can alter a partial block in JPEG.
                        margin = 24 if fmt == "jpg" else 20
                        self.assertTrue((pixels[margin:-margin] == 255).all())

    def test_touching_marks_do_not_double_the_selected_ink_strength(self):
        options = replace(
            self.opts, widths_mm=[30, 10.08, 30], overlap_mm=10, dpi=508, export_fmt="tif",
        )
        path = process_file(self.png, options).output_paths[1]
        with Image.open(path) as image:
            self.assertEqual(image.getextrema()[0][0], 204)

    def test_changed_pdf_opacity_is_rejected_before_publication(self):
        def change_opacity(path, **kwargs):
            # Keep xref offsets, page commands and image bytes intact.
            raw, count = re.subn(
                rb"/CA\s*0?\.37(?!\d)", lambda m: b"/CA 1".ljust(len(m[0])), path.read_bytes(),
            )
            self.assertEqual(count, 1)
            path.write_bytes(raw)
            return verify_pdf_output(path, **kwargs)

        for source, renderer in ((self.pdf, "vector_export"), (self.pdf, "raster_export"), (self.png, "lossless_tiff_pdf")):
            with self.subTest(renderer=renderer), patch(
                f"src.artboard_cutter_core.{renderer}.verify_pdf_output", side_effect=change_opacity,
            ):
                options = replace(self.opts, overlap_mark_opacity=37, preserve_vectors=renderer != "raster_export")
                with self.assertRaisesRegex(ExportError, "opacity"):
                    process_file(source, options)
                self.assertEqual(list(options.output_root.iterdir()), [])
