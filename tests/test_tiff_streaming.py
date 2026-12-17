"""Resource and failure paths of premultiplied TIFF compression."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core import lossless_tiff_pdf as writer
from src.artboard_cutter_core.errors import ExportCancelled, ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.tiff_compression import FlateStream
from src.artboard_cutter_core.tiff_strips import iter_tiff_blocks
from src.artboard_cutter_core.verification import original_image_xref, verify_pdf_output


class TiffStreamingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "art.tif"
        self.out = self.root / "out"
        self.out.mkdir()
        self.previous = self.out / "art_1.pdf"
        self.previous.write_bytes(b"previous")
        self.options = ExportOptions(0, [1, 1], 2, 0, 72, self.out, preserve_vectors=True, overwrite=True)

    def _fixture(self, *, narrow=False):
        # A one-column panel makes a PNG row prefix costly on noisy colors.
        # Both panels should select plain Flate for color and PNG for alpha.
        shape = (32768, 2, 4) if narrow else (256, 512, 4)
        pixels = np.random.default_rng(38).integers(0, 65536, shape, dtype=np.uint16)
        pixels[:, :, -1] = 65535
        tifffile.imwrite(
            self.source, pixels, photometric="rgb", extrasamples="assocalpha",
            rowsperstrip=4096 if narrow else 64, compression="deflate", predictor=True,
        )

    def _assert_unchanged(self):
        self.assertEqual(list(self.out.iterdir()), [self.previous])
        self.assertEqual(self.previous.read_bytes(), b"previous")

    def test_spill_and_shared_replay_are_byte_identical_to_cached_export(self):
        self._fixture(narrow=True)
        with (
            patch.object(writer, "iter_tiff_blocks", wraps=iter_tiff_blocks) as reads,
            patch.object(tempfile, "TemporaryFile", side_effect=AssertionError("Unnecessary disk spool")),
        ):
            baseline = [p.read_bytes() for p in process_file(self.source, self.options).output_paths]
        self.assertEqual(reads.call_count, 1)
        with (
            patch.object(writer, "_SPOOL_BUDGET", 96),
            patch.object(writer, "iter_tiff_blocks", wraps=iter_tiff_blocks) as reads,
            patch.object(tempfile, "TemporaryFile", wraps=tempfile.TemporaryFile) as spills,
        ):
            paths = process_file(self.source, self.options).output_paths
        self.assertEqual(reads.call_count, 2)
        self.assertGreater(spills.call_count, 0)
        self.assertLessEqual(spills.call_count, 2 * len(paths))
        self.assertEqual([p.read_bytes() for p in paths], baseline)
        self.assertCountEqual(self.out.iterdir(), paths)

    def test_changed_data_on_replay_cannot_replace_previous_outputs(self):
        self._fixture(narrow=True)
        runs = 0

        def change_second_pass(*args, **kwargs):
            nonlocal runs
            runs += 1
            for first, rows in iter_tiff_blocks(*args, **kwargs):
                if runs == 2 and first == 0:
                    rows = rows.copy()
                    rows[0, 0, 0] ^= 1
                yield first, rows

        with (
            patch.object(writer, "_SPOOL_BUDGET", 96),
            patch.object(writer, "iter_tiff_blocks", change_second_pass),
            self.assertRaisesRegex(ExportError, "TIFF data changed"),
        ):
            process_file(self.source, self.options)
        self._assert_unchanged()

    def test_wrong_declared_length_of_unpainted_image_blocks_publication(self):
        self._fixture()

        def shorten_length(path, **kwargs):
            with fitz.open(path) as pdf:
                original = original_image_xref(pdf, pdf[0].get_images()[0][0])
                length = int(pdf.xref_get_key(original, "Length")[1])
            data = path.read_bytes()
            key = f"/Length {length}".encode()
            self.assertEqual(data.count(key), 1)
            path.write_bytes(data.replace(key, f"/Length {length - 1}".encode()))
            return verify_pdf_output(path, **kwargs)

        with (
            patch.object(writer, "verify_pdf_output", shorten_length),
            self.assertRaisesRegex(ExportError, "stream length"),
        ):
            process_file(self.source, self.options)
        self._assert_unchanged()

    def test_cancellation_during_replay_cleans_up_spilled_streams(self):
        self._fixture(narrow=True)
        cancelled = threading.Event()
        runs = 0
        self.options = ExportOptions(
            0, [1, 1], 2, 0, 72, self.out, preserve_vectors=True, overwrite=True,
            cancel_check=cancelled.is_set,
        )

        def cancel_on_replay(*args, **kwargs):
            nonlocal runs
            runs += 1
            for block in iter_tiff_blocks(*args, **kwargs):
                yield block
                if runs == 2:
                    cancelled.set()

        with (
            patch.object(writer, "_SPOOL_BUDGET", 96),
            patch.object(writer, "iter_tiff_blocks", cancel_on_replay),
            self.assertRaises(ExportCancelled),
        ):
            process_file(self.source, self.options)
        self.assertEqual(runs, 2)
        self._assert_unchanged()

    def test_worker_failure_cannot_publish_partial_pdfs(self):
        self._fixture()
        main_thread = threading.current_thread()
        write = FlateStream.write

        def fail_worker(stream, pixels):
            if threading.current_thread() is not main_thread and pixels.ndim == 2:
                raise OSError("alpha worker failure")
            write(stream, pixels)

        with (
            patch.object(writer, "_SPOOL_BUDGET", 96),
            patch.object(FlateStream, "write", fail_worker),
            self.assertRaisesRegex(ExportError, "alpha worker failure"),
        ):
            process_file(self.source, self.options)
        self._assert_unchanged()

    def test_invalid_prediction_in_hidden_original_blocks_replacement(self):
        alpha = np.arange(256 * 128, dtype=np.uint16).reshape(256, 128)
        pixels = np.stack((alpha, alpha // 2, alpha // 3, alpha), axis=-1)
        tifffile.imwrite(self.source, pixels, photometric="rgb", extrasamples="assocalpha")

        def change_row_width(path, **kwargs):
            with fitz.open(path) as pdf:
                original = original_image_xref(pdf, pdf[0].get_images()[0][0])
                self.assertEqual(pdf.xref_get_key(original, "DecodeParms/Columns"), ("int", "64"))
                pdf.xref_set_key(original, "DecodeParms/Columns", "63")
                pdf.saveIncr()
            return verify_pdf_output(path, **kwargs)

        with (
            patch.object(writer, "verify_pdf_output", change_row_width),
            self.assertRaisesRegex(ExportError, "predictor settings"),
        ):
            process_file(self.source, self.options)
        self._assert_unchanged()

    def test_missing_prediction_dictionary_blocks_replacement_for_image_and_both_masks(self):
        alpha = np.arange(256 * 128, dtype=np.uint16).reshape(256, 128)
        pixels = np.stack((alpha, alpha // 2, alpha // 3, alpha), axis=-1)
        tifffile.imwrite(self.source, pixels, photometric="rgb", extrasamples="assocalpha")

        def drop_predictor(path, **kwargs):
            with fitz.open(path) as pdf:
                painted, mask = pdf[0].get_images()[0][:2]
                original = original_image_xref(pdf, painted)
                original_mask = int(pdf.xref_get_key(original, "SMask")[1].split()[0])
                target = (original, mask, original_mask)[index]
                self.assertEqual(pdf.xref_get_key(target, "DecodeParms/Predictor"), ("int", "15"))
                pdf.xref_set_key(target, "DecodeParms", "null")
                pdf.saveIncr()
            return verify_pdf_output(path, **kwargs)

        for index in range(3):
            with self.subTest(stream=index), patch.object(writer, "verify_pdf_output", drop_predictor):
                with self.assertRaisesRegex(ExportError, "predictor settings"):
                    process_file(self.source, self.options)
                self._assert_unchanged()
