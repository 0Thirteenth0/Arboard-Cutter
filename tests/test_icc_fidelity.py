import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image, ImageCms

from src.artboard_cutter_core import raster_export
from src.artboard_cutter_core.color_management import read_output_profile
from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.pdf_io import _TiffDocument
from tests.test_lossless_16bit import _bundled_profile

PIXEL = (100, 150, 200)


class IccFidelityTests(unittest.TestCase):
    def test_partial_profile_is_rejected_even_if_its_input_transform_still_works(self):
        # The first two APP2 segments include the input transform but
        # omit part of the tables needed to use the profile for output.
        icc = _bundled_profile(fitz.csCMYK)
        partial = icc[:131038]
        dest = self.root / "printer.icc"
        for data in (partial, len(partial).to_bytes(4, "big") + partial[4:]):
            dest.write_bytes(data)
            with self.subTest(declared=int.from_bytes(data[:4], "big")), self.assertRaisesRegex(ValueError, "ICC"):
                read_output_profile(str(dest), "CMYK")
        for suffix in ("jpg", "tif"):
            path = self.root / f"source.{suffix}"
            Image.new("CMYK", (72, 72), (10, 40, 90, 20)).save(path, icc_profile=partial)
            options = ExportOptions(0, [25.4], 25.4, 0, 72, self.root / suffix, preserve_vectors=True)
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ExportError, "ICC"):
                process_file(path, options)
            self.assertFalse(list(options.output_root.glob("*.pdf")))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.srgb = self.root / "srgb.icc"
        self.swapped = self.root / "swapped.icc"
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        self.srgb.write_bytes(srgb)
        # Swap the red and blue colorant tags in a real RGB profile. A single
        # transform reverses the channels, a second restores the input. This
        # fixture works without depending on a printer's installed profiles.
        self.swapped.write_bytes(
            srgb.replace(b"rXYZ", b"_XYZ").replace(b"bXYZ", b"rXYZ").replace(b"_XYZ", b"bXYZ")
        )

    def _export(self, src, output_profile, fmt="tif", mode="Convert", page=0):
        options = ExportOptions(
            0, [20.32], 10.16, 0, 100, self.root / "out",
            page_index=page, export_fmt=fmt, icc_mode=mode, icc_profile_path=str(output_profile),
            output_name=f"{src.suffix[1:]}-{mode}-{page}",
        )
        return process_file(src, options).output_paths[0]

    def test_rendered_rgb_is_converted_once(self):
        for suffix in ("tif", "png", "jpg"):
            with self.subTest(source=suffix):
                src = self.root / f"source.{suffix}"
                Image.new("RGB", (80, 40), PIXEL).save(src, dpi=(100, 100), icc_profile=self.swapped.read_bytes())
                with Image.open(self._export(src, self.srgb)) as output:
                    actual = output.getpixel((40, 20))
                    for component, expected in zip(actual, PIXEL[::-1], strict=True):
                        self.assertAlmostEqual(component, expected, delta=2 if suffix == "jpg" else 0)
                    self.assertEqual(output.info["icc_profile"], self.srgb.read_bytes())

    def test_raw_tiff_uses_selected_page_profile(self):
        src = self.root / "source.tif"
        pixels = np.full((40, 80, 3), PIXEL, dtype=np.uint8)
        with tifffile.TiffWriter(src) as writer:
            for profile in (self.srgb, self.swapped):
                writer.write(pixels, photometric="rgb", resolution=(100, 100), iccprofile=profile.read_bytes())
        with (
            patch("src.artboard_cutter_core.export.open_pdf_robust", side_effect=_TiffDocument),
            Image.open(self._export(src, self.srgb, page=1)) as output,
        ):
            self.assertEqual(output.getpixel((40, 20)), PIXEL[::-1])

    def test_pdf_image_and_output_intent_share_the_chosen_profile(self):
        src = self.root / "source.png"
        Image.new("RGB", (80, 40), PIXEL).save(src, dpi=(100, 100))
        for mode in ("Convert", "Embed only"):
            with self.subTest(mode=mode), fitz.open(self._export(src, self.swapped, "pdf", mode)) as pdf:
                page = pdf[0]
                image_xref = page.get_images(full=True)[0][0]
                intents = pdf.xref_get_key(pdf.pdf_catalog(), "OutputIntents")[1]
                intent_xref = int(intents.strip("[] ").split()[0])
                profile_ref = pdf.xref_get_key(intent_xref, "DestOutputProfile")[1]
                profile_xref = int(profile_ref.split()[0])
                self.assertEqual(pdf.xref_stream(profile_xref), self.swapped.read_bytes())
                self.assertEqual(
                    pdf.xref_get_key(image_xref, "ColorSpace"),
                    ("array", f"[/ICCBased {profile_ref}]"),
                )
                samples = fitz.Pixmap(pdf, image_xref).pixel(40, 20)
                self.assertEqual(samples, PIXEL[::-1] if mode == "Convert" else PIXEL)
                rendered = page.get_pixmap(colorspace=fitz.csRGB)
                self.assertEqual(rendered.pixel(10, 10), PIXEL if mode == "Convert" else PIXEL[::-1])

    def test_wrong_or_missing_pdf_profiles_prevent_publication(self):
        src = self.root / "source.png"
        Image.new("RGB", (80, 40), PIXEL).save(src)
        embed = raster_export._embed_pdf_profile

        for fault in ("image", "intent", "profile"):
            with self.subTest(fault=fault):
                def defective_writer(doc, image_xref, profile_bytes, name, components, fault=fault):
                    if fault == "profile":
                        profile_bytes = self.srgb.read_bytes()
                    embed(doc, image_xref, profile_bytes, name, components)
                    if fault == "image":
                        doc.xref_set_key(image_xref, "ColorSpace", "/DeviceRGB")
                    if fault == "intent":
                        doc.xref_set_key(doc.pdf_catalog(), "OutputIntents", "null")

                with (
                    patch.object(raster_export, "_embed_pdf_profile", side_effect=defective_writer),
                    self.assertRaisesRegex(ExportError, "ICC"),
                ):
                    self._export(src, self.swapped, "pdf")
                self.assertEqual(list((self.root / "out").iterdir()), [])
