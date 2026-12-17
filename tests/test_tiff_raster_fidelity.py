"""Regression tests for associated TIFF colors and source-profile handling."""

import tempfile
import unittest
from io import BytesIO
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.verification import original_image_xref
from tests.test_lossless_16bit import _bundled_profile
from tests.test_transparency_rendering import _PDFTOPPM, _render_mupdf, _render_poppler


class TiffRasterFidelityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.srgb = self.root / "sRGB.icc"
        self.srgb.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())

    def _export(self, src, *, page=0, lossless=False, fmt="pdf", **kwargs):
        outdir = self.root / ("lossless" if lossless else "raster")
        options = ExportOptions(
            0, [25.4], 25.4, 0, 72, outdir, export_fmt=fmt, preserve_vectors=lossless,
            page_index=page, **kwargs,
        )
        return process_file(src, options).output_paths[0]

    def _red(self, bits, big, associated):
        src = self.root / f"red-{bits}-{big}-{associated}.tif"
        full = 2**bits - 1
        rgba = np.zeros((24, 24, 4), dtype=f"uint{bits}")
        rgba[:, :, 3] = np.repeat([0, (full + 1) // 2, full], 8)
        rgba[:, :, 0] = rgba[:, :, 3] if associated else full
        tifffile.imwrite(
            src, rgba, photometric="rgb", resolution=(72, 72), bigtiff=big,
            extrasamples="assocalpha" if associated else "unassalpha",
            iccprofile=self.srgb.read_bytes(),
        )
        return src, rgba

    def test_preview_and_raster_apply_opacity_once(self):
        expected = [[255, 255, 255], [255, 127, 127], [255, 0, 0]]
        for bits in (8, 16):
            for big in (False, True):
                for associated in (True, False):
                    with self.subTest(bits=bits, big=big, associated=associated):
                        src, _ = self._red(bits, big, associated)
                        with open_pdf_robust(src) as doc:
                            pix = doc.load_page(0).get_pixmap(alpha=False)
                            actual = [pix.pixel(x, 12) for x in (4, 12, 20)]
                        np.testing.assert_allclose(actual, expected, atol=2, rtol=0)
                        rgb = _render_mupdf(self._export(src))
                        np.testing.assert_allclose(rgb[36, 12::24], expected, atol=2, rtol=0)
                        with Image.open(self._export(src, fmt="tiff")) as image:
                            np.testing.assert_allclose(np.asarray(image)[36, 12::24], expected, atol=2, rtol=0)

    def test_associated_page_in_mixed_tiff(self):
        source = self.root / "two-pages.tif"
        with tifffile.TiffWriter(source) as writer:
            writer.write(np.full((24, 24), 90, dtype=np.uint8), resolution=(72, 72), photometric="minisblack")
            red = np.full((24, 24, 4), [128, 0, 0, 128], dtype=np.uint8)
            writer.write(red, photometric="rgb", resolution=(72, 72), extrasamples="assocalpha")
        with open_pdf_robust(source) as doc:
            self.assertEqual(doc.page_count, 2)
            pix = doc.load_page(1).get_pixmap(alpha=False)
            np.testing.assert_allclose(pix.pixel(12, 12), [255, 127, 127], atol=1, rtol=0)
        for lossless in (False, True):
            rgb = _render_mupdf(self._export(source, page=1, lossless=lossless))
            np.testing.assert_allclose(rgb[36, 36], [255, 127, 127], atol=2, rtol=0)

    def test_unitless_associated_tiff_keeps_default_physical_size(self):
        src = self.root / "unitless.tif"
        red = np.full((48, 96, 4), [128, 0, 0, 128], dtype=np.uint8)
        tifffile.imwrite(src, red, photometric="rgb", extrasamples="assocalpha")
        with open_pdf_robust(src) as doc:
            rect = doc.load_page(0).rect
            self.assertEqual((rect.width, rect.height), (72, 36))

    def test_associated_8_bit_lossless_preserves_color_mask_and_profile(self):
        for big in (False, True):
            with self.subTest(big=big):
                src, rgba = self._red(8, big, True)
                out = self._export(src, lossless=True)
                with fitz.open(out) as pdf:
                    painted, display_mask = pdf[0].get_images()[0][:2]
                    self.assertEqual(pdf.xref_get_key(display_mask, "Matte")[0], "null")
                    self.assertEqual(pdf.xref_stream(display_mask), rgba[:, :, 3].tobytes())
                    image = original_image_xref(pdf, painted)
                    mask = int(pdf.xref_get_key(image, "SMask")[1].split()[0])
                    self.assertEqual(pdf.xref_stream(image), rgba[:, :, :3].tobytes())
                    self.assertEqual(pdf.xref_stream(mask), rgba[:, :, 3].tobytes())
                    self.assertEqual(pdf.xref_get_key(mask, "Matte"), ("array", "[0 0 0]"))
                    ref = int(pdf.xref_get_key(image, "ColorSpace")[1].split()[1])
                    self.assertEqual(pdf.xref_stream(ref), self.srgb.read_bytes())
                np.testing.assert_allclose(_render_mupdf(out)[36, 36], [255, 127, 127], atol=2, rtol=0)

    @unittest.skipUnless(_PDFTOPPM, "Poppler pdftoppm unavailable")
    def test_poppler_renders_associated_8_bit_lossless(self):
        src, _ = self._red(8, False, True)
        rgb = _render_poppler(self._export(src, lossless=True))
        np.testing.assert_allclose(rgb[36, 36], [255, 127, 127], atol=2, rtol=0)

    def test_bigtiff_convert_uses_selected_pages_cmyk_samples_and_profile(self):
        source = self.root / "cmyk.tif"
        source_icc = _bundled_profile(fitz.csCMYK)
        cyan = (255, 0, 0, 0)
        with tifffile.TiffWriter(source, bigtiff=True) as writer:
            writer.write(
                np.zeros((72, 72, 3), dtype=np.uint8), photometric="rgb",
                iccprofile=self.srgb.read_bytes(),
            )
            writer.write(
                np.full((72, 72, 4), cyan, dtype=np.uint8), photometric="separated",
                iccprofile=source_icc, resolution=(72, 72),
            )
        source_profile = ImageCms.ImageCmsProfile(BytesIO(source_icc))
        dest_profile = ImageCms.ImageCmsProfile(BytesIO(self.srgb.read_bytes()))
        transform = ImageCms.buildTransformFromOpenProfiles(source_profile, dest_profile, "CMYK", "RGB")
        expected = ImageCms.applyTransform(Image.new("CMYK", (1, 1), cyan), transform).getpixel((0, 0))
        self.assertNotEqual(expected, (0, 255, 255))
        settings = {"icc_mode": "Convert", "icc_profile_path": str(self.srgb), "page": 1}
        with Image.open(self._export(source, fmt="tiff", **settings)) as image:
            self.assertEqual(image.getpixel((36, 36)), expected)
            self.assertEqual(image.info["icc_profile"], self.srgb.read_bytes())
        with fitz.open(self._export(source, fmt="pdf", **settings)) as pdf:
            self.assertEqual(pdf[0].get_pixmap().pixel(36, 36), expected)
        with Image.open(self._export(source, fmt="jpg", **settings)) as image:
            np.testing.assert_allclose(image.getpixel((36, 36)), expected, atol=2, rtol=0)
            self.assertEqual(image.info["icc_profile"], self.srgb.read_bytes())

    def test_wrong_cmyk_source_profile_blocks_conversion(self):
        src = self.root / "wrong.tif"
        tifffile.imwrite(
            src, np.zeros((72, 72, 4), dtype=np.uint8), photometric="separated",
            iccprofile=self.srgb.read_bytes(), bigtiff=True,
        )
        with self.assertRaisesRegex(ExportError, "CMYK samples"):
            self._export(src, icc_mode="Convert", icc_profile_path=str(self.srgb))
        self.assertEqual(list((self.root / "raster").iterdir()), [])
