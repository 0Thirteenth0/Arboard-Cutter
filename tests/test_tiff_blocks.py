import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import tifffile

from src.artboard_cutter_core import tiff_strips


class TiffBlockTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "source.tif"
        # Different high and low bytes expose truncation and byte swaps.
        self.pixels = np.arange(19 * 35 * 3, dtype=np.uint16).reshape(19, 35, 3) * 137
        self.pixels[0, 0] = [1, 256, 65535]

    def test_strips_and_partial_edge_tiles_preserve_each_channel(self):
        for dtype, endian, separate, tiled, compression in product(
            (np.uint8, np.uint16), ("<", ">"), (False, True), (False, True), (None, "deflate", "lzw")
        ):
            with self.subTest(
                dtype=dtype, endian=endian, separate=separate, tiled=tiled, compression=compression
            ):
                pixels = self.pixels.astype(dtype)
                tifffile.imwrite(
                    self.path,
                    pixels.transpose(2, 0, 1) if separate else pixels,
                    photometric="rgb",
                    planarconfig="separate" if separate else "contig",
                    compression=compression,
                    predictor=bool(compression),
                    byteorder=endian,
                    **({"tile": (16, 16)} if tiled else {"rowsperstrip": 7}),
                )
                budget = pixels[0].nbytes * 3
                with (
                    tifffile.TiffFile(self.path) as tiff,
                    patch.object(tiff_strips, "_ROW_BLOCK_BYTES", budget),
                    patch.object(tifffile.TiffPage, "asarray", side_effect=AssertionError("Full page read")),
                ):
                    next_row = 0
                    for first, block in tiff_strips.iter_tiff_blocks(tiff.filehandle, tiff.pages[0]):
                        self.assertEqual(first, next_row)
                        self.assertLessEqual(block.nbytes, budget)
                        self.assertEqual(block.dtype, dtype)
                        next_row += len(block)
                        np.testing.assert_array_equal(block, pixels[first:next_row])
                    self.assertEqual(next_row, len(pixels))

    def test_raw_grayscale_reads_only_distinct_requested_rows(self):
        gray = self.pixels[:, :, 1]
        tifffile.imwrite(self.path, gray, photometric="minisblack", rowsperstrip=7, byteorder=">")
        selected = np.array([0, 1, 1, 5, 6, 17])
        with tifffile.TiffFile(self.path) as tiff:
            handle = Mock(wraps=tiff.filehandle)
            blocks = list(tiff_strips.iter_tiff_blocks(handle, tiff.pages[0], sampled_rows=selected))
            self.assertEqual([first for first, _ in blocks], [0, 5, 17])
            expected = gray[np.unique(selected), :, None]
            np.testing.assert_array_equal(np.concatenate([block for _, block in blocks]), expected)
            self.assertEqual(sum(call.args[0] for call in handle.read.call_args_list), expected.nbytes)

    def test_raw_strip_byte_count_must_cover_both_bytes_per_sample(self):
        tifffile.imwrite(self.path, self.pixels, photometric="rgb")
        with tifffile.TiffFile(self.path) as tiff:
            page = tiff.pages[0]
            page.databytecounts = (self.pixels.size,)
            handle = Mock(wraps=tiff.filehandle)
            with self.assertRaisesRegex(RuntimeError, "shorter"):
                next(tiff_strips.iter_tiff_blocks(handle, page))
            handle.read.assert_not_called()

    def test_oversized_decoded_strip_tile_and_tile_row_rejected_before_read(self):
        for width, options in (
            (16, {"rowsperstrip": 16}),
            (1, {"tile": (16, 16)}),
            (35, {"tile": (16, 16)}),
        ):
            with self.subTest(width=width):
                pixels = np.zeros((16, width, 3), dtype=np.uint16)
                tifffile.imwrite(self.path, pixels, photometric="rgb", compression="deflate", **options)
                limit = max(16, width) * 16 * 3
                with tifffile.TiffFile(self.path) as tiff, patch.object(tiff_strips, "MAX_STRIP_BYTES", limit):
                    handle = Mock(wraps=tiff.filehandle)
                    self.assertLess(max(tiff.pages[0].databytecounts), limit)
                    with self.assertRaisesRegex(RuntimeError, "too large"):
                        next(tiff_strips.iter_tiff_blocks(handle, tiff.pages[0]))
                    handle.read.assert_not_called()

    def test_encoded_length_is_bounded_independently_of_decoded_size(self):
        tifffile.imwrite(self.path, self.pixels, photometric="rgb", compression="deflate")
        limit = self.pixels.nbytes
        with tifffile.TiffFile(self.path) as tiff, patch.object(tiff_strips, "MAX_STRIP_BYTES", limit):
            page = tiff.pages[0]
            page.databytecounts = (limit + 1,)
            handle = Mock(wraps=tiff.filehandle)
            with self.assertRaisesRegex(RuntimeError, "strip is too large"):
                next(tiff_strips.iter_tiff_blocks(handle, page))
            handle.read.assert_not_called()

    def test_signed_or_float_samples_are_not_reinterpreted_as_unsigned(self):
        for dtype in (np.int16, np.float32):
            with self.subTest(dtype=dtype):
                tifffile.imwrite(self.path, self.pixels.astype(dtype), photometric="rgb")
                with tifffile.TiffFile(self.path) as tiff, self.assertRaisesRegex(RuntimeError, "unsigned"):
                    next(tiff_strips.iter_tiff_blocks(tiff.filehandle, tiff.pages[0]))
