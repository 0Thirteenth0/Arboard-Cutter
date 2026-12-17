"""Regression coverage for errors that must not turn into successful exports."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

import artboard_cutter as cli
from src.artboard_cutter_core.errors import ExportCancelled, ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.raster_images import save_raster_pil
from src.artboard_cutter_core.verification import (
    original_image_xref,
    verify_pdf_output,
    verify_raster_output,
)


class ExportFailureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "poster.pdf"
        with fitz.open() as pdf:
            page = pdf.new_page(width=72, height=72)
            page.insert_text((5, 24), "Poster")
            pdf.save(self.src)

    def test_failed_page_box_prevents_replacement(self):
        old = self.root / "poster_1.pdf"
        old.write_bytes(b"previous")
        options = ExportOptions(0, [25.4], 25.4, 0, 72, self.root, overwrite=True)
        with (
            patch.object(fitz.Page, "set_bleedbox", side_effect=ValueError("invalid bleed box")),
            self.assertRaisesRegex(ExportError, "invalid bleed box"),
        ):
            process_file(self.src, options)
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertEqual(set(self.root.iterdir()), {self.src, old})

    def test_failed_requested_cli_border_retains_previous_set(self):
        old = self.root / "poster_1.pdf"
        old.write_bytes(b"previous")
        with (
            patch.object(fitz.Page, "new_shape", side_effect=RuntimeError("border failed")),
            self.assertRaisesRegex(RuntimeError, "border failed"),
        ):
            cli.export_artboard_crops_from_scaled_pdf_bytes(
                self.src.read_bytes(), [25.4], 25.4, 0, "poster", self.root,
                log=False, draw_edges=True, dpi=72, overwrite=True,
            )
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertEqual(set(self.root.iterdir()), {self.src, old})

    def test_failed_tiff_strip_verification_prevents_replacement(self):
        old = self.root / "poster_1.tif"
        old.write_bytes(b"previous")
        options = ExportOptions(0, [25.4], 25.4, 0, 72, self.root, export_fmt="tiff", overwrite=True)
        with (
            patch.object(tifffile.TiffPage, "segments", side_effect=OSError("strip read failed")),
            self.assertRaisesRegex(ExportError, "strip read failed"),
        ):
            process_file(self.src, options)
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertEqual(set(self.root.iterdir()), {self.src, old})

    def test_damaged_final_strip_after_varied_strip_blocks_publication(self):
        old = self.root / "poster_1.tif"
        old.write_bytes(b"previous")

        def damage(path, **kwargs):
            with tifffile.TiffFile(path) as tif:
                page = tif.pages[0]
                self.assertGreater(len(page.dataoffsets), 2)
                offset, size = page.dataoffsets[-1], page.databytecounts[-1]
            with path.open("r+b") as stream:
                stream.seek(offset)
                stream.write(bytes(size))
            return verify_raster_output(path, **kwargs)

        options = ExportOptions(0, [25.4], 254, 0, 300, self.root, export_fmt="tif", overwrite=True)
        with (
            patch("src.artboard_cutter_core.raster_export.verify_raster_output", damage),
            self.assertRaisesRegex(ExportError, "deflate|strip|TIFF"),
        ):
            process_file(self.src, options)
        self.assertEqual(old.read_bytes(), b"previous")

    def test_cancel_during_verification_stops_decoding_later_strips(self):
        read = tifffile.TiffPage.segments
        count = 0

        def watch(page, **kwargs):
            nonlocal count
            for segment in read(page, **kwargs):
                count += 1
                yield segment

        options = ExportOptions(0, [25.4], 254, 0, 300, self.root, export_fmt="tif", cancel_check=lambda: count > 1)
        with patch.object(tifffile.TiffPage, "segments", watch), self.assertRaises(ExportCancelled):
            process_file(self.src, options)
        self.assertEqual(count, 2)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_lossless_checksum_covers_both_image_and_mask_copies(self):
        source = self.root / "alpha.tif"
        old = self.root / "alpha_1.pdf"
        old.write_bytes(b"previous")
        options = ExportOptions(0, [25.4], 25.4, 0, 72, self.root, preserve_vectors=True, overwrite=True)
        for size in (8, 128):
            data = np.arange(size * size * 4, dtype=np.uint16).reshape(size, size, 4)
            data[:, :, 3] //= 2
            data[:, :, 3] += 32768
            tifffile.imwrite(source, data, photometric="rgb", extrasamples="assocalpha")
            for target in ("original", "original mask", "display", "display mask"):
                def damage(path, target=target, **kwargs):
                    with fitz.open(path) as pdf:
                        image = pdf[0].get_images()[0][0]
                        if target.startswith("original"):
                            image = original_image_xref(pdf, image)
                        if target.endswith("mask"):
                            image = int(pdf.xref_get_key(image, "SMask")[1].split()[0])
                        encoded = pdf.xref_stream_raw(image)
                    contents = path.read_bytes()
                    offset = contents.index(f"{image} 0 obj\n".encode())
                    start = contents.index(encoded, offset)
                    with path.open("r+b") as stream:
                        stream.seek(start)
                        stream.write(bytes(len(encoded)))
                    return verify_pdf_output(path, **kwargs)

                with (
                    self.subTest(size=size, target=target),
                    patch("src.artboard_cutter_core.lossless_tiff_pdf.verify_pdf_output", damage),
                    self.assertRaisesRegex(ExportError, "checksum"),
                ):
                    process_file(source, options)
        self.assertEqual(old.read_bytes(), b"previous")

    def test_document_stream_retry_is_limited_to_read_errors(self):
        original = fitz.open

        def deny_path(*args, **kwargs):
            if "stream" not in kwargs:
                raise OSError("filename unavailable")
            return original(*args, **kwargs)

        with patch.object(fitz, "open", deny_path), open_pdf_robust(self.src) as pdf:
            self.assertIn("Poster", pdf[0].get_text())
        with (
            patch.object(fitz, "open", side_effect=TypeError("invalid reader argument")),
            self.assertRaisesRegex(TypeError, "invalid reader argument"),
        ):
            open_pdf_robust(self.src)

    def test_preflight_warns_if_available_space_is_unknown(self):
        for preserve in (True, False):
            with self.subTest(lossless=preserve), patch("shutil.disk_usage", side_effect=OSError("drive offline")):
                estimate = estimate_export_job(
                    widths_mm=[25.4], height_mm=25.4, bleed_mm=0, overlap_mm=0, overlap_mode="shared",
                    dpi=72, color_mode="RGB", export_format="pdf", preserve_vectors=preserve,
                    source_size_bytes=128, output_root=self.root,
                )
                self.assertIsNone(estimate.free_disk_bytes)
                self.assertTrue(any("disk space" in warning for warning in estimate.warnings))

    def test_a_write_error_is_not_retried_without_resolution(self):
        destination = self.root / "poster.png"
        image = Image.new("RGB", (16, 8))
        original = image.save

        def fail_with_dpi(*args, **kwargs):
            if "dpi" in kwargs:
                raise OSError("disk full")
            original(*args, **kwargs)

        with (
            patch.object(image, "save", fail_with_dpi),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            save_raster_pil(image, destination, "png", 144)
        self.assertFalse(destination.exists())
