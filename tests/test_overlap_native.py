"""Registration marks must stay separate from the full-depth image and alpha."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import imagecodecs
import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import pt_to_mm
from src.artboard_cutter_core.verification import original_image_xref
from tests.test_lossless_16bit import _bundled_profile
from tests.test_transparency_rendering import _PDFTOPPM, _render_mupdf, _render_poppler


class NativeOverlapMarkTests(unittest.TestCase):
    def _export_pair(self, source, mode):
        options = ExportOptions(
            bleed_mm=pt_to_mm(9), widths_mm=[pt_to_mm(72), pt_to_mm(90)], height_mm=pt_to_mm(90),
            overlap_mm=pt_to_mm(18), overlap_mode=mode, dpi=72, preserve_vectors=True,
            output_root=source.parent / mode / "plain",
        )
        marked = replace(options, overlap_marks=True, output_root=source.parent / mode / "marked")
        return process_file(source, options).output_paths, process_file(source, marked).output_paths

    def _check_samples(self, path, pixels, profile):
        with fitz.open(path) as doc:
            [image] = doc[0].get_images()
            painted, mask, width, height, bits = image[:5]
            self.assertEqual((height, width, bits), (*pixels.shape[:2], 16))
            original = original_image_xref(doc, painted)
            self.assertNotEqual(painted, original)
            original_mask = int(doc.xref_get_key(original, "SMask")[1].split()[0])
            self.assertEqual(doc.xref_stream(original), pixels[:, :, :3].astype(">u2").tobytes())
            for ref in (mask, original_mask):
                self.assertEqual(doc.xref_get_key(ref, "BitsPerComponent"), ("int", "16"))
                self.assertEqual(doc.xref_stream(ref), pixels[:, :, 3].astype(">u2").tobytes())
            for ref in (painted, original):
                icc = int(doc.xref_get_key(ref, "ColorSpace")[1].split()[1])
                self.assertEqual(doc.xref_stream(icc), profile)

    def _check_readers(self, plain, path, x):
        readers = [_render_mupdf]
        if _PDFTOPPM:
            readers.append(_render_poppler)
        for render in readers:
            with self.subTest(reader=render.__name__):
                self._check_render(render(plain), render(path), x)

    def _check_render(self, before, after, x):
        self.assertEqual(before.shape, after.shape)
        delta = np.abs(after.astype(np.int16) - before).max(axis=2)
        if x is None:
            self.assertFalse(delta.any(), "The panel on the right must remain unmarked in Left mode.")
            return
        # The 72 DPI proofs have a nine-pixel bleed. Allow antialiasing across
        # the narrow line, but no paint at the seam or in the finished artwork.
        self.assertFalse(delta[9:-9].any())
        self.assertFalse(delta[:, :x - 2].any() or delta[:, x + 2:].any())
        for edge in (delta[:9], delta[-9:]):
            self.assertGreater(edge.max(), 0)
            self.assertLess(edge.max(), 85, "The alignment mark should be faint.")

    def test_premultiplied_tiff_retains_samples_and_marks_only_receiving_bleeds(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "associated.tif"
        profile = _bundled_profile(fitz.csRGB)
        alpha = np.full((108, 180), 32768, dtype=np.uint16)
        alpha[9:-9] = np.arange(90 * 180, dtype=np.uint16).reshape(90, 180) * 173
        pixels = np.stack((alpha, alpha // 3, alpha // 7, alpha), axis=-1)
        pixels[9, 0, :3] = [7, 32001, 65535]  # Hidden samples at zero alpha.
        tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="assocalpha", iccprofile=profile)

        # One source pixel per PDF point. The seam is at 9 + 72 = 81,
        # so the shared overlap spans [72, 90] and the left overlap [63, 81].
        for mode, panels in (
            ("shared", ((0, 90, 72), (72, 180, 18))),
            ("left", ((0, 81, 63), (63, 180, None))),
        ):
            before, after = self._export_pair(source, mode)
            for plain, path, (start, end, x) in zip(before, after, panels, strict=True):
                with self.subTest(mode=mode, panel=path.name):
                    self._check_samples(path, pixels[:, start:end], profile)
                    self._check_readers(plain, path, x)

    def test_png_marks_remain_visible_on_both_black_and_white_bleed(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "contrast.png"
        pixels = np.zeros((108, 180, 3), dtype=np.uint16)
        pixels[54:] = 65535
        source.write_bytes(imagecodecs.png_encode(pixels))
        before, after = self._export_pair(source, "shared")
        with fitz.open(after[0]) as doc:
            [image] = doc[0].get_images()
            self.assertEqual(doc.xref_stream(image[0]), pixels[:, :90].astype(">u2").tobytes())
        self._check_readers(before[0], after[0], 72)
