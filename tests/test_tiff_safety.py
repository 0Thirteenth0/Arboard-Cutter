import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core.errors import ExportCancelled, ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.lossless_tiff_pdf import export_lossless_tiff_pdf
from src.artboard_cutter_core.pdf_io import _TiffDocument, open_pdf_robust
from src.artboard_cutter_core.verification import verify_pdf_output


class TiffSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.tif"
        self.out = self.root / "panels"

    def _fallback(self, pixels, **options):
        tifffile.imwrite(self.source, pixels, photometric="rgb", resolution=(72, 72), **options)
        doc = _TiffDocument(self.source)
        self.addCleanup(doc.close)
        return doc.load_page(0)

    def test_single_strip_preview_reads_only_contributing_rows(self):
        pixels = np.arange(1024 * 256 * 3, dtype=np.uint8).reshape(1024, 256, 3)
        pixels[:, :, 0] = np.arange(1024, dtype=np.uint8)[:, None]
        page = self._fallback(pixels, rowsperstrip=1024)
        handle = page._document._tiff.filehandle
        read = type(handle).read
        sizes = []

        def counted_read(file, size=-1, *args, **kwargs):
            if file is handle:
                sizes.append(size)
            return read(file, size, *args, **kwargs)

        with patch.object(type(handle), "read", counted_read):
            pix = page.get_pixmap(matrix=fitz.Matrix(2 / 256, 1 / 4), clip=fitz.Rect(0, 500, 256, 528))
        # All 28 contributing rows must be averaged, even in a 1024-row strip.
        self.assertEqual(sum(sizes), 28 * 256 * 3)
        expected = pixels[500:528].reshape(7, 4, 2, 128, 3).mean(axis=(1, 3))
        self.assertEqual(pix.samples, (expected + 0.5).astype(np.uint8).tobytes())

    def test_cropped_band_repeats_rows_across_strip_boundaries(self):
        pixels = np.arange(9 * 8 * 3, dtype=np.uint8).reshape(9, 8, 3)
        for compression in (None, "lzw", "deflate"):
            with self.subTest(compression=compression):
                self.source = self.root / f"{compression}.tif"
                page = self._fallback(pixels, rowsperstrip=4, compression=compression)
                pix = page.get_pixmap(matrix=fitz.Matrix(1, 2), clip=fitz.Rect(2, 3, 6, 9))
                self.assertEqual(pix.samples, pixels[3:9, 2:6].repeat(2, axis=0).tobytes())

    def test_rejected_tiff_open_skips_whole_file_retry(self):
        tifffile.imwrite(self.source, np.zeros((40, 80, 3), dtype=np.uint8), photometric="rgb")
        with patch("src.artboard_cutter_core.pdf_io.fitz.open", side_effect=RuntimeError("Too large")) as probe:
            doc = open_pdf_robust(self.source)
            self.addCleanup(doc.close)
            self.assertIsInstance(doc, _TiffDocument)
            probe.assert_called_once_with(str(self.source))

    def test_large_compressed_strip_is_rejected_before_read(self):
        page = self._fallback(np.zeros((128, 32, 3), dtype=np.uint8), compression="lzw")
        handle = page._document._tiff.filehandle
        with (
            patch("src.artboard_cutter_core.tiff_strips.MAX_STRIP_BYTES", 1024),
            patch.object(type(handle), "read", side_effect=AssertionError("Strip was read")),
            self.assertRaisesRegex(RuntimeError, "strip is too large"),
        ):
            page.get_pixmap()

    def test_rgb_alpha_prints_on_white(self):
        pixels = np.array([[[255, 0, 0, 0], [255, 0, 0, 128], [0, 0, 255, 255]]], dtype=np.uint8)
        page = self._fallback(pixels, extrasamples="unassalpha", compression="lzw")
        self.assertEqual(page.get_pixmap().samples, bytes([255, 255, 255, 255, 127, 127, 0, 0, 255]))

    def test_associated_alpha_is_not_applied_twice(self):
        pixels = np.array([[[0, 0, 0, 0], [128, 0, 0, 128], [0, 0, 255, 255]]], dtype=np.uint8)
        page = self._fallback(pixels, extrasamples="assocalpha")
        self.assertEqual(page.get_pixmap().samples, bytes([255, 255, 255, 255, 127, 127, 0, 0, 255]))

    def test_16_bit_preview_uses_high_bytes_and_lossless_pdf_keeps_both(self):
        pixels = np.arange(6 * 13 * 3, dtype=np.uint16).reshape(6, 13, 3) * 271
        page = self._fallback(
            np.moveaxis(pixels, -1, 0), planarconfig="separate", rowsperstrip=4, byteorder=">"
        )
        self.assertEqual((page.rect.width, page.rect.height), (13, 6))
        self.assertEqual(page.get_pixmap().samples, (pixels >> 8).astype(np.uint8).tobytes())
        options = ExportOptions(0, [13], 6, 0, 72, self.out, preserve_vectors=True)
        with patch("src.artboard_cutter_core.export.open_pdf_robust") as converter:
            result = process_file(self.source, options)
        converter.assert_not_called()
        with fitz.open(result.output_paths[0]) as pdf:
            image = pdf[0].get_images()[0][0]
            self.assertEqual(pdf.xref_get_key(image, "BitsPerComponent"), ("int", "16"))
            self.assertEqual(pdf.xref_stream(image), pixels.astype(">u2").tobytes())

    def test_lossless_mode_rejects_unsupported_samples_without_replacing_output(self):
        options = ExportOptions(0, [16], 16, 0, 72, self.out, preserve_vectors=True, overwrite=True)
        self.out.mkdir()
        previous = self.out / "source_1.pdf"
        previous.write_bytes(b"previous")
        for dtype, extras, reason in (
            (np.int16, (), "unsigned"),
            (np.float16, (), "unsigned"),
            (np.uint32, (), "32-bit"),
            (np.uint16, ("unspecified",), "extra channels"),
            (np.uint16, ("unassalpha", "assocalpha"), "extra channels"),
            (np.uint16, ("unassalpha", "unspecified"), "extra channels"),
        ):
            with self.subTest(dtype=dtype, extras=extras):
                pixels = np.zeros((16, 16, 3 + len(extras)), dtype=dtype)
                tifffile.imwrite(self.source, pixels, photometric="rgb", extrasamples=extras)
                with self.assertRaisesRegex(ExportError, reason):
                    process_file(self.source, options)
                self.assertEqual(list(self.out.iterdir()), [previous])
                self.assertEqual(previous.read_bytes(), b"previous")

    def test_cancel_during_alpha_export_releases_staged_files_and_masks(self):
        from src.artboard_cutter_core.tiff_strips import iter_tiff_blocks

        pixels = np.arange(64 * 128 * 4, dtype=np.uint16).reshape(64, 128, 4)
        self.out.mkdir()
        previous = self.out / "source_1.pdf"
        previous.write_bytes(b"previous")
        cancelled = Event()

        def cancel_after_first_block(*args, **kwargs):
            for block in iter_tiff_blocks(*args, **kwargs):
                yield block
                cancelled.set()

        options = ExportOptions(
            0, [5, 5], 4, 0, 72, self.out, preserve_vectors=True, overwrite=True, cancel_check=cancelled.is_set
        )
        for tag in ("unassalpha", "assocalpha"):
            with self.subTest(tag=tag):
                cancelled.clear()
                tifffile.imwrite(self.source, pixels, photometric="rgb", extrasamples=tag, rowsperstrip=13)
                with (
                    patch("src.artboard_cutter_core.lossless_tiff_pdf.iter_tiff_blocks", cancel_after_first_block),
                    self.assertRaises(ExportCancelled),
                ):
                    process_file(self.source, options)
                self.assertEqual(list(self.out.iterdir()), [previous])
                self.assertEqual(previous.read_bytes(), b"previous")

    def test_cancel_during_lossless_verification_preserves_previous_outputs(self):
        pixels = np.arange(120, dtype=np.uint8).reshape(4, 10, 3)
        tifffile.imwrite(self.source, pixels, photometric="rgb")
        self.out.mkdir()
        old = self.out / "source_1.pdf"
        old.write_bytes(b"old output")
        for cancel_at in (1, 2):
            with self.subTest(cancel_at=cancel_at):
                cancelled = Event()
                verified = []

                def verify(path, cancel_at=cancel_at, verified=verified, cancelled=cancelled, **kwargs):
                    verified.append(path)
                    if len(verified) == cancel_at:
                        cancelled.set()
                    return verify_pdf_output(path, **kwargs)

                with (
                    patch("src.artboard_cutter_core.lossless_tiff_pdf.verify_pdf_output", side_effect=verify),
                    self.assertRaises(ExportCancelled),
                ):
                    export_lossless_tiff_pdf(
                        self.source, page_index=0, widths_mm=[5, 5], height_mm=4,
                        bleed_mm=0, overlap_mm=0, overlap_mode="shared",
                        base_name="source", outdir=self.out, overwrite=True,
                        cancel_check=cancelled.is_set,
                    )
                self.assertEqual(len(verified), cancel_at)
                self.assertEqual(list(self.out.iterdir()), [old])
                self.assertEqual(old.read_bytes(), b"old output")
