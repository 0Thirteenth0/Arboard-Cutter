"""Overlap ticks cannot serve as evidence that the artwork survived export."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.overlap_marks import paint_raster_marks


class MarkedRasterVerificationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "art.png"
        self.image = Image.new("RGB", (400, 200), "white")

    def options(self, fmt):
        # At 10 pixels/mm each panel is 220 x 200, with 20 bleed rows at each end.
        return ExportOptions(2, [18, 18], 16, 4, 254, self.root / fmt, export_fmt=fmt, overlap_marks=True)

    def test_jpeg_marks_cannot_hide_detail_lost_to_compression(self):
        # Each panel contains one faint pixel that JPEG quantizes to white.
        for x in (100, 300):
            self.image.putpixel((x, 100), (253, 253, 253))
        self.image.save(self.source, dpi=(254, 254))
        options = self.options("jpg")
        for marked in (False, True):
            with self.subTest(marked=marked):
                with self.assertRaisesRegex(ExportError, "blank|uniform"):
                    process_file(self.source, replace(options, overlap_marks=marked))
                self.assertEqual(list(options.output_root.iterdir()), [])

    def test_marks_alone_cannot_replace_a_previous_export(self):
        self.image.paste("navy", (0, 80, 400, 120))
        self.image.save(self.source, dpi=(254, 254))

        def lose_artwork(image, boxes, **kwargs):
            image.paste("white", (0, 0, image.width, image.height))
            paint_raster_marks(image, boxes, **kwargs)

        for fmt in ("tiff", "jpg"):
            with self.subTest(fmt=fmt):
                options = self.options(fmt)
                paths = process_file(self.source, options).output_paths
                previous = {path: path.read_bytes() for path in paths}
                with (
                    patch("src.artboard_cutter_core.raster_export.paint_raster_marks", lose_artwork),
                    self.assertRaisesRegex(ExportError, "blank|uniform"),
                ):
                    process_file(self.source, replace(options, overwrite=True))
                self.assertEqual({path: path.read_bytes() for path in options.output_root.iterdir()}, previous)

    def test_solid_artwork_with_or_without_detail_in_the_bleed_is_valid(self):
        for detail in (False, True):
            if detail:
                self.image.paste("black", (0, 0, 400, 8))
            self.image.save(self.source, dpi=(254, 254))
            for fmt in ("tiff", "jpg"):
                with self.subTest(detail=detail, fmt=fmt):
                    options = replace(self.options(fmt), overwrite=True)
                    paths = process_file(self.source, options).output_paths
                    self.assertEqual(len(paths), 2)
                    for path in paths:
                        with Image.open(path) as result:
                            body = result.crop((0, 20, 220, 180))
                            self.assertEqual(body.getextrema(), ((255, 255),) * 3)
                            self.assertLess(result.crop((0, 180, 220, 200)).getextrema()[0][0], 240)
