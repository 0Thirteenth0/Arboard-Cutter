"""Independent checks on low-alpha samples, printed colors and physical page sizes."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.lossless_tiff_pdf import inspect_lossless_tiff
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.verification import original_image_xref
from tests.test_lossless_16bit import _bundled_profile
from tests.test_transparency_rendering import _PDFTOPPM, _render_mupdf, _render_poppler


class NativePdfTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def export(self, source, width=25.4, height=25.4):
        options = ExportOptions(0, [width], height, 0, 72, self.root, preserve_vectors=True)
        return process_file(source, options).output_paths[0]

    def test_straight_samples_survive_low_and_zero_opacity(self):
        profile = _bundled_profile(fitz.csRGB)
        pixels = np.full((80, 80, 4), [123, 79, 251, 255], np.uint8)
        pixels[:, :, 3] = np.repeat([0, 1, 10, 128, 255], 16)
        for big in (False, True):
            with self.subTest(bigtiff=big):
                source = self.root / f"straight-{big}.tif"
                tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="unassalpha",
                                 bigtiff=big, iccprofile=profile)
                with fitz.open(self.export(source)) as pdf:
                    image, mask = pdf[0].get_images()[0][:2]
                    self.assertEqual(pdf.xref_stream(image), pixels[:, :, :3].tobytes())
                    self.assertEqual(pdf.xref_stream(mask), pixels[:, :, 3].tobytes())
                    ref = int(pdf.xref_get_key(image, "ColorSpace")[1].split()[1])
                    self.assertEqual(pdf.xref_stream(ref), profile)

    def test_lossless_orientation_guard_includes_fallback_layouts(self):
        for mode in ("minisblack", "palette"):
            with self.subTest(mode=mode):
                source = self.root / f"{mode}.tif"
                palette = np.tile(np.arange(256, dtype=np.uint16) * 257, (3, 1))
                tifffile.imwrite(source, np.zeros((40, 60), dtype=np.uint8), photometric=mode,
                                 colormap=palette if mode == "palette" else None,
                                 extratags=[(274, "H", 1, 6, False)])
                with self.assertRaisesRegex(ExportError, "orientation"):
                    self.export(source)
                with self.assertRaisesRegex(ValueError, "orientation"):
                    inspect_lossless_tiff(source)

    def test_unknown_tiff_photometric_is_an_actionable_preflight_error(self):
        source = self.root / "unknown.tif"
        for dtype in (np.uint8, np.uint16):
            with self.subTest(dtype=dtype):
                tifffile.imwrite(source, np.zeros((8, 8, 3), dtype=dtype), photometric="rgb")
                with tifffile.TiffFile(source, mode="r+b") as tif:
                    tif.pages[0].tags[262].overwrite(657)
                with self.assertLogs("tifffile"), self.assertRaisesRegex(ValueError, "photometric.*657"):
                    inspect_lossless_tiff(source)

    def check_cmyk(self, render):
        icc = _bundled_profile(fitz.csCMYK)
        renders = []
        for tag, values in (("assocalpha", [168, 42, 84, 0, 210]), ("unassalpha", [204, 51, 102, 0, 210])):
            source = self.root / f"cmyk-{tag}.tif"
            pixels = np.full((72, 72, 5), values, np.uint8)
            tifffile.imwrite(source, pixels, photometric="separated", extrasamples=tag,
                             iccprofile=icc, bigtiff=True)
            panel = self.export(source)
            with fitz.open(panel) as pdf:
                painted = pdf[0].get_images()[0][0]
                orig = original_image_xref(pdf, painted)
                mask = int(pdf.xref_get_key(orig, "SMask")[1].split()[0])
                ref = int(pdf.xref_get_key(orig, "ColorSpace")[1].split()[1])
                self.assertEqual(pdf.xref_stream(orig), pixels[:, :, :4].tobytes())
                self.assertEqual(pdf.xref_stream(mask), pixels[:, :, 4].tobytes())
                self.assertEqual(pdf.xref_stream(ref), icc)
            renders.append(render(panel))
        np.testing.assert_array_equal(*renders)

    def test_cmyk_alpha_equivalence_mupdf(self):
        self.check_cmyk(_render_mupdf)

    @unittest.skipUnless(_PDFTOPPM, "Poppler is unavailable")
    def test_cmyk_alpha_equivalence_poppler(self):
        self.check_cmyk(_render_poppler)

    def test_large_panel_size_in_points_and_at_tenth_scale(self):
        # Each reader must see the physical size even when it ignores UserUnit.
        for w, h, expected in ((5080, 254, (1440, 72)), (6000, 254, (1701, 72)),
                               (10400, 254, (2949, 72)), (254, 6000, (72, 1701))):
            with self.subTest(mm=(w, h)):
                source = self.root / f"large-{w}-{h}.tif"
                pixels = np.full((32, 32, 4), [32768, 0, 0, 32768], np.uint16)
                tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="assocalpha")
                panel = self.export(source, w, h)
                with fitz.open(panel) as pdf:
                    page = pdf[0]
                    pix = page.get_pixmap(matrix=fitz.Matrix(.1, .1))
                    self.assertEqual((pix.width, pix.height), expected)
                    self.assertAlmostEqual(page.mediabox.width, w * 72 / 25.4, delta=.01)
                    self.assertAlmostEqual(page.mediabox.height, h * 72 / 25.4, delta=.01)
                if _PDFTOPPM:
                    subprocess.run([_PDFTOPPM, "-singlefile", "-r", "7.2", panel, self.root / "page"],
                                   check=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    with Image.open(self.root / "page.ppm") as proof:
                        self.assertEqual(proof.size, expected)
                        self.assertGreater(proof.getpixel((proof.width - 2, proof.height - 2))[0], 250)
                        self.assertLess(proof.getpixel((proof.width - 2, proof.height - 2))[1], 140)

    def test_preflight_uses_decoded_size_for_compressed_sources(self):
        for bits in (8, 16):
            for straight in (False, True):
                with self.subTest(bits=bits, straight=straight):
                    x = np.arange(1024, dtype=f"uint{bits}")
                    pixels = np.tile(np.stack([x, x, x, x] if straight else [x, x, x], axis=1), (512, 1, 1))
                    source = self.root / f"gradient-{bits}-{straight}.tif"
                    tifffile.imwrite(source, pixels, photometric="rgb", compression="deflate", predictor=True,
                                     extrasamples="unassalpha" if straight else None)
                    _, image = inspect_lossless_tiff(source)
                    with patch("src.artboard_cutter_core.preflight.shutil.disk_usage") as space:
                        space.return_value.free = 500_000
                        estimate = estimate_export_job(
                            widths_mm=[25.4], height_mm=25.4, bleed_mm=0, overlap_mm=0, overlap_mode="shared",
                            dpi=None, color_mode="RGB", export_format="PDF", preserve_vectors=True,
                            output_root=self.root, source_size_bytes=source.stat().st_size, tiff_image=image,
                        )
                    self.assertGreaterEqual(estimate.estimated_disk_bytes, pixels.nbytes)
                    self.assertGreaterEqual(estimate.estimated_disk_bytes, self.export(source).stat().st_size)
                    self.assertTrue(any("disk" in warning for warning in estimate.warnings))

    def test_preflight_warns_for_oversized_boxes_including_bleed(self):
        for w, h, bleed, warn in ((5080, 254, 0, False), (5079, 254, 1, True), (254, 6000, 0, True)):
            with self.subTest(size=(w, h)):
                estimate = estimate_export_job(
                    widths_mm=[w], height_mm=h, bleed_mm=bleed, overlap_mm=0, overlap_mode="shared",
                    dpi=None, color_mode="RGB", export_format="PDF", preserve_vectors=True, source_size_bytes=20,
                )
                self.assertEqual(any("5,080" in warning for warning in estimate.warnings), warn)
