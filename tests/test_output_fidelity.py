"""Read published samples, rendered print colors and rejected staged outputs."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import imagecodecs
import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.lossless_png import inspect_lossless_png
from src.artboard_cutter_core.units import pt_to_mm
from src.artboard_cutter_core.vector_export import (
    export_artboards_vector_uniform,
    print_pixmap,
    printable_page,
)
from src.artboard_cutter_core.verification import (
    verify_pdf_output,
    verify_raster_output,
)
from tests.test_lossless_16bit import _bundled_profile
from tests.test_transparency_rendering import _PDFTOPPM, _render_mupdf, _render_poppler


class OutputFidelityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out"

    def export(self, source, fmt="lossless", size=(144, 72), panels=1):
        width, height = size
        options = ExportOptions(
            0, [pt_to_mm(width / panels)] * panels, pt_to_mm(height), 0, 72, self.out,
            export_fmt="pdf" if fmt == "lossless" else fmt, preserve_vectors=fmt == "lossless", overwrite=True,
        )
        return process_file(source, options).output_paths

    def test_png16_preserves_color_and_alpha_across_panels(self):
        source = self.root / "deep.png"
        for channels in range(1, 5):
            with self.subTest(channels=channels):
                pixels = np.random.default_rng(421).integers(0, 65536, (5, 12, channels), dtype=np.uint16)
                pixels[0, :2, 0] = [28929, 29167]
                alpha = channels in (2, 4)
                if alpha:
                    pixels[0, :3, -1] = [0, 1, 65535]
                source.write_bytes(imagecodecs.png_encode(pixels.squeeze(-1) if channels == 1 else pixels))
                self.assertEqual(inspect_lossless_png(source).bits, 16)
                paths = self.export(source, panels=2)
                for path, panel in zip(paths, np.split(pixels.astype(">u2"), 2, axis=1), strict=True):
                    with fitz.open(path) as doc:
                        image, mask, w, h, bits = doc[0].get_images()[0][:5]
                        self.assertEqual((w, h, bits), (6, 5, 16))
                        self.assertEqual(doc.xref_stream(image), panel[:, :, :channels - int(alpha)].tobytes())
                        self.assertEqual(bool(mask), alpha)
                        if alpha:
                            self.assertEqual(doc.xref_stream(mask), panel[:, :, -1].tobytes())

    def test_png_hidden_samples_icc_and_mask_survive(self):
        source = self.root / "color.png"
        rgba = np.full((8, 4, 4), [97, 173, 81, 0], dtype=np.uint8)
        rgba[:, :, 3] = [0, 64, 128, 255]
        profile = _bundled_profile(fitz.csRGB)
        Image.fromarray(rgba).save(source, icc_profile=profile)
        path, = self.export(source)
        with fitz.open(path) as doc:
            image, mask = doc[0].get_images()[0][:2]
            self.assertEqual(doc.xref_stream(image), rgba[:, :, :3].tobytes())
            self.assertEqual(doc.xref_stream(mask), rgba[:, :, 3].tobytes())
            profile_ref = doc.xref_get_key(image, "ColorSpace")[1].split()[1]
            self.assertEqual(doc.xref_stream(int(profile_ref)), profile)
            self.assertEqual(doc[0].get_pixmap().pixel(8, 30), (255, 255, 255))

    def test_png_legacy_document_export_cannot_silently_reduce_depth(self):
        source = self.root / "levels.png"
        samples = np.array([[28929, 29167]], dtype=np.uint16)
        Image.fromarray(samples).save(source)
        self.out.mkdir()
        args = ([25.4], 12.7, 0, 0, "shared", "panel", self.out)
        with fitz.open(source) as doc:
            panel, = export_artboards_vector_uniform(doc, *args)
        with fitz.open(panel) as doc:
            image = doc[0].get_images()[0]
            self.assertEqual(image[4], 16)
            self.assertEqual(doc.xref_stream(image[0]), samples.astype(">u2").tobytes())
        with (
            fitz.open("png", source.read_bytes()) as doc,
            self.assertRaisesRegex(ValueError, "original PNG"),
        ):
            export_artboards_vector_uniform(doc, *args)

    def test_png_palette_transparency_is_retained(self):
        source = self.root / "palette.png"
        image = Image.new("P", (2, 1), 1)
        image.putpalette([70, 33, 44, 56, 22, 123])
        image.putpixel((0, 0), 0)
        image.save(source, transparency=bytes([0, 115]))
        path, = self.export(source)
        with fitz.open(path) as doc:
            image_ref, mask = doc[0].get_images()[0][:2]
            self.assertEqual(doc.xref_stream(image_ref), bytes([70, 33, 44, 56, 22, 123]))
            self.assertEqual(doc.xref_stream(mask), bytes([0, 115]))

    def test_png16_straight_color_is_composited_once_at_print_size(self):
        source = self.root / "proof.png"
        colors = np.array([65535, 16448, 257], dtype=np.uint16)
        alpha = np.array([0, 16384, 32768, 65535], dtype=np.uint16)
        rgba = np.empty((72, 144, 4), dtype=np.uint16)
        rgba[:, :, :3] = colors
        rgba[:, :, 3] = alpha.repeat(36)
        source.write_bytes(imagecodecs.png_encode(rgba))
        path, = self.export(source)
        opacity = alpha[:, None] / 65535
        expected = np.rint(colors / 257 * opacity + 255 * (1 - opacity))
        readers = [_render_mupdf]
        if _PDFTOPPM:
            readers.append(_render_poppler)
        for render in readers:
            with self.subTest(reader=render.__name__):
                proof = render(path)
                self.assertEqual(proof.shape, rgba.shape[:2] + (3,))
                np.testing.assert_allclose(proof[36, 18::36], expected, atol=3, rtol=0)

    def test_bad_tiff_icc_blocks_export_even_if_byte_checks_are_disabled(self):
        source = self.root / "art.tif"
        for profile in (_bundled_profile(fitz.csCMYK), b"truncated"):
            tifffile.imwrite(source, np.ones((8, 9, 3), dtype=np.uint16), photometric="rgb", iccprofile=profile)
            options = ExportOptions(0, [10], 10, 0, 72, self.out, preserve_vectors=True, verify_outputs=False)
            with self.subTest(length=len(profile)), self.assertRaisesRegex(ExportError, "ICC profile"):
                process_file(source, options)
            self.assertFalse(list(self.out.glob("*.pdf")))

    def test_native_pdf_missing_or_shifted_paint_does_not_replace_previous(self):
        source = self.root / "art.tif"
        pixels = np.full((72, 144, 4), [32768, 0, 0, 32768], dtype=np.uint16)
        pixels[:, 72:, :3] = [0, 0, 32768]
        tifffile.imwrite(source, pixels, photometric="rgb", extrasamples="assocalpha")
        path, = self.export(source)
        original = path.read_bytes()
        for before, after in ((b"/Im0 Do", b"       "), (b"0.00000001 0.00000001 cm", b"9.00000001 0.00000001 cm")):
            def damage(stage, before=before, after=after, **kwargs):
                data = stage.read_bytes()
                self.assertIn(before, data)
                stage.write_bytes(data.replace(before, after))
                return verify_pdf_output(stage, **kwargs)

            with (
                self.subTest(command=before),
                patch("src.artboard_cutter_core.lossless_tiff_pdf.verify_pdf_output", damage),
                self.assertRaisesRegex(ExportError, "placement"),
            ):
                self.export(source)
            self.assertEqual(path.read_bytes(), original)

    def test_truncated_jpg_blocked_after_staging(self):
        source = self.root / "gradient.png"
        Image.fromarray(np.tile(np.arange(240, dtype=np.uint8), (160, 1))).save(source)
        path, = self.export(source, "jpg")
        original = path.read_bytes()

        def truncate(stage, **kwargs):
            data = stage.read_bytes()
            stage.write_bytes(data[:len(data) // 2])
            return verify_raster_output(stage, **kwargs)

        with (
            patch("src.artboard_cutter_core.raster_export.verify_raster_output", truncate),
            self.assertRaisesRegex(ExportError, "JPEG|truncated"),
        ):
            self.export(source, "jpg")
        self.assertEqual(path.read_bytes(), original)

    def test_checkerboard_passes_without_weakening_blank_checks(self):
        source = self.root / "pattern.tif"
        for fmt, size in (("pdf", 512), ("jpg", 2048)):
            with self.subTest(fmt=fmt):
                pixels = np.tile(np.array([[0, 255], [255, 0]], dtype=np.uint8), (size // 2, size // 2))
                tifffile.imwrite(source, pixels, resolution=(72, 72))
                path, = self.export(source, fmt, size=(size, size))
                if fmt == "pdf":
                    with fitz.open(path) as doc:
                        pix = doc[0].get_pixmap()
                        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape((size, size, 3))
                        np.testing.assert_array_equal(rgb[:, :, 0], pixels)
                else:
                    with Image.open(path) as jpg:
                        self.assertEqual(jpg.getextrema()[0], (0, 255))

    def test_uniform_raster_pdf_still_rejected_when_source_contains_artwork(self):
        source = self.root / "pattern.tif"
        pixels = np.tile(np.array([[0, 255], [255, 0]], dtype=np.uint8), (256, 256))
        tifffile.imwrite(source, pixels, resolution=(72, 72))
        previous, = self.export(source, "pdf", (512, 512))
        original = previous.read_bytes()

        def remove_paint(stage, **kwargs):
            with fitz.open(stage) as doc:
                for xref in doc[0].get_contents():
                    doc.update_stream(xref, b"q Q")
                doc.saveIncr()
            return verify_pdf_output(stage, **kwargs)

        with (
            patch("src.artboard_cutter_core.raster_export.verify_pdf_output", remove_paint),
            self.assertRaisesRegex(ExportError, "blank/uniform"),
        ):
            self.export(source, "pdf", (512, 512))
        self.assertEqual(previous.read_bytes(), original)

    def _layered_pdf(self, source, annotation, print_on):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            page.draw_rect(page.rect, color=None, fill=(0, 0, 1))
            oc = doc.add_ocg("Ink", on=True)
            doc.xref_set_key(oc, "Usage/Print/PrintState", "/ON" if print_on else "/OFF")
            doc.xref_set_key(oc, "Usage/View/ViewState", "/OFF" if print_on else "/ON")
            doc.xref_set_key(
                doc.pdf_catalog(), "OCProperties/D/AS",
                f"[<< /Event /Print /Category [/Print] /OCGs [{oc} 0 R] >>"
                f" << /Event /View /Category [/View] /OCGs [{oc} 0 R] >>]",
            )
            if annotation:
                mark = page.add_rect_annot((0, 0, 72, 72))
                mark.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
                mark.set_flags(fitz.PDF_ANNOT_IS_PRINT)
                mark.update()
                doc.xref_set_key(mark.xref, "OC", f"{oc} 0 R")
            else:
                page.draw_rect((0, 0, 72, 72), color=None, fill=(1, 0, 0), oc=oc)
            doc.save(source)

    def test_print_layer_state_in_preview_and_raster_outputs(self):
        source = self.root / "layers.pdf"
        for annotation in (False, True):
            for print_on in (False, True):
                with self.subTest(annotation=annotation, print_on=print_on):
                    self._layered_pdf(source, annotation, print_on)
                    expected = (255, 0, 0) if print_on else (0, 0, 255)
                    with fitz.open(source) as doc, printable_page(doc, 0) as (prepared, index):
                        page = prepared[index]
                        self.assertNotEqual(page.get_pixmap().pixel(36, 36), expected)
                        self.assertEqual(print_pixmap(page).pixel(36, 36), expected)
                    for fmt in ("pdf", "tiff", "jpg"):
                        left, right = self.export(source, fmt, panels=2)
                        for panel, color in ((left, expected), (right, (0, 0, 255))):
                            with fitz.open(panel) as doc:
                                sample = doc[0].get_pixmap().pixel(36, 36)
                                np.testing.assert_allclose(sample, color, rtol=0, atol=2 if fmt == "jpg" else 0)
