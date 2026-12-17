"""Check the displayed result independently of how the PDF stores transparency."""

import shutil
import subprocess
import tempfile
import unittest
from itertools import product
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core.export import ExportOptions, process_file

_PDFTOPPM = shutil.which("pdftoppm")


def _render_mupdf(path):
    with fitz.open(path) as pdf:
        pixmap = pdf[0].get_pixmap(alpha=False)
        return np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)


def _render_poppler(path):
    subprocess.run(
        [_PDFTOPPM, "-singlefile", "-r", "72", path, path.with_suffix("")],
        check=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with Image.open(path.with_suffix(".ppm")) as image:
        return np.asarray(image)


class TransparencyRenderingTests(unittest.TestCase):
    def _check_rendering(self, render):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        # The original 24-by-64 reproducer rendered correctly only in the top
        # half. Vary opacity along both axes as a separate mask alignment check.
        levels = np.array([0, 16384, 32768, 49151, 65535], dtype=np.uint16)
        red = np.array([65535, 0, 0], dtype=np.uint16)
        mixed = np.array([[4199, 32640, 51949], [38005, 57208, 13773], [57951, 4318, 35749]], dtype=np.uint16)
        ramp = np.array([1, 257, 2049, 8191, 22005, 35489, 55555, 65535], dtype=np.uint16)
        patterns = {
            "half": (red, np.full((8, 3), 32768, dtype=np.uint16)),
            "varying": (red, levels[np.arange(24).reshape(8, 3) % len(levels)]),
            "mixed": (mixed, np.repeat(ramp[:, None], 3, axis=1)),
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # At 72 DPI, one inch across makes each 8x8 source cell 24x24 pixels.
            options = ExportOptions(0, [25.4], 25.4 * 64 / 24, 0, 72, root / "out", preserve_vectors=True)
            for pattern, icc, tag in product(patterns, (None, profile), ("unassalpha", "assocalpha")):
                with self.subTest(pattern=pattern, profile=bool(icc), alpha=tag):
                    source = root / f"{pattern}-{bool(icc)}-{tag}.tif"
                    colors, opacity = patterns[pattern]
                    cells = np.empty((8, 3, 4), dtype=np.uint16)
                    cells[:, :, 3] = opacity
                    if tag == "assocalpha":
                        cells[:, :, :3] = (colors.astype(np.uint32) * opacity[:, :, None] + 32767) // 65535
                    else:
                        cells[:, :, :3] = colors
                    rgba = cells.repeat(8, axis=0).repeat(8, axis=1)
                    tifffile.imwrite(source, rgba, photometric="rgb", extrasamples=tag, iccprofile=icc)
                    (panel,) = process_file(source, options).output_paths
                    rgb = render(panel)

                    # Compare cell centers to a single composition over white, independent
                    # of how the TIFF stores color. Allow for the readers' 8-bit rounding.
                    actual = rgb[12:192:24, 12:72:24]
                    alpha = opacity[:, :, None] / 65535
                    expected = np.rint(colors / 257 * alpha + 255 * (1 - alpha))
                    np.testing.assert_allclose(actual, expected, rtol=0, atol=3)

    def _check_equivalent_images(self, render):
        # Compare full renders within each reader so differences in color
        # management between readers do not obscure transparency failures.
        rng = np.random.default_rng(716)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            options = ExportOptions(0, [25.4], 38.1, 0, 72, root / "out", preserve_vectors=True)
            for photo, channels in (("minisblack", 1), ("miniswhite", 1), ("separated", 4)):
                with self.subTest(photometric=photo):
                    # Thirds of full scale and opacity multiples of three
                    # make premultiplication exact with no rounding.
                    colors = rng.integers(0, 4, (39, 25, channels), dtype=np.uint16) * 21845
                    opacity = rng.integers(1, 21846, (39, 25, 1), dtype=np.uint16) * 3
                    associated = (colors.astype(np.uint32) * opacity // 65535).astype(np.uint16)
                    renders = []
                    for tag, pixels in (("unassalpha", colors), ("assocalpha", associated)):
                        source = root / f"{photo}-{tag}.tif"
                        tifffile.imwrite(
                            source, np.concatenate((pixels, opacity), axis=2), photometric=photo,
                            planarconfig="contig", extrasamples=tag, byteorder=">", rowsperstrip=11,
                        )
                        (panel,) = process_file(source, options).output_paths
                        renders.append(render(panel))
                    np.testing.assert_array_equal(*renders)

    def test_mupdf_renders_16bit_alpha(self):
        self._check_rendering(_render_mupdf)
        self._check_equivalent_images(_render_mupdf)

    @unittest.skipUnless(_PDFTOPPM, "Poppler pdftoppm is unavailable on PATH")
    def test_poppler_renders_16bit_alpha(self):
        self._check_rendering(_render_poppler)
        self._check_equivalent_images(_render_poppler)
