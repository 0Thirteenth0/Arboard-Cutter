"""A blank-panel probe must sample the same artwork as the panel."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import PropertyMock, patch

import numpy as np
import pymupdf as fitz
from PIL import Image

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import mm_to_pt
from src.artboard_cutter_core.verification import pixmap_is_unicolor


class RasterBlankDetectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out"

    def _split_art(self, panel_mm):
        src = self.root / f"split-{panel_mm}.pdf"
        seam = mm_to_pt(panel_mm)
        with fitz.open() as doc:
            page = doc.new_page(width=2 * seam, height=72)
            page.draw_rect((0, 0, seam, 72), color=None, fill=(1, 0, 0))
            page.draw_rect((seam, 0, 2 * seam, 72), color=None, fill=(0, 1, 0))
            doc.save(src)
        return src

    def test_uniform_check_reads_native_samples_including_the_last_pixel(self):
        # MuPDF's per-pixel Python property can take minutes on a solid print.
        with patch.object(fitz.Pixmap, "is_unicolor", new_callable=PropertyMock) as slow:
            for space in (fitz.csGRAY, fitz.csRGB, fitz.csCMYK):
                with self.subTest(channels=space.n):
                    color = bytes(range(1, 1 + space.n))
                    data = color * (257 * 517)
                    flat = fitz.Pixmap(space, 257, 517, data, False)
                    changed = fitz.Pixmap(space, 257, 517, data[:-1] + b"\xff", False)
                    self.assertTrue(pixmap_is_unicolor(flat))
                    self.assertFalse(pixmap_is_unicolor(changed))
            slow.assert_not_called()

    def test_solid_adjacent_panels_pass_at_fractional_and_integral_probe_seams(self):
        # The 12 DPI probe puts the first seam at 47.24 px or 60 px.
        # Both seams are exactly on a pixel boundary at 254 DPI.
        for width in (100, 127):
            src = self._split_art(width)
            for fmt in ("pdf", "tiff", "jpg"):
                with self.subTest(panel_mm=width, fmt=fmt):
                    options = ExportOptions(0, [width, width], 25.4, 0, 254, self.out, export_fmt=fmt)
                    panels = process_file(src, options).output_paths
                    for path, color in zip(panels, [(255, 0, 0), (0, 255, 0)], strict=True):
                        if fmt == "pdf":
                            with fitz.open(path) as pdf:
                                pix = fitz.Pixmap(pdf, pdf[0].get_images()[0][0])
                                self.assertEqual((pix.width, pix.height), (width * 10, 254))
                                self.assertEqual(pix.pixel(200, 75), color)
                        else:
                            with Image.open(path) as image:
                                self.assertEqual(image.size, (width * 10, 254))
                                np.testing.assert_allclose(image.getpixel((200, 75)), color, rtol=0, atol=2)

    def test_failed_high_resolution_render_still_blocks_publication(self):
        src = self._split_art(100)
        render = fitz.Page.get_pixmap

        def blank_at_high_dpi(page, **kwargs):
            if kwargs["matrix"].a > 1:
                return fitz.Pixmap(fitz.csRGB, 2000, 254, b"\xff" * (2000 * 254 * 3), False)
            return render(page, **kwargs)

        for fmt in ("pdf", "tiff", "jpg"):
            with self.subTest(fmt=fmt), patch.object(fitz.Page, "get_pixmap", blank_at_high_dpi):
                options = ExportOptions(0, [200], 25.4, 0, 254, self.out, export_fmt=fmt)
                with self.assertRaisesRegex(ExportError, "blank"):
                    process_file(src, options)
                self.assertEqual(list(self.out.iterdir()), [])
