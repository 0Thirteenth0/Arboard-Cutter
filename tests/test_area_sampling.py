"""Check panel resampling against integer footprints, independent of the strip implementation."""

import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

import numpy as np
import tifffile

from src.artboard_cutter_core import pdf_io, raster_export
from src.artboard_cutter_core.export import ExportOptions, process_file


def _overlap_weights(source, output):
    # Express all edges in units of 1/output of a source pixel.
    a = np.arange(source, dtype=np.int64)[None, :] * output
    b = np.arange(output, dtype=np.int64)[:, None] * source
    return np.maximum(0, np.minimum(a + output, b + source) - np.maximum(a, b))


def _reference(pixels, width, height, alpha):
    full = np.iinfo(pixels.dtype).max
    h, w, _ = pixels.shape
    values = pixels.astype(np.int64)
    colors = values[:, :, :3]
    scale = (full // 255) * w * h
    if alpha:
        opacity = values[:, :, 3:]
        if alpha == "assocalpha":
            colors = np.minimum(colors, opacity) + (full - opacity)
        else:
            colors = colors * opacity + full * (full - opacity)
            scale *= full
    total = np.einsum(
        "yi,ijc,xj->yxc", _overlap_weights(h, height), colors, _overlap_weights(w, width), optimize=True
    )
    return ((2 * total + scale) // (2 * scale)).astype(np.uint8)


class AreaSamplingTests(unittest.TestCase):
    def test_overlaps_do_not_require_extra_decodes_or_change_the_common_sheet(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "art.tif"
        pixels = np.random.default_rng(81).integers(0, 256, (92, 284, 3), dtype=np.uint8)
        tifffile.imwrite(source, pixels, photometric="rgb", rowsperstrip=3)
        opts = ExportOptions(0, [20.875] * 4, 6.3, 2.5, 254, root / "out", export_fmt="tif")
        expected = _reference(pixels, 835, 63, None)
        with patch.object(pdf_io, "_area_sample", wraps=pdf_io._area_sample) as sample:
            panels = process_file(source, opts).output_paths
        for file, x in zip(panels, (0, 196, 405, 614), strict=True):
            actual = tifffile.imread(file)
            np.testing.assert_array_equal(actual, expected[:, x : x + actual.shape[1]])
        self.assertEqual(sample.call_count, len(panels))

    def test_integer_footprints_and_half_ties_across_panels_and_strips(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "input.tif"
        rng = np.random.default_rng(44)
        for dtype, alpha, panels in product((np.uint8, np.uint16), (None, "assocalpha", "unassalpha"), (1, 4)):
            with self.subTest(dtype=dtype, alpha=alpha, panels=panels):
                full = np.iinfo(dtype).max
                pixels = rng.integers(0, full + 1, (8, 90, 4 if alpha else 3), dtype=dtype)
                pixels[:, :, 0] = (pixels[:, :, 0] % 2) * full
                if alpha:
                    pixels[:, :, -1] = (pixels[:, :, -1] % 2) * full
                tifffile.imwrite(path, pixels, photometric="rgb", extrasamples=alpha, rowsperstrip=3)
                opts = ExportOptions(0, [6.6 / panels] * panels, 2.5, 0, 254, root / "out",
                                     export_fmt="tif", overwrite=True)
                with patch.object(raster_export, "MAX_TIFF_BAND_BYTES", 1032):
                    files = process_file(path, opts).output_paths
                actual = np.concatenate([tifffile.imread(f) for f in files], axis=1)
                np.testing.assert_array_equal(actual, _reference(pixels, 66, 25, alpha))
