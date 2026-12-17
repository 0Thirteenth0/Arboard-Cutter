import re
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core.export import ExportOptions, process_file
from tests.test_lossless_16bit import _bundled_profile


class LosslessAlphaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _export(self, source, widths, *, overlap=0, page=0):
        options = ExportOptions(
            0, widths, 50, overlap, 1, self.root / "out", preserve_vectors=True, page_index=page,
        )
        return process_file(source, options).output_paths

    def _assert_panel(self, path, pixels, profile, *, associated=False, inverted=False):
        colors, alpha = pixels[:, :, :-1], pixels[:, :, -1]
        height, width, channels = colors.shape
        with fitz.open(path) as pdf:
            (image,) = pdf[0].get_images(full=True)
            base, mask = image[:2]
            self.assertGreater(mask, 0)
            self.assertEqual(pdf.xref_get_key(base, "SMask"), ("xref", f"{mask} 0 R"))
            # The painted image always has a straight mask in 16-bit PDFs.
            self.assertEqual(pdf.xref_get_key(mask, "Matte")[0], "null")
            kind, alternates = pdf.xref_get_key(base, "Alternates")
            if associated:
                self.assertEqual(kind, "array")
                match = re.fullmatch(
                    r"\[\s*<<\s*/Image\s+(\d+)\s+0\s+R\s*/DefaultForPrinting\s+false\s*>>\s*\]", alternates
                )
                self.assertIsNotNone(match, alternates)
                original = int(match.group(1))
                for key in ("ColorSpace", "Decode", "Width", "Height", "BitsPerComponent"):
                    self.assertEqual(pdf.xref_get_key(original, key), pdf.xref_get_key(base, key))
                self.assertEqual(pdf.xref_get_key(mask, "BitsPerComponent"), ("int", "16"))
                self.assertEqual(pdf.xref_stream(mask), alpha.astype(">u2").tobytes())
                # Independently compute the straight display samples, including
                # partly transparent, fully opaque and fully transparent colors.
                straight = colors.copy()
                visible = alpha != 0
                unscaled = colors[visible].astype(np.float64) * 65535 / alpha[visible, None]
                straight[visible] = np.minimum(np.floor(unscaled + 0.5), 65535).astype(np.uint16)
                self.assertEqual(pdf.xref_stream(base), straight.astype(">u2").tobytes())
                # Check the associated bytes independently, without inferring
                # them from the derived display pixels.
                base = original
                kind, ref = pdf.xref_get_key(base, "SMask")
                self.assertEqual(kind, "xref")
                mask = int(ref.split()[0])
            else:
                self.assertEqual(kind, "null")
            for xref, samples in ((base, colors), (mask, alpha)):
                self.assertEqual(pdf.xref_get_key(xref, "Subtype"), ("name", "/Image"))
                for key, value in (("BitsPerComponent", 16), ("Width", width), ("Height", height)):
                    self.assertEqual(pdf.xref_get_key(xref, key), ("int", str(value)))
                # Decoding the streams directly also checks colors hidden by zero opacity.
                actual = np.frombuffer(pdf.xref_stream(xref), dtype=">u2").reshape(samples.shape)
                np.testing.assert_array_equal(actual, samples)

            self.assertEqual(pdf.xref_get_key(mask, "ColorSpace"), ("name", "/DeviceGray"))
            self.assertIn(pdf.xref_get_key(mask, "Decode"), (("null", "null"), ("array", "[0 1]")))
            if inverted:
                self.assertEqual(pdf.xref_get_key(base, "Decode"), ("array", "[1 0]"))
            elif channels == 1:
                self.assertIn(pdf.xref_get_key(base, "Decode"), (("null", "null"), ("array", "[0 1]")))
            kind, matte = pdf.xref_get_key(mask, "Matte")
            if associated:
                self.assertEqual(kind, "array")
                self.assertEqual([float(x) for x in matte.strip("[]").split()], [int(inverted)] * channels)
            else:
                self.assertEqual(kind, "null")

            kind, space = pdf.xref_get_key(base, "ColorSpace")
            if profile is None:
                device = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[channels]
                self.assertEqual((kind, space), ("name", device))
            else:
                self.assertEqual(kind, "array")
                match = re.fullmatch(r"\[\s*/ICCBased\s+(\d+)\s+0\s+R\s*\]", space)
                self.assertIsNotNone(match, space)
                icc = int(match.group(1))
                self.assertEqual(pdf.xref_get_key(icc, "N"), ("int", str(channels)))
                self.assertEqual(pdf.xref_stream(icc), profile)

    def test_every_alpha_value_and_hidden_rgb_survive_panel_overlap(self):
        pixels = np.arange(256 * 256 * 4, dtype=np.uint16).reshape(256, 256, 4) * 173
        pixels[:, :, -1] = np.arange(65536, dtype=np.uint16).reshape(256, 256)
        pixels[0, 0, :3] = [1, 32768, 65535]
        source = self.root / "ramp.tiff"
        profile = _bundled_profile(fitz.csRGB)
        tifffile.imwrite(
            source, pixels, photometric="rgb", extrasamples="unassalpha", iccprofile=profile,
            byteorder="<", compression="lzw", predictor=True, rowsperstrip=17,
        )
        left, right = self._export(source, [128, 128], overlap=2)
        self._assert_panel(left, pixels[:, :129], profile)
        self._assert_panel(right, pixels[:, 127:], profile)

    def test_original_premultiplied_values_survive_all_opacities(self):
        alpha = np.arange(65536, dtype=np.uint16).reshape(256, 256)
        pixels = np.stack((alpha, alpha // 3, alpha // 2, alpha), axis=-1)
        pixels[0, 0, :3] = [1, 12345, 65535]  # Preserve hidden data even with a zero divisor.
        source = self.root / "premultiplied.tif"
        profile = _bundled_profile(fitz.csRGB)
        tifffile.imwrite(
            source, pixels, photometric="rgb", extrasamples="assocalpha", iccprofile=profile,
            byteorder="<", compression="lzw", predictor=True, rowsperstrip=17,
        )
        (panel,) = self._export(source, [256])
        self._assert_panel(panel, pixels, profile, associated=True)

    def test_tiled_planar_bigtiff_keeps_both_alpha_types_and_color_spaces(self):
        for photo, space in (
            ("rgb", fitz.csRGB), ("separated", fitz.csCMYK),
            ("minisblack", fitz.csGRAY), ("miniswhite", fitz.csGRAY),
        ):
            profile = _bundled_profile(space)
            for tag in ("unassalpha", "assocalpha"):
                with self.subTest(photometric=photo, alpha=tag):
                    channels = space.n + 1
                    pixels = np.arange(19 * 35 * channels, dtype=np.uint16).reshape(19, 35, channels) * 173
                    pixels[0, :7, -1] = [0, 1, 255, 256, 32768, 65534, 65535]
                    associated = tag == "assocalpha"
                    if associated:
                        colors = pixels[:, :, :-1].astype(np.uint32)
                        pixels[:, :, :-1] = (colors * pixels[:, :, -1:] + 32767) // 65535
                    source = self.root / f"{photo}-{tag}.tif"
                    tifffile.imwrite(
                        source, np.moveaxis(pixels, -1, 0), photometric=photo, extrasamples=tag,
                        iccprofile=profile, byteorder=">", planarconfig="separate", bigtiff=True,
                        tile=(16, 16), compression="deflate", predictor=True,
                    )
                    # A seam at 17.5 pixels shares column 17 in both the color and alpha streams.
                    left, right = self._export(source, [50, 50])
                    for path, region in ((left, pixels[:, :18]), (right, pixels[:, 17:])):
                        self._assert_panel(path, region, profile, associated=associated, inverted=photo == "miniswhite")

    def test_selected_unprofiled_page_keeps_constant_alpha(self):
        for opacity in (0, 65535):
            with self.subTest(opacity=opacity):
                source = self.root / f"constant-{opacity}.tif"
                pixels = np.arange(5 * 7 * 4, dtype=np.uint16).reshape(5, 7, 4) * 421
                pixels[:, :, -1] = opacity
                with tifffile.TiffWriter(source, byteorder=">") as tiff:
                    tiff.write(pixels[:, :, :3], photometric="rgb", iccprofile=_bundled_profile(fitz.csRGB))
                    tiff.write(pixels, photometric="rgb", extrasamples="unassalpha", rowsperstrip=2)
                (panel,) = self._export(source, [7], page=1)
                self._assert_panel(panel, pixels, None)

    def test_straight_and_premultiplied_red_render_with_opacity_applied_once(self):
        for tag in ("unassalpha", "assocalpha"):
            with self.subTest(alpha=tag):
                source = self.root / f"{tag}.tif"
                pixels = np.zeros((8, 24, 4), dtype=np.uint16)
                pixels[:, 8:16, 3] = 32768
                pixels[:, 16:, 3] = 65535
                pixels[:, :, 0] = pixels[:, :, 3] if tag == "assocalpha" else 65535
                tifffile.imwrite(source, pixels, photometric="rgb", extrasamples=tag)
                (panel,) = self._export(source, [150])
                with fitz.open(panel) as pdf:
                    # MuPDF returns 8-bit premultiplied RGBA on a transparent background.
                    pixmap = pdf[0].get_pixmap(alpha=True)
                    for x, opacity in ((1, 0), (3, 128), (5, 255)):
                        rgba = pixmap.pixel(x * pixmap.width // 6, pixmap.height // 2)
                        for value, expected in zip(rgba, (opacity, 0, 0, opacity), strict=True):
                            self.assertAlmostEqual(value, expected, delta=2)
