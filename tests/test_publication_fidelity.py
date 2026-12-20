import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageCms

import artboard_cutter as cli
from src.artboard_cutter_core.errors import ExportCancelled, ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.output_io import FileRevision, OutputConflictError
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.verification import (
    verify_pdf_output,
    verify_raster_output,
)
from tests.helpers import make_grid_pdf


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "poster.png"
        self.out = self.root / "out"
        self.out.mkdir()

    def test_distinct_native_colors_can_clip_to_identical_display_colors(self):
        # Double the colorant matrix so both reds clip to full intensity in
        # display RGB. Avoid depending on any installed wide-gamut profile.
        profile = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
        for name in (b"rXYZ", b"gXYZ", b"bXYZ"):
            tag = profile.index(name)
            start = int.from_bytes(profile[tag + 4:tag + 8], "big")
            for i in range(start + 8, start + 20, 4):
                value = int.from_bytes(profile[i:i + 4], "big", signed=True)
                profile[i:i + 4] = (2 * value).to_bytes(4, "big", signed=True)
        icc = self.root / "wide.icc"
        icc.write_bytes(profile)
        image = Image.new("RGB", (144, 72), (240, 0, 0))
        image.paste((255, 0, 0), (72, 0, 144, 72))
        image.save(self.src, icc_profile=bytes(profile))
        options = ExportOptions(
            0, [50.8], 25.4, 0, 72, self.out, icc_mode="Embed only", icc_profile_path=str(icc),
        )
        path, = process_file(self.src, options).output_paths
        with fitz.open(path) as pdf:
            self.assertTrue(pdf[0].get_pixmap().is_unicolor)
            xref = pdf[0].get_images()[0][0]
            self.assertEqual(pdf.xref_stream(xref), image.tobytes())
            profile_ref = pdf.xref_get_key(xref, "ColorSpace")[1].split()[1]
            self.assertEqual(pdf.xref_stream(int(profile_ref)), bytes(profile))

    def test_bad_raster_image_or_paint_cannot_replace_previous_panel(self):
        existing = self.out / "poster_1.pdf"
        existing.write_bytes(b"prior")
        for fault in ("move", "shrink", "erase", "clip", "recolor"):
            image = Image.new("RGB", (144, 72), "red")
            if fault not in ("erase", "recolor"):
                image.paste("blue", (72, 0, 144, 72))
            image.save(self.src)

            def damage(stage, fault=fault, **kwargs):
                with fitz.open(stage) as doc:
                    page = doc[0]
                    if fault == "recolor":
                        xref = page.get_images()[0][0]
                        doc.update_stream(xref, b"\xff" * (144 * 72 * 3))
                    else:
                        commands = page.read_contents()
                        changed = {
                            "move": b"1 0 0 1 9 0 cm " + commands,
                            "shrink": b"0.5 0 0 1 0 0 cm " + commands,
                            "erase": b"",
                            "clip": b"0 0 72 72 re W n " + commands,
                        }[fault]
                        self.assertNotEqual(commands, changed)
                        doc.update_stream(page.get_contents()[0], changed)
                    doc.saveIncr()
                return verify_pdf_output(stage, **kwargs)

            with (
                self.subTest(fault=fault),
                patch("src.artboard_cutter_core.raster_export.verify_pdf_output", damage),
                self.assertRaisesRegex(ExportError, "verification failed"),
            ):
                process_file(self.src, ExportOptions(0, [50.8], 25.4, 0, 72, self.out, overwrite=True))
            self.assertEqual(existing.read_bytes(), b"prior")

    def test_an_earlier_verified_stage_cannot_be_replaced_while_rendering_later_panels(self):
        source = self.root / "layout.pdf"
        make_grid_pdf(source, 100, 50)
        first, second, extra = (self.out / f"layout_{i}.tif" for i in range(1, 4))
        for path in (first, second, extra):
            path.write_bytes(path.name.encode())
        messages = []

        def alter_stage(message):
            if message.startswith("[VERIFY]"):
                messages.append(message)
                if len(messages) == 1:
                    stage, = self.out.glob("*.tmp.tif")
                    stage.write_bytes(b"modified after verification")

        options = ExportOptions(
            2, [50, 50], 50, 3, 72, self.out, export_fmt="tif", overwrite=True, cleanup_stale=True,
        )
        with self.assertRaisesRegex(ExportError, "Staged output changed"):
            process_file(source, options, log_cb=alter_stage)
        self.assertTrue(messages)
        self.assertEqual(set(self.out.iterdir()), {first, second, extra})
        for path in (first, second, extra):
            self.assertEqual(path.read_bytes(), path.name.encode())

    def test_each_writer_rejects_same_size_edits_to_the_last_verified_stage(self):
        source = self.root / "poster.pdf"
        make_grid_pdf(source, 100, 50)
        Image.new("RGB", (144, 72), "red").save(self.src)
        for module, fmt, fit in (
            ("raster_export", "jpg", "stretch"),
            ("raster_export", "tif", "stretch"),
            ("raster_export", "pdf", "stretch"),
            ("vector_export", "pdf", "stretch"),
            ("vector_export", "pdf", "width"),
            ("lossless_tiff_pdf", "pdf", "stretch"),
            ("artboard_cutter", "pdf", "stretch"),
        ):
            cli_case = module == "artboard_cutter"
            dest = self.out / (module + "-" + fmt + "-" + fit)
            dest.mkdir()
            target = dest / f"poster_1.{fmt}"
            target.write_bytes(b"prior")
            verify = verify_pdf_output if fmt == "pdf" else verify_raster_output
            owner = module if cli_case else "src.artboard_cutter_core." + module

            def change_bytes(path, verify=verify, **kwargs):
                result = verify(path, **kwargs)
                info = path.stat()
                with path.open("r+b") as handle:
                    handle.write(b"broken")
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
                return result

            with self.subTest(module=module, fmt=fmt, fit=fit):
                with (
                    patch(f"{owner}.{verify.__name__}", side_effect=change_bytes),
                    self.assertRaisesRegex(OutputConflictError if cli_case else ExportError, "Staged output changed"),
                ):
                    if cli_case:
                        cli.export_artboard_crops_from_scaled_pdf_bytes(
                            source.read_bytes(), [100], 50, 0, "poster", dest,
                            log=False, draw_edges=False, dpi=72, overwrite=True,
                        )
                    else:
                        options = ExportOptions(
                            0, [100], 50, 0, 72, dest, overwrite=True, export_fmt=fmt,
                            preserve_vectors=module != "raster_export", vector_fit_mode=fit,
                        )
                        process_file(self.src if module == "lossless_tiff_pdf" else source, options)
                self.assertEqual(list(dest.iterdir()), [target])
                self.assertEqual(target.read_bytes(), b"prior")

    def test_cancel_during_stage_fingerprint_leaves_every_destination_alone(self):
        image = Image.new("RGB", (144, 72), "red")
        image.paste("blue", (0, 0, 144, 36))
        image.save(self.src)
        pdf_path = self.root / "poster.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            page.insert_image(page.rect, filename=str(self.src))
            doc.save(pdf_path)
        old = self.out / "poster_1.pdf"
        old.write_bytes(b"prior")
        read = FileRevision.read
        for source, lossless in ((self.src, False), (self.src, True), (pdf_path, True)):
            cancelled = threading.Event()

            def cancel_on_stage(path, cancelled=cancelled, **kwargs):
                if path.name.endswith(".tmp.pdf") and kwargs.get("fingerprint"):
                    cancelled.set()
                return read(path, **kwargs)

            options = ExportOptions(
                0, [25.4, 25.4], 25.4, 0, 72, self.out, preserve_vectors=lossless,
                overwrite=True, cancel_check=cancelled.is_set,
            )
            with (
                self.subTest(source=source, lossless=lossless),
                patch.object(FileRevision, "read", side_effect=cancel_on_stage),
                self.assertRaises(ExportCancelled),
            ):
                process_file(source, options)
            self.assertTrue(cancelled.is_set())
            self.assertEqual(list(self.out.iterdir()), [old])
            self.assertEqual(old.read_bytes(), b"prior")

    def test_jpeg_preflight_warns_when_detail_exceeds_typical_compression(self):
        data = np.random.default_rng(5412).integers(0, 256, (480, 640, 3), dtype=np.uint8)
        Image.fromarray(data).save(self.src)
        widths, height = [640 * 25.4 / 150], 480 * 25.4 / 150
        options = ExportOptions(0, widths, height, 0, 150, self.out, export_fmt="jpg")
        path, = process_file(self.src, options).output_paths
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=512 * 1024)):
            estimate = estimate_export_job(
                widths_mm=widths, height_mm=height, bleed_mm=0, overlap_mm=0, overlap_mode="shared",
                dpi=150, color_mode="RGB", export_format="jpg", preserve_vectors=False, output_root=self.out,
            )
        self.assertGreater(path.stat().st_size, estimate.free_disk_bytes)
        self.assertGreaterEqual(estimate.estimated_disk_bytes, path.stat().st_size)
        self.assertTrue(any("disk space" in w for w in estimate.warnings))
