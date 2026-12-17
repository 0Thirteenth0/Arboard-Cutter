import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import ImageCms

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.verification import verify_pdf_output


def _bundled_profile(space):
    """Use MuPDF's own profiles without relying on installed printers."""
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_image(page.rect, pixmap=fitz.Pixmap(space, 1, 1, bytes(space.n), False))
        return next(
            pdf.xref_stream(xref)
            for xref in range(1, pdf.xref_length())
            if pdf.xref_get_key(xref, "N") == ("int", str(space.n))
        )


class Lossless16BitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()

    def _export(self, source, widths, *, overlap=0, page=0):
        options = ExportOptions(
            0, widths, 50, overlap, 1, self.root / "panels", preserve_vectors=True, page_index=page,
        )
        return process_file(source, options).output_paths

    def _assert_panel(self, path, expected, profile=None, *, inverted=False):
        height, width = expected.shape[:2]
        channels = expected.shape[2] if expected.ndim == 3 else 1
        with fitz.open(path) as pdf:
            self.assertEqual(pdf.page_count, 1)
            images = pdf[0].get_images(full=True)
            self.assertEqual(len(images), 1)
            image = images[0][0]
            for key, value in (("BitsPerComponent", 16), ("Width", width), ("Height", height)):
                self.assertEqual(pdf.xref_get_key(image, key), ("int", str(value)))

            # Rendering through an 8-bit pixmap would hide changes to low-order bits.
            stream = pdf.xref_stream(image)
            self.assertEqual(len(stream), expected.size * 2)
            samples = np.frombuffer(stream, dtype=">u2").reshape(expected.shape)
            np.testing.assert_array_equal(samples, expected)

            kind, space = pdf.xref_get_key(image, "ColorSpace")
            if profile is not None:
                self.assertEqual(kind, "array")
                match = re.fullmatch(r"\[\s*/ICCBased\s+(\d+)\s+0\s+R\s*\]", space)
                self.assertIsNotNone(match, space)
                icc = int(match.group(1))
                self.assertEqual(pdf.xref_get_key(icc, "N"), ("int", str(channels)))
                self.assertEqual(pdf.xref_stream(icc), profile)
            else:
                device = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[channels]
                self.assertEqual((kind, space), ("name", device))
            if inverted:
                self.assertEqual(pdf.xref_get_key(image, "Decode"), ("array", "[1 0]"))
            elif channels == 1:
                self.assertIn(pdf.xref_get_key(image, "Decode"), (("null", "null"), ("array", "[0 1]")))

    def test_rgb_exact_samples_and_profile_across_byte_orders_and_compressions(self):
        pixels = np.arange(5 * 7 * 3, dtype=np.uint16).reshape(5, 7, 3) * 613
        pixels[0, :3] = [[0, 1, 255], [256, 257, 258], [32768, 65534, 65535]]
        for order, marker in (("<", b"II"), (">", b"MM")):
            for codec in (None, "lzw", "deflate"):
                with self.subTest(byteorder=order, compression=codec):
                    source = self.root / f"{marker.decode()}-{codec}.tif"
                    tifffile.imwrite(
                        source, pixels, byteorder=order, photometric="rgb", iccprofile=self.srgb,
                        rowsperstrip=2, compression=codec, predictor=bool(codec),
                    )
                    self.assertEqual(source.read_bytes()[:2], marker)
                    # A 4/7 seam maps to 4.000000000000001 in floating-point page units.
                    left, right = self._export(source, [4, 3])
                    self._assert_panel(left, pixels[:, :4], self.srgb)
                    self._assert_panel(right, pixels[:, 4:], self.srgb)

    def test_planar_tiled_bigtiff_preserves_partial_tiles_and_fractional_seam(self):
        pixels = np.arange(19 * 35 * 3, dtype=np.uint16).reshape(19, 35, 3) * 31
        source = self.root / "planar.tif"
        tifffile.imwrite(
            source, np.moveaxis(pixels, -1, 0), bigtiff=True, byteorder=">", tile=(16, 16),
            photometric="rgb", planarconfig="separate", iccprofile=self.srgb, compression="deflate", predictor=True,
        )
        # A seam at 17.5 pixels must include column 17 in both panels, clipped at the page edge.
        left, right = self._export(source, [50, 50])
        self._assert_panel(left, pixels[:, :18], self.srgb)
        self._assert_panel(right, pixels[:, 17:], self.srgb)
        for path, offset in ((left, 0), (right, -0.5)):
            with fitz.open(path) as pdf:
                page = pdf[0]
                bounds = page.get_image_bbox(page.get_images(full=True)[0])
                pixel_width = page.rect.width / 17.5
                self.assertAlmostEqual(bounds.x0 / pixel_width, offset, places=4)
                self.assertAlmostEqual(bounds.width / pixel_width, 18, places=4)

    def test_cmyk_profile_and_shared_overlap(self):
        profile = _bundled_profile(fitz.csCMYK)
        pixels = np.arange(5 * 8 * 4, dtype=np.uint16).reshape(5, 8, 4) * 401
        source = self.root / "press.tiff"
        tifffile.imwrite(
            source, pixels, photometric="separated", iccprofile=profile, compression="lzw", rowsperstrip=3,
        )
        left, right = self._export(source, [4, 4], overlap=2)
        self._assert_panel(left, pixels[:, :5], profile)
        self._assert_panel(right, pixels[:, 3:], profile)

    def test_grayscale_keeps_every_16_bit_value_and_polarity(self):
        pixels = np.arange(65536, dtype=np.uint16).reshape(256, 256)
        for polarity, profile in (("minisblack", None), ("miniswhite", _bundled_profile(fitz.csGRAY))):
            with self.subTest(polarity=polarity):
                source = self.root / f"{polarity}.tif"
                tifffile.imwrite(
                    source, pixels, photometric=polarity, compression="deflate", rowsperstrip=31, iccprofile=profile,
                )
                (panel,) = self._export(source, [65])
                self._assert_panel(panel, pixels, profile, inverted=polarity == "miniswhite")

    def test_selected_page_controls_depth_samples_and_profile(self):
        source = self.root / "mixed-depth.tif"
        pixels = np.arange(5 * 8 * 3, dtype=np.uint16).reshape(5, 8, 3)
        with tifffile.TiffWriter(source) as tif:
            tif.write(np.zeros_like(pixels, dtype=np.uint8), photometric="rgb")
            tif.write(pixels, photometric="rgb", rowsperstrip=2, iccprofile=self.srgb)
        (panel,) = self._export(source, [100], page=1)
        self._assert_panel(panel, pixels, self.srgb)

    def test_verification_blocks_replacement_if_depth_or_mask_changes(self):
        source = self.root / "art.tif"
        pixels = np.arange(64, dtype=np.uint16).reshape(4, 4, 4)
        tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="assocalpha", iccprofile=self.srgb)
        options = ExportOptions(0, [4], 4, 0, 1, self.root, preserve_vectors=True, overwrite=True)
        old = self.root / "art_1.pdf"
        old.write_bytes(b"previous output")
        # Keep the stream lengths and xref offsets intact while changing the stored data.
        for before, after, error in (
            (b"/BitsPerComponent 16", b"/BitsPerComponent  8", "sample depth"),
            (b"/SMask", b"/Other", "alpha channel is missing"),
            (b"/Alternates", b"/OtherImage", "missing original"),
            (b"/DefaultForPrinting false", b"/DefaultForPrinting true ", "print selection"),
            (b"/Matte [0 0 0]", b"/Matte [1 1 1]", "alpha interpretation"),
            (b"/DeviceGray /BitsPerComponent 16", b"/DeviceGray /BitsPerComponent  8", "alpha mask"),
        ):
            with self.subTest(error=error):
                def corrupt_before_check(path, before=before, after=after, **kwargs):
                    data = path.read_bytes()
                    self.assertIn(before, data)
                    path.write_bytes(data.replace(before, after, 1))
                    return verify_pdf_output(path, **kwargs)

                with (
                    patch("src.artboard_cutter_core.lossless_tiff_pdf.verify_pdf_output", corrupt_before_check),
                    self.assertRaisesRegex(ExportError, error),
                ):
                    process_file(source, options)
                self.assertEqual(old.read_bytes(), b"previous output")

    def test_verification_blocks_replacement_if_compressed_icc_changes(self):
        source = self.root / "art.tif"
        pixels = np.arange(64, dtype=np.uint16).reshape(4, 4, 4)
        tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="assocalpha", iccprofile=self.srgb)
        options = ExportOptions(0, [4], 4, 0, 1, self.root, preserve_vectors=True, overwrite=True)
        old = self.root / "art_1.pdf"
        old.write_bytes(b"previous output")

        def change_profile(path, **kwargs):
            # Change the decoded profile without corrupting the PDF or zlib framing.
            with fitz.open(path) as pdf:
                image = pdf[0].get_images()[0][0]
                space = pdf.xref_get_key(image, "ColorSpace")[1]
                profile = int(space.strip("[]").split()[1])
                self.assertEqual(pdf.xref_get_key(profile, "Filter"), ("name", "/FlateDecode"))
                self.assertEqual(pdf.xref_stream(profile), self.srgb)
                pdf.update_stream(profile, self.srgb[:-1] + bytes([self.srgb[-1] ^ 1]))
                pdf.saveIncr()
            return verify_pdf_output(path, **kwargs)

        with (
            patch("src.artboard_cutter_core.lossless_tiff_pdf.verify_pdf_output", change_profile),
            self.assertRaisesRegex(ExportError, "ICC profile changed"),
        ):
            process_file(source, options)
        self.assertEqual(old.read_bytes(), b"previous output")
