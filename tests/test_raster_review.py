"""Regression coverage for TIFF and Raster findings."""

import tempfile
import unittest
from io import BytesIO
from itertools import product
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.units import mm_to_pt
from src.artboard_cutter_core.verification import verify_raster_output
from tests.test_lossless_16bit import _bundled_profile


def _read(path):
    if path.suffix == ".pdf":
        with fitz.open(path) as pdf:
            pix = fitz.Pixmap(pdf, pdf[0].get_images()[0][0])
            return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, -1)
    with Image.open(path) as image:
        return np.asarray(image)


class RasterReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.srgb = self.root / "srgb.icc"
        self.srgb.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
        self.swapped = self.srgb.read_bytes().replace(b"rXYZ", b"_XYZ").replace(
            b"bXYZ", b"rXYZ"
        ).replace(b"_XYZ", b"bXYZ")

    def _render(self, path, output, **kwargs):
        if output == "preview":
            with open_pdf_robust(path) as doc:
                pix = doc.load_page(0).get_pixmap(dpi=72, alpha=False)
                return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, -1)
        opts = ExportOptions(0, [25.4], 25.4, 0, 72, self.root / "out", export_fmt=output, **kwargs)
        return _read(process_file(path, opts).output_paths[0])

    def test_downsampling_does_not_turn_fine_detail_into_solid_ink(self):
        for bits in (8, 16):
            for tag in ("assocalpha", "unassalpha"):
                src = self.root / f"checker-{bits}-{tag}.tif"
                full = 2**bits - 1
                data = np.full((144, 144, 4), full, dtype=f"uint{bits}")
                data[:, :, :3] = ((np.indices((144, 144)).sum(0) % 2) * full)[:, :, None]
                tifffile.imwrite(
                    src, data, photometric="rgb", extrasamples=tag, rowsperstrip=3,
                    compression="deflate", resolution=(144, 144),
                )
                for fmt in ("preview", "pdf", "tif", "jpg"):
                    with self.subTest(bits=bits, tag=tag, fmt=fmt):
                        actual = self._render(src, fmt)
                        self.assertEqual(actual.shape, (72, 72, 3))
                        self.assertAlmostEqual(actual.mean(), 127.5, delta=1)
                        self.assertLess(actual.std(), 2)

    def test_opaque_bigtiff_downsamples_fine_detail_along_either_axis(self):
        for bits, (h, w), phase in product((8, 16), ((144, 144), (72, 144), (144, 72)), (0, 1)):
            path = self.root / f"checker-{bits}-{w}-{h}-{phase}.tif"
            y, x = np.indices((h, w))
            pattern = ((w > 72) * x + (h > 72) * y + phase) % 2
            pixels = np.empty((h, w, 3), dtype=f"uint{bits}")
            pixels[:] = pattern[:, :, None] * (2**bits - 1)
            tifffile.imwrite(
                path, pixels, photometric="rgb", resolution=(w, h), rowsperstrip=3,
                compression="deflate", bigtiff=True,
            )
            for fmt in ("preview", "pdf", "tif", "jpg"):
                with self.subTest(bits=bits, shape=(h, w), phase=phase, fmt=fmt):
                    actual = self._render(path, fmt)
                    self.assertEqual(actual.shape, (72, 72, 3))
                    self.assertTrue(np.all(actual == 128), actual.mean())

    def test_opaque_classic_tiff_embed_only_preserves_profiled_rgb_samples(self):
        profile = self.root / "swapped.icc"
        profile.write_bytes(self.swapped)
        for bits in (8, 16):
            path = self.root / f"opaque-{bits}.tif"
            pixels = np.full((72, 72, 3), [100, 150, 200], dtype=f"uint{bits}")
            if bits == 16:
                pixels *= 257
            tifffile.imwrite(
                path, pixels, photometric="rgb", resolution=(72, 72), iccprofile=self.swapped
            )
            for fmt in ("tif", "pdf", "jpg"):
                with self.subTest(bits=bits, fmt=fmt):
                    output = self._render(
                        path, fmt, icc_mode="Embed only", icc_profile_path=str(profile)
                    )
                    np.testing.assert_allclose(
                        output[32, 32], [100, 150, 200], atol=2 if fmt == "jpg" else 0, rtol=0
                    )

    def test_gray_profile_controls_preview_and_conversion_for_both_alpha_tags(self):
        # Make a linear grayscale profile without depending on installed profiles.
        profile = bytearray(_bundled_profile(fitz.csGRAY))
        tag = profile.index(b"kTRC")
        offset = int.from_bytes(profile[tag + 4:tag + 8], "big")
        profile[tag + 8:tag + 12] = (12).to_bytes(4, "big")
        profile[offset:offset + 12] = b"curv" + bytes(8)
        transform = ImageCms.buildTransformFromOpenProfiles(
            ImageCms.ImageCmsProfile(BytesIO(profile)), ImageCms.createProfile("sRGB"), "L", "RGB"
        )
        expected = ImageCms.applyTransform(Image.new("L", (1, 1), 100), transform).getpixel((0, 0))
        self.assertNotEqual(expected, (100, 100, 100))
        for bits, alpha, photo in product(
            (8, 16), ("unassalpha", "assocalpha"), ("miniswhite", "minisblack")
        ):
            path = self.root / f"gray-{bits}-{alpha}-{photo}.tif"
            value = 155 if photo == "miniswhite" else 100
            data = np.full((72, 72, 2), [value, 255], dtype=f"uint{bits}")
            if bits == 16:
                data *= 257
            tifffile.imwrite(
                path, data, photometric=photo, resolution=(72, 72), iccprofile=bytes(profile),
                extrasamples=alpha,
            )
            for fmt in ("preview", "pdf", "tif", "jpg"):
                with self.subTest(bits=bits, alpha=alpha, photo=photo, fmt=fmt):
                    actual = self._render(
                        path, fmt, icc_mode="Convert", icc_profile_path=str(self.srgb)
                    )
                    np.testing.assert_allclose(actual[32, 32], expected, atol=1, rtol=0)

    def test_gray_icc_input_remains_single_channel_when_trimming_roundoff(self):
        path = self.root / "gray-trim.tif"
        tifffile.imwrite(
            path, np.full((72, 72), 100, dtype=np.uint8), photometric="minisblack",
            iccprofile=_bundled_profile(fitz.csGRAY), resolution=(72, 72),
        )
        # Simulate the raster engine extending a fractional right edge by one
        # pixel. Rebuilding the trimmed pixmap must not force RGB before ICC.
        oversized = fitz.Pixmap(fitz.csGRAY, 73, 72, bytes([100]) * 73 * 72, False)
        with patch("src.artboard_cutter_core.pdf_io._TiffPage.get_pixmap", return_value=oversized):
            actual = self._render(path, "tif", icc_mode="Convert", icc_profile_path=str(self.srgb))
        self.assertEqual(actual.shape, (72, 72, 3))
        self.assertTrue(np.all(actual == 100))

    def test_fractional_filter_averages_across_strips_and_composites_once(self):
        # 3 source columns -> 2 destination columns. The central red pixel
        # contributes one third to each side. The middle row is transparent.
        src = self.root / "fractional.tif"
        data = np.zeros((3, 3, 4), dtype=np.uint16)
        data[::2, :, 3] = 65535
        data[::2, 1, 0] = 65535
        tifffile.imwrite(
            src, data, photometric="rgb", extrasamples="assocalpha", rowsperstrip=1,
            resolution=(108, 108), compression="lzw", planarconfig="contig",
        )
        with patch.object(tifffile.TiffPage, "asarray", side_effect=AssertionError("Full TIFF read")):
            result = self._render(src, "preview")
        # A third white, two thirds of (85, 0, 0).
        np.testing.assert_array_equal(result, np.full((2, 2, 3), [142, 85, 85]))

    def test_downsampled_gray_is_not_rejected_when_the_probe_grid_is_fractional(self):
        # Every output pixel covers exactly two black and two white samples,
        # but the 12 DPI probe has a different phase and pixel footprint.
        for width, dpi, phase in ((166, 72, 1), (300, 100, 0)):
            src = self.root / f"print-{width}.tif"
            n = width * 2
            pixels = np.full((n, n, 4), 255, dtype=np.uint8)
            pixels[:, :, :3] = (((np.indices((n, n)).sum(0) + phase) % 2) * 255)[:, :, None]
            tifffile.imwrite(
                src, pixels, photometric="rgb", extrasamples="assocalpha", rowsperstrip=31,
                resolution=(dpi, dpi), compression="deflate",
            )
            for fmt in ("pdf", "tiff", "jpg"):
                with self.subTest(width=width, dpi=dpi, fmt=fmt):
                    mm = width * 25.4 / dpi
                    opts = ExportOptions(0, [mm], mm, 0, dpi, self.root / "out", export_fmt=fmt)
                    result = _read(process_file(src, opts).output_paths[0])
                    self.assertTrue(np.all(result == 128))

    def test_source_profiles_control_default_rgb_preview_and_exports(self):
        cmyk = _bundled_profile(fitz.csCMYK)
        cyan = (255, 0, 0, 0)
        expected_cyan = ImageCms.applyTransform(
            Image.new("CMYK", (1, 1), cyan),
            ImageCms.buildTransformFromOpenProfiles(
                ImageCms.ImageCmsProfile(BytesIO(cmyk)), ImageCms.createProfile("sRGB"), "CMYK", "RGB"
            ),
        ).getpixel((0, 0))
        for photo, color, icc, want in (
            ("rgb", (100, 150, 200), self.swapped, (200, 150, 100)),
            ("separated", cyan, cmyk, expected_cyan),
        ):
            for bits in (8, 16):
                src = self.root / f"{photo}-{bits}.tif"
                samples = np.full((72, 72, len(color) + 1), (*color, 255), dtype=f"uint{bits}")
                if bits == 16:
                    samples *= 257
                tifffile.imwrite(
                    src, samples, photometric=photo, extrasamples="assocalpha",
                    resolution=(72, 72), iccprofile=icc,
                )
                for fmt in ("preview", "pdf", "tif", "jpg"):
                    with self.subTest(photo=photo, bits=bits, fmt=fmt):
                        actual = self._render(src, fmt)
                        np.testing.assert_allclose(actual[30, 30], want, atol=2, rtol=0)

    def test_profile_applied_once_for_convert_and_unmodified_for_embed_only(self):
        src = self.root / "profile.tif"
        tifffile.imwrite(
            src, np.full((72, 72, 4), [100, 150, 200, 255], dtype=np.uint8),
            photometric="rgb", extrasamples="assocalpha", iccprofile=self.swapped,
        )
        for mode, want in (("Convert", [200, 150, 100]), ("Embed only", [100, 150, 200])):
            with self.subTest(mode=mode):
                actual = self._render(
                    src, "tif", output_name=mode, icc_mode=mode, icc_profile_path=str(self.srgb)
                )
                np.testing.assert_array_equal(actual[30, 30], want)

    def test_straight_and_associated_tags_do_not_change_profiled_opaque_color(self):
        outputs = []
        for tag in ("unassalpha", "assocalpha"):
            src = self.root / f"{tag}.tif"
            tifffile.imwrite(
                src, np.full((72, 72, 5), [255, 0, 0, 0, 255], dtype=np.uint8),
                photometric="separated", extrasamples=tag, resolution=(72, 72),
                iccprofile=_bundled_profile(fitz.csCMYK),
            )
            outputs.append(self._render(src, "preview"))
        np.testing.assert_array_equal(*outputs)

    def test_raster_edges_and_band_joins_do_not_pick_up_neighbor_or_page_background(self):
        src = self.root / "seam.pdf"
        seam = mm_to_pt(100)
        with fitz.open() as doc:
            page = doc.new_page(width=2 * seam, height=72)
            page.draw_rect((0, 0, seam, 72), color=None, fill=(1, 0, 0))
            page.draw_rect((seam, 0, 2 * seam, 72), color=None, fill=(0, 1, 0))
            doc.save(src)
        for dpi in (300, 254):
            for fmt in ("tiff", "pdf", "jpg"):
                with self.subTest(dpi=dpi, fmt=fmt):
                    opts = ExportOptions(0, [100, 100], 25.4, 0, dpi, self.root / str(dpi), export_fmt=fmt)
                    paths = process_file(src, opts).output_paths
                    for path, color in zip(paths, ([255, 0, 0], [0, 255, 0]), strict=True):
                        image = _read(path)
                        self.assertEqual(image.shape, (dpi, round(100 * dpi / 25.4), 3))
                        np.testing.assert_allclose(
                            image, np.full_like(image, color), rtol=0, atol=2 if fmt == "jpg" else 0
                        )

    def test_fractional_native_tiff_bands_match_a_single_full_render(self):
        src = self.root / "bands.tif"
        samples = np.random.default_rng(27).integers(0, 65536, (1019, 823, 4), dtype=np.uint16)
        samples[:, :, :3] = np.minimum(samples[:, :, :3], samples[:, :, 3:])
        tifffile.imwrite(
            src, samples, photometric="rgb", extrasamples="assocalpha", rowsperstrip=31,
            compression="deflate", resolution=(137, 212),
        )
        results = []
        for fmt in ("tif", "pdf"):
            opts = ExportOptions(0, [37], 71.125, 0, 300, self.root / "out", export_fmt=fmt)
            results.append(_read(process_file(src, opts).output_paths[0]))
        np.testing.assert_array_equal(*results)

    def test_orientation_controls_preview_size_and_bounds_of_each_raster_panel(self):
        # Reader order of the four corners in a non-square, asymmetric TIFF.
        colors = {"A": [255, 0, 0], "B": [0, 0, 255], "C": [0, 255, 0], "D": [255, 255, 0]}
        samples = np.array([colors[key] for key in "ABCD"], dtype=np.uint8).reshape(2, 2, 3)
        samples = samples.repeat(18, axis=0).repeat(36, axis=1)
        corners = ("ABCD", "BADC", "DCBA", "CDAB", "ACBD", "CADB", "DBCA", "BDAC")
        for orientation, order in enumerate(corners, 1):
            with self.subTest(orientation=orientation):
                src = self.root / f"orient{orientation}.tif"
                tifffile.imwrite(
                    src, samples, photometric="rgb", resolution=(72, 72),
                    extratags=[(274, "H", 1, orientation, False)],
                )
                width, height = (72, 36) if orientation <= 4 else (36, 72)
                preview = self._render(src, "preview")
                self.assertEqual(preview.shape, (height, width, 3))
                expected = [colors[key] for key in order]
                np.testing.assert_array_equal(preview[[2, 2, -3, -3], [2, -3, 2, -3]], expected)
                opts = ExportOptions(0, [10, 10], 30, 0, 254, self.root / "out", export_fmt="tiff")
                left, right = map(_read, process_file(src, opts).output_paths)
                np.testing.assert_array_equal(
                    [left[0, 0], right[0, -1], left[-1, 0], right[-1, -1]], expected
                )

    def test_raster_verification_checks_vertical_resolution_and_profile_validity(self):
        for suffix in ("jpg", "tif"):
            path = self.root / f"bad.{suffix}"
            for cause, dpi, icc in (("DPI", (150, 72), self.srgb.read_bytes()), ("ICC", (150, 150), b"oops")):
                with self.subTest(suffix=suffix, cause=cause):
                    Image.new("RGB", (32, 16)).save(path, dpi=dpi, icc_profile=icc)
                    with self.assertRaisesRegex(RuntimeError, cause):
                        verify_raster_output(
                            path, expected_size=(32, 16), expected_dpi=150,
                            expected_mode="RGB", source_varies=False, expect_icc=True,
                        )

    def test_wrong_valid_icc_is_rejected_before_publication(self):
        src = self.root / "art.png"
        Image.new("RGB", (72, 72), "#102030").save(src)

        def substitute(path, **kwargs):
            with Image.open(path) as image:
                replacement = image.copy()
            replacement.save(path, dpi=(72, 72), icc_profile=self.swapped)
            return verify_raster_output(path, **kwargs)

        for fmt in ("jpg", "tif"):
            with self.subTest(fmt=fmt), patch(
                "src.artboard_cutter_core.raster_export.verify_raster_output", substitute
            ):
                with self.assertRaisesRegex(ExportError, "ICC"):
                    self._render(src, fmt, icc_mode="Embed only", icc_profile_path=str(self.srgb))
                self.assertEqual(list((self.root / "out").iterdir()), [])

    def test_native_pdf_keeps_decoded_samples_from_shared_jpeg_tables(self):
        for mode in ("RGB", "L", "CMYK"):
            with self.subTest(mode=mode):
                src = self.root / f"{mode}.tif"
                image = Image.new("RGB", (512, 512), "#90bd36")
                image.paste("#237589", (141, 37, 356, 401))
                image.convert(mode).save(src, compression="jpeg", dpi=(72, 72))
                with tifffile.TiffFile(src) as tif:
                    self.assertTrue(tif.pages[0].jpegtables)
                    expected = tif.pages[0].asarray().tobytes()
                opts = ExportOptions(0, [25.4], 25.4, 0, 72, self.root / "out", preserve_vectors=True)
                panel = process_file(src, opts).output_paths[0]
                with fitz.open(panel) as pdf:
                    xref = pdf[0].get_images()[0][0]
                    self.assertEqual(pdf.xref_stream(xref), expected)

    def test_jpeg_preflight_limits_both_axes_for_the_entire_set(self):
        settings = {
            "bleed_mm": 0, "overlap_mm": 0, "overlap_mode": "shared", "dpi": 300,
            "color_mode": "RGB", "preserve_vectors": False,
        }
        for widths, height in (([6000, 25], 10), ([10], 6000)):
            for fmt, expected in (("jpg", 277), ("JPEG", 277), ("TIFF", 300), ("PDF", 300)):
                with self.subTest(widths=widths, height=height, fmt=fmt):
                    estimate = estimate_export_job(
                        **settings, widths_mm=widths, height_mm=height, export_format=fmt
                    )
                    self.assertEqual(estimate.effective_dpi, expected)
                    if expected == 277:
                        self.assertIn("JPEG", " ".join(estimate.warnings))
        with self.assertRaisesRegex(ValueError, "JPEG"):
            estimate_export_job(**settings, widths_mm=[25000], height_mm=10, export_format="jpg")

    def test_jpeg_encoder_uses_reduced_dpi_on_all_panels(self):
        src = self.root / "banner.png"
        Image.new("RGB", (60, 1), "red").save(src)
        opts = ExportOptions(0, [6000, 25], 2.54, 0, 300, self.root / "out", export_fmt="jpg")
        paths = process_file(src, opts).output_paths
        for path, width in zip(paths, opts.widths_mm, strict=True):
            with Image.open(path) as image:
                self.assertEqual(image.size, (round(width * 277 / 25.4), 28))
                self.assertEqual(image.info["dpi"], (277, 277))

    def test_profile_conversion_can_legitimately_collapse_different_samples(self):
        # Two CMYK values in the darkest part of the profile map to one sRGB
        # color. Their boundary lies exactly on a TIFF output strip boundary.
        icc = _bundled_profile(fitz.csCMYK)
        data = np.full((512, 72, 4), [0, 0, 0, 255], dtype=np.uint8)
        data[256:, :, 0] = 1
        transform = ImageCms.buildTransformFromOpenProfiles(
            ImageCms.ImageCmsProfile(BytesIO(icc)), ImageCms.createProfile("sRGB"), "CMYK", "RGB"
        )
        expected = np.asarray(ImageCms.applyTransform(Image.fromarray(data, "CMYK"), transform))
        self.assertTrue(np.all(expected == expected[0, 0]))
        src = self.root / "ink.tif"
        tifffile.imwrite(src, data, photometric="separated", resolution=(72, 72), iccprofile=icc)
        for fmt in ("tif", "jpg", "pdf"):
            with self.subTest(fmt=fmt):
                opts = ExportOptions(
                    0, [25.4], 512 * 25.4 / 72, 0, 72, self.root / "out", export_fmt=fmt,
                    icc_mode="Convert", icc_profile_path=str(self.srgb),
                )
                result = _read(process_file(src, opts).output_paths[0])
                np.testing.assert_allclose(result, expected, atol=2 if fmt == "jpg" else 0, rtol=0)

    def test_variation_between_transformed_tiff_strips_still_catches_a_blank_output(self):
        src = self.root / "bands.tif"
        data = np.zeros((512, 72, 3), dtype=np.uint8)
        data[256:, :, 0] = 255
        tifffile.imwrite(src, data, photometric="rgb", resolution=(72, 72), iccprofile=self.swapped)
        opts = ExportOptions(
            0, [25.4], 512 * 25.4 / 72, 0, 72, self.root / "out", export_fmt="tif",
            icc_mode="Convert", icc_profile_path=str(self.srgb),
        )

        def blank(path, **kwargs):
            Image.new("RGB", (72, 512), "white").save(
                path, dpi=(72, 72), icc_profile=self.srgb.read_bytes()
            )
            return verify_raster_output(path, **kwargs)

        with (
            patch("src.artboard_cutter_core.raster_export.verify_raster_output", blank),
            self.assertRaisesRegex(ExportError, "blank/uniform"),
        ):
            process_file(src, opts)
        self.assertEqual(list(opts.output_root.iterdir()), [])
