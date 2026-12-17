"""Size and fidelity checks for 16-bit premultiplied PDF panels."""

import tempfile
import unittest
import zlib
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.verification import original_image_xref
from tests.test_lossless_16bit import _bundled_profile


class LosslessSizeTests(unittest.TestCase):
    def _check_panel(self, rgba, max_fraction, *, rowsperstrip=31):
        # Fixtures use uint32 arithmetic to premultiply before saving a uint16 TIFF.
        alpha = rgba[:, :, 3:]
        original = (rgba[:, :, :3] * alpha + 32767) // 65535
        pixels = np.concatenate((original, alpha), axis=2).astype(np.uint16)
        straight = (original * 65535 + alpha // 2) // np.maximum(alpha, 1)
        profile = _bundled_profile(fitz.csRGB)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "art.tif"
            tifffile.imwrite(
                source, pixels, photometric="rgb", extrasamples="assocalpha", iccprofile=profile,
                rowsperstrip=rowsperstrip,
            )
            options = ExportOptions(0, [128], 96, 0, 72, root / "out", preserve_vectors=True)
            (panel,) = process_file(source, options).output_paths
            # Recreate the old payload budget using the platform's own zlib.
            # Compare the complete new PDF against just those streams, with
            # no credit for the old page objects, dictionaries, or xref table.
            legacy_bytes = len(profile)
            with fitz.open(panel) as pdf:
                (image,) = pdf[0].get_images()
                display = image[0]
                alternate = original_image_xref(pdf, display)
                self.assertNotEqual(display, alternate)
                predictors = []
                for xref, colors, matte in (
                    (display, straight, ("null", "null")),
                    (alternate, original, ("array", "[0 0 0]")),
                ):
                    kind, space = pdf.xref_get_key(xref, "ColorSpace")
                    self.assertEqual(kind, "array")
                    name, icc, *_ = space.strip("[]").split()
                    self.assertEqual(name, "/ICCBased")
                    self.assertEqual(pdf.xref_get_key(int(icc), "N"), ("int", "3"))
                    self.assertEqual(pdf.xref_stream(int(icc)), profile)
                    kind, ref = pdf.xref_get_key(xref, "SMask")
                    self.assertEqual(kind, "xref")
                    mask = int(ref.split()[0])
                    self.assertEqual(pdf.xref_get_key(mask, "ColorSpace"), ("name", "/DeviceGray"))
                    self.assertEqual(pdf.xref_get_key(mask, "Matte"), matte)
                    for stream, values in ((xref, colors), (mask, alpha)):
                        self.assertEqual(pdf.xref_get_key(stream, "BitsPerComponent"), ("int", "16"))
                        raw = values.astype(">u2").tobytes()
                        self.assertEqual(pdf.xref_stream(stream), raw)
                        # Feed the same row boundaries as the pre-optimization
                        # writer. Some zlib builds change block sizes by a byte.
                        compressor = zlib.compressobj(level=1)
                        chunk = rowsperstrip * (len(raw) // len(pixels))
                        plain_size = sum(
                            len(compressor.compress(raw[i : i + chunk])) for i in range(0, len(raw), chunk)
                        ) + len(compressor.flush())
                        legacy_bytes += plain_size
                        self.assertLessEqual(len(pdf.xref_stream_raw(stream)), plain_size)
                        predictors.append(pdf.xref_get_key(stream, "DecodeParms/Predictor")[1])
            self.assertLess(panel.stat().st_size, legacy_bytes * max_fraction)
            return predictors

    def test_flat_artwork_is_smaller(self):
        y, x = np.indices((384, 512), dtype=np.uint32)
        palette = np.array([
            [65535, 0, 16384, 65535], [1024, 3137, 0, 12345],
            [1024, 50000, 63573, 32769], [0, 0, 0, 0],
        ], dtype=np.uint32)
        self._check_panel(palette[(x // 64 + y // 48) % 4], max_fraction=0.75)

    def test_color_and_opacity_ramps_are_smaller(self):
        y, x = np.indices((384, 512), dtype=np.uint32)
        ramp = np.stack((x * 127, y * 171, (x + y) * 73, x * 53 + y * 100), axis=2)
        # A full color strip spans multiple prediction buffers.
        self._check_panel(ramp, max_fraction=0.75, rowsperstrip=384)

    def test_grain_does_not_significantly_inflate(self):
        noise = np.random.default_rng(28).integers(0, 65536, (384, 512, 4), dtype=np.uint32)
        self._check_panel(noise, max_fraction=1.02)

    def test_opaque_noise_and_constant_mask_choose_encodings_independently(self):
        noise = np.random.default_rng(38).integers(0, 65536, (32768, 1, 4), dtype=np.uint32)
        noise[:, :, 3] = 65535
        # On a one-pixel-wide panel the PNG row tags add enough overhead
        # to make both noisy color streams larger, while the masks shrink.
        predictors = self._check_panel(noise, max_fraction=1.01, rowsperstrip=4096)
        self.assertEqual(predictors, ["null", "15", "null", "15"])
