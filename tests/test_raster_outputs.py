"""Read rendered samples back from files written by the raster exporter."""

import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core import tiff_strips
from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.raster_export import choose_safe_raster_dpi
from src.artboard_cutter_core.raster_images import save_raster_pil
from src.artboard_cutter_core.units import pt_to_mm
from tests.test_lossless_16bit import _bundled_profile


class RasterOutputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.src = self.root / "source.tif"
        self.out = self.root / "panels"
        # A real RGB profile with reversed red and blue colorants exposes
        # accidental sample conversion on systems with no installed profiles.
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        self.profile = srgb.replace(b"rXYZ", b"_XYZ").replace(b"bXYZ", b"rXYZ").replace(b"_XYZ", b"bXYZ")
        self.icc = self.root / "swapped.icc"
        self.icc.write_bytes(self.profile)

    def export(self, width, height, fmt="tiff", panels=1, **kwargs):
        options = ExportOptions(
            0, [pt_to_mm(width / panels)] * panels, pt_to_mm(height), 0, 72, self.out,
            export_fmt=fmt, overwrite=True, **kwargs,
        )
        return process_file(self.src, options).output_paths

    def read_profiled(self, path):
        if path.suffix == ".pdf":
            with fitz.open(path) as doc:
                xref = doc[0].get_images()[0][0]
                profile_id = int(doc.xref_get_key(xref, "ColorSpace")[1].split()[1])
                self.assertEqual(doc.xref_stream(profile_id), self.profile)
                return np.frombuffer(doc.xref_stream(xref), np.uint8).reshape(-1, 32, 3)
        with Image.open(path) as image:
            self.assertEqual(image.info["icc_profile"], self.profile)
            return np.asarray(image)

    def test_profiled_bitmaps_keep_samples_before_assignment_or_conversion(self):
        pixels = np.full((528, 64, 3), [96, 175, 87], np.uint8)
        pixels[:, 32:] = [130, 255, 0]
        for suffix in ("png", "jpg"):
            self.src = self.root / f"input.{suffix}"
            Image.fromarray(pixels).save(self.src, quality=100, subsampling=0, icc_profile=self.profile)
            with Image.open(self.src) as source:
                expected = np.asarray(source)
            for fmt, mode in product(("tiff", "pdf", "jpg"), ("Embed only", "Convert")):
                with self.subTest(suffix=suffix, fmt=fmt, mode=mode):
                    paths = self.export(64, 528, fmt, panels=2, icc_mode=mode, icc_profile_path=str(self.icc))
                    actual = np.concatenate([self.read_profiled(p) for p in paths], axis=1)
                    np.testing.assert_allclose(actual, expected, atol=2 if fmt == "jpg" else 0, rtol=0)

    def test_profiled_transparent_png_composites_once_in_its_own_space(self):
        self.src = self.root / "rgba.png"
        data = np.full((32, 32, 4), [255, 0, 0, 128], np.uint8)
        data[:, :8, 3] = 0
        data[:, 24:, 3] = 255
        Image.fromarray(data).save(self.src, icc_profile=self.profile)
        path, = self.export(32, 32, icc_mode="Embed only", icc_profile_path=str(self.icc))
        actual = self.read_profiled(path)
        np.testing.assert_array_equal(actual[6, (4, 16, 28)], [[255, 255, 255], [255, 127, 127], [255, 0, 0]])

    def test_profiled_grayscale_png_keeps_depth_aware_transparency(self):
        self.src = self.root / "grayscale.png"
        profile = _bundled_profile(fitz.csGRAY)
        samples = np.full((32, 32), 18500, np.uint16)
        samples[:, 16:] = 18501
        Image.fromarray(samples).save(self.src, transparency=18500, icc_profile=profile)
        path, = self.export(32, 32, icc_mode="Embed only", icc_profile_path=str(self.icc))
        actual = self.read_profiled(path)
        np.testing.assert_array_equal(actual[0, (8, 24)], [[255, 255, 255], [72, 72, 72]])
        Image.new("1", (32, 32), 1).save(self.src, icc_profile=profile)
        path, = self.export(32, 32, icc_mode="Embed only", icc_profile_path=str(self.icc))
        self.assertTrue(np.all(self.read_profiled(path) == 255))

    def test_profiled_jpeg_honors_exif_orientation(self):
        self.src = self.root / "rotated.jpg"
        data = np.full((32, 64, 3), [215, 83, 31], np.uint8)
        data[:, 32:] = [41, 168, 59]
        exif = Image.Exif()
        exif[274] = 6
        Image.fromarray(data).save(self.src, exif=exif, icc_profile=self.profile, quality=100, subsampling=0)
        with Image.open(self.src) as image:
            expected = np.rot90(np.asarray(image), -1)
        path, = self.export(32, 64, icc_mode="Embed only", icc_profile_path=str(self.icc))
        np.testing.assert_array_equal(self.read_profiled(path), expected)

    def test_invalid_extra_samples_and_non_cmyk_inks_fail_before_publication(self):
        for big, dtype in product((True, False), (np.uint8, np.uint16)):
            for options, channels, error in (
                ({"photometric": "rgb", "extrasamples": ("unspecified", "unassalpha")}, 5, "extra channels"),
                ({"photometric": "rgb", "extrasamples": ("unassalpha", "unspecified")}, 5, "extra channels"),
                ({"photometric": "separated", "extratags": [(332, "H", 1, 2, False)]}, 4, "CMYK inks"),
            ):
                with self.subTest(big=big, dtype=dtype, options=options):
                    tifffile.imwrite(self.src, np.zeros((8, 8, channels), dtype), bigtiff=big, **options)
                    with self.assertRaisesRegex(ValueError, error):
                        create_artwork_profiles(self.src)
                    with self.assertRaisesRegex(ExportError, error):
                        self.export(8, 8)
                    self.assertEqual(list(self.out.glob("*")), [])

    def test_mixed_tiff_rejects_an_invalid_page_even_if_page_one_is_standard(self):
        with tifffile.TiffWriter(self.src) as writer:
            writer.write(np.zeros((16, 16, 3), np.uint8), photometric="rgb")
            writer.write(np.zeros((16, 16, 4), np.uint8), photometric="rgb", extrasamples="unspecified")
        self.export(16, 16, page_index=0)
        with self.assertRaisesRegex(ExportError, "extra channels"):
            self.export(16, 16, page_index=1)

    def test_untagged_tiff_uses_the_same_device_color_policy_for_both_containers(self):
        for photo, color, target, mode in (
            ("separated", (255, 0, 0, 0), fitz.csRGB, "RGB"),
            ("rgb", (230, 120, 20), fitz.csCMYK, "CMYK"),
        ):
            source_space = fitz.csRGB if photo == "rgb" else fitz.csCMYK
            reference = fitz.Pixmap(target, fitz.Pixmap(source_space, 1, 1, bytes(color), False)).pixel(0, 0)
            for big, extra in product((True, False), (None, "unassalpha", "assocalpha")):
                with self.subTest(photo=photo, big=big, extra=extra):
                    sample = color if not extra else (*color, 255)
                    pixels = np.full((32, 32, len(sample)), sample, np.uint8)
                    tifffile.imwrite(self.src, pixels, photometric=photo, extrasamples=extra, bigtiff=big)
                    with open_pdf_robust(self.src) as doc:
                        self.assertEqual(doc.load_page(0).get_pixmap(colorspace=target).pixel(0, 0), reference)
                    panel, = self.export(32, 32, color_mode=mode)
                    np.testing.assert_array_equal(tifffile.imread(panel)[4, 4], reference)

    def test_opaque_alpha_changes_neither_resampling_nor_16bit_quantization(self):
        for big, dtype in product((True, False), (np.uint8, np.uint16)):
            pixels = np.zeros((9, 5, 3), dtype)
            pixels[:, 1::2, 0] = np.iinfo(dtype).max
            pixels[:, :, 1:] = np.random.default_rng(42).integers(
                0, np.iinfo(dtype).max, pixels[:, :, 1:].shape, dtype=dtype,
            )
            for width, height in ((8, 9), (5, 9), (8, 3), (2, 12)):
                actual = []
                for extra in (None, "unassalpha", "assocalpha"):
                    data = np.dstack((pixels, np.full((9, 5), np.iinfo(dtype).max, dtype))) if extra else pixels
                    tifffile.imwrite(
                        self.src, data, photometric="rgb", extrasamples=extra,
                        rowsperstrip=2, compression="deflate", bigtiff=big,
                    )
                    panel, = self.export(width, height)
                    actual.append(tifffile.imread(panel))
                with self.subTest(big=big, dtype=dtype, width=width, height=height):
                    np.testing.assert_array_equal(actual[0], actual[1])
                    np.testing.assert_array_equal(actual[0], actual[2])
                    if width == 8:
                        np.testing.assert_array_equal(actual[0][0, :, 0], [0, 102, 255, 51, 51, 255, 102, 0])

    def test_decoded_strips_reused_across_bands_and_panels(self):
        data = np.random.default_rng(72).integers(0, 256, (768, 512, 3), dtype=np.uint8)
        for orientation, strip in product((1, 6), (768, 128)):
            with self.subTest(orientation=orientation, strip=strip):
                tifffile.imwrite(
                    self.src, data, photometric="rgb", compression="deflate", rowsperstrip=strip,
                    bigtiff=True, extratags=[(274, "H", 1, orientation, False)],
                )
                expected = data if orientation == 1 else np.rot90(data, -1)
                with patch.object(tiff_strips, "_decode_segment", wraps=tiff_strips._decode_segment) as calls:
                    paths = self.export(expected.shape[1], expected.shape[0], panels=2)
                self.assertEqual(calls.call_count, len(data) // strip)
                np.testing.assert_array_equal(np.concatenate([tifffile.imread(p) for p in paths], axis=1), expected)

    def test_strip_cache_evicts_before_decoding_the_next_large_strip(self):
        data = np.random.default_rng(12).integers(0, 256, (512, 32, 3), dtype=np.uint8)
        tifffile.imwrite(self.src, data, photometric="rgb", compression="deflate", rowsperstrip=128, resolution=(72, 72))
        with (
            patch.object(tiff_strips, "_RASTER_CACHE_BYTES", 1024),
            open_pdf_robust(self.src) as doc,
        ):
            page = doc.load_page(0)
            self.assertEqual(page.get_pixmap(dpi=72).samples, data.tobytes())
            self.assertEqual(len(page._decoded_bands), 1)

    def test_jpeg_high_entropy_retains_color_profile_resolution_and_detail(self):
        self.src = self.root / "noise.png"
        data = np.random.default_rng(5).integers(0, 256, (240, 320, 3), dtype=np.uint8)
        Image.fromarray(data).save(self.src, dpi=(72, 72))
        output, = self.export(320, 240, "jpg", icc_mode="Embed only", icc_profile_path=str(self.icc))
        with Image.open(output) as img:
            self.assertEqual(img.info["icc_profile"], self.profile)
            self.assertEqual(img.info["dpi"], (72, 72))
            delta = np.abs(np.asarray(img).astype(int) - data)
            self.assertLess(delta.mean(), 4)

    def test_jpeg_disk_error_is_never_retried(self):
        image = Image.new("RGB", (8, 8))
        with (
            patch.object(image, "save", side_effect=OSError(28, "disk full")) as save,
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            save_raster_pil(image, self.root / "out.jpg", "jpg", 300)
        save.assert_called_once()

    def test_jpeg_optimizer_failure_retries_once_with_the_same_output_settings(self):
        image = Image.new("RGB", (32, 32), (90, 130, 200))
        write = image.save
        out = self.root / "jpeg.jpg"

        def fail_optimizer(path, **options):
            if options["optimize"]:
                Path(path).write_bytes(b"partial JPEG")
                raise OSError("broken data stream when writing image file")
            write(path, **options)

        with patch.object(image, "save", side_effect=fail_optimizer) as save:
            save_raster_pil(image, out, "jpg", 144, icc_profile=self.profile)
        before, after = save.call_args_list
        self.assertTrue(before.kwargs["optimize"])
        self.assertEqual(after.kwargs, {**before.kwargs, "optimize": False})
        with Image.open(out) as actual:
            self.assertEqual(actual.info["dpi"], (144, 144))
            self.assertEqual(actual.info["icc_profile"], self.profile)
            np.testing.assert_allclose(actual.getpixel((10, 10)), (90, 130, 200), atol=2)

    def test_preflight_and_export_enforce_rounded_pixel_grid(self):
        for width, height in ((10000.51, 14999.2), (0.1, 500_000_000)):
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, "too large"):
                estimate_export_job(
                    widths_mm=[pt_to_mm(width)], height_mm=pt_to_mm(height), bleed_mm=0,
                    overlap_mm=0, overlap_mode="shared", dpi=72, color_mode="RGB",
                    export_format="pdf", preserve_vectors=False,
                )
        self.assertEqual(choose_safe_raster_dpi([(10000, 15000)], 72, "RGB"), (72, 150_000_000))
        self.assertEqual(choose_safe_raster_dpi([(5000.255, 7499.6)], 144, "RGB"), (143, 150_004_999))

    def test_oriented_one_bit_tiff_reports_depth_instead_of_size(self):
        for orientation in range(2, 9):
            with self.subTest(orientation=orientation):
                tifffile.imwrite(
                    self.src, np.zeros((41, 65), bool), photometric="minisblack",
                    extratags=[(274, "H", 1, orientation, False)],
                )
                with self.assertRaisesRegex(ValueError, f"1-bit TIFF with orientation {orientation}"):
                    create_artwork_profiles(self.src)
