"""Native TIFF placement should honor the same PDF fit choices as vector placement."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import pt_to_mm
from src.artboard_cutter_core.verification import original_image_xref


class NativeTiffFitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _source(self, name, bits=8, alpha=None, dpi=(72, 72)):
        path = self.root / f"{name}.tif"
        samples = np.zeros((72, 144, 4 if alpha else 3), dtype=f"uint{bits}")
        maximum = (1 << bits) - 1
        samples[:, :72, 0] = samples[:, 72:, 1] = maximum
        if alpha:
            samples[:, :, 3] = maximum
        tifffile.imwrite(
            path, samples, photometric="rgb", resolution=dpi, extrasamples=alpha
        )
        return path, samples

    def _export(self, path, fit, widths=(25.4, 25.4), height=50.8):
        options = ExportOptions(
            0,
            list(widths),
            height,
            0,
            72,
            self.root,
            preserve_vectors=True,
            vector_fit_mode=fit,
        )
        return process_file(path, options).output_paths

    def test_fitted_panels_keep_original_pixels_and_mask_at_source_depth(self):
        for bits, alpha in ((8, None), (8, "unassalpha"), (16, "assocalpha")):
            for fit, panel_height, columns in (
                ("width", 72, 72),
                ("height", 144, 36),
                ("stretch", 144, 72),
            ):
                with self.subTest(bits=bits, alpha=alpha, fit=fit):
                    path, source = self._source(f"{fit}-{bits}-{alpha}", bits, alpha)
                    panels = self._export(path, fit)
                    for i, panel in enumerate(panels):
                        crop = source[:, i * columns : (i + 1) * columns].astype(
                            f">u{bits // 8}"
                        )
                        with fitz.open(panel) as doc:
                            self.assertEqual(
                                doc[0].rect, fitz.Rect(0, 0, 72, panel_height)
                            )
                            original = original_image_xref(
                                doc, doc[0].get_images()[0][0]
                            )
                            self.assertEqual(
                                doc.xref_stream(original), crop[:, :, :3].tobytes()
                            )
                            if alpha:
                                mask = doc.xref_get_key(original, "SMask")[1]
                                self.assertEqual(
                                    doc.xref_stream(int(mask.split()[0])),
                                    crop[:, :, 3].tobytes(),
                                )

    def test_width_fit_uses_both_resolution_axes_for_physical_aspect(self):
        path, _ = self._source("rectangular-pixels", dpi=(144, 72))
        (panel,) = self._export(path, "width", widths=[25.4])
        with fitz.open(panel) as doc:
            self.assertEqual(doc[0].rect, fitz.Rect(0, 0, 72, 72))

    def test_partial_height_fit_centers_remaining_artwork_in_last_panel(self):
        source, _ = self._source("partial")
        _, panel = self._export(source, "height", widths=[38.1, 25.4], height=25.4)
        with fitz.open(panel) as doc:
            pix = doc[0].get_pixmap()
            self.assertEqual(pix.pixel(17, 36), (255, 255, 255))
            self.assertEqual(pix.pixel(18, 36), (0, 255, 0))
            self.assertEqual(pix.pixel(53, 36), (0, 255, 0))
            self.assertEqual(pix.pixel(54, 36), (255, 255, 255))

    def test_invalid_fits_and_entirely_empty_crops_do_not_publish(self):
        for fit in ("diagonal", "height"):
            with self.subTest(fit=fit):
                source, _ = self._source(fit)
                with self.assertRaisesRegex(ExportError, "fit mode|outside"):
                    self._export(source, fit, widths=[50.8, 25.4], height=25.4)
                self.assertFalse(list(self.root.glob("*.pdf")))

    def test_fractional_source_pixel_stays_clipped_at_partial_panel_margin(self):
        source, _ = self._source("fraction")
        # At two points per pixel the first 217 points use 108.5 pixels.
        # The final panel has 71 points of artwork and 18 points on each side.
        _, panel = self._export(source, "height", [pt_to_mm(217), pt_to_mm(107)])
        with fitz.open(panel) as doc:
            pix = doc[0].get_pixmap()
            self.assertEqual(pix.pixel(17, 72), (255, 255, 255))
            self.assertEqual(pix.pixel(18, 72), (0, 255, 0))
            self.assertEqual(pix.pixel(88, 72), (0, 255, 0))
            self.assertEqual(pix.pixel(89, 72), (255, 255, 255))
