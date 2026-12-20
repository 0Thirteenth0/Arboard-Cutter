"""The physical, unscaled sheet includes bleed. The finished PDF panel excludes it."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
import tifffile

from artboard_cutter import export_artboard_crops_from_scaled_pdf_bytes
from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import mm_to_pt, pt_to_mm
from src.artboard_cutter_core.verification import verify_pdf_output
from tests.helpers import make_color_stripe_pdf


class FinishedTrimTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pdf = self.root / "proof.pdf"
        self.tif = self.root / "proof.tif"
        make_color_stripe_pdf(self.pdf, 110, 40)
        data = np.full((80, 220, 3), 43210, dtype=np.uint16)
        data[:, ::2, 2] = 31415
        tifffile.imwrite(self.tif, data, photometric="rgb", resolution=(100, 100))
        self.options = ExportOptions(5, [30, 40, 30], 30, 8, 127, self.root / "out", overwrite=True)
        self.writers = (
            ("vector_export", self.pdf, True),
            ("raster_export", self.pdf, False),
            ("lossless_tiff_pdf", self.tif, True),
        )

    def assert_box(self, box, coordinates):
        for p, mm in zip(box, coordinates, strict=True):
            self.assertAlmostEqual(pt_to_mm(p), mm, places=4)

    def test_every_writer_keeps_join_material_but_moves_marks_outside_finished_panels(self):
        for writer, source, preserve in self.writers:
            for mode, sheets, trims in (
                ("shared", (39, 48, 39), ((5, 39), (0, 48), (0, 34))),
                ("left", (35, 48, 43), ((5, 35), (0, 48), (0, 38))),
            ):
                with self.subTest(writer=writer, mode=mode):
                    opts = replace(self.options, overlap_mode=mode, preserve_vectors=preserve)
                    plain = process_file(source, opts).output_paths
                    marked = process_file(source, replace(
                        opts, output_root=self.root / "marks", overlap_marks=True, overlap_mark_opacity=100,
                    )).output_paths
                    for a, b, width, (left, right) in zip(plain, marked, sheets, trims, strict=True):
                        with fitz.open(a) as unmarked, fitz.open(b) as printed:
                            for page in (unmarked[0], printed[0]):
                                for box in (page.mediabox, page.cropbox, page.bleedbox):
                                    self.assert_box(box, (0, 0, width, 40))
                                self.assert_box(page.trimbox, (left, 5, right, 35))
                            clip = printed[0].trimbox
                            self.assertEqual(
                                printed[0].get_pixmap(dpi=254, clip=clip).samples,
                                unmarked[0].get_pixmap(dpi=254, clip=clip).samples,
                            )

    def test_single_panel_and_width_fit_use_actual_sheet_height(self):
        for source in (self.pdf, self.tif):
            options = replace(
                self.options, widths_mm=[210], height_mm=30, preserve_vectors=True, vector_fit_mode="width",
            )
            path, = process_file(source, options).output_paths
            with self.subTest(source=source), fitz.open(path) as doc:
                self.assert_box(doc[0].mediabox, (0, 0, 220, 80))
                self.assert_box(doc[0].trimbox, (5, 5, 215, 75))

    def test_command_line_panels_have_bleed_on_all_four_edges(self):
        export_artboard_crops_from_scaled_pdf_bytes(
            self.pdf.read_bytes(), [30, 70], 30, 5, "cli", self.root, log=False, draw_edges=False, dpi=127,
        )
        for name, w in (("cli_1.pdf", 40), ("cli_2.pdf", 80)):
            with self.subTest(name=name), fitz.open(self.root / name) as doc:
                self.assert_box(doc[0].bleedbox, (0, 0, w, 40))
                self.assert_box(doc[0].trimbox, (5, 5, w - 5, 35))

    def test_tall_sheet_verifies_in_pdf_coordinates_but_rejects_a_shifted_trim(self):
        for source, height, bleed in ((self.tif, 25000, 10), (self.pdf, 50000, 4)):
            with self.subTest(source=source):
                options = replace(
                    self.options, widths_mm=[1000], height_mm=height, bleed_mm=bleed,
                    overlap_mm=0, preserve_vectors=True,
                )
                path, = process_file(source, options).output_paths
                size = mm_to_pt(1000 + 2 * bleed), mm_to_pt(height + 2 * bleed)
                inset = mm_to_pt(bleed)
                trim = inset, inset, size[0] - inset, size[1] - inset
                with fitz.open(path) as doc:
                    page = doc[0]
                    raw = doc.xref_get_key(page.xref, "TrimBox")[1]
                    self.assertAlmostEqual(float(raw.strip("[]").split()[1]), inset, places=4)
                    doc.xref_set_key(page.xref, "TrimBox", f"[{inset} {inset + .05} {trim[2]} {trim[3]}]")
                    doc.saveIncr()
                with self.assertRaisesRegex(RuntimeError, "TrimBox"):
                    verify_pdf_output(path, expected_size_pt=size, expected_trim_pt=trim)

    def test_staged_wrong_trim_cannot_overwrite_a_good_panel_set(self):
        def remove_trim(path, **kwargs):
            with fitz.open(path) as doc:
                page = doc[0]
                page.set_trimbox(page.mediabox)
                doc.saveIncr()
            return verify_pdf_output(path, **kwargs)

        for writer, source, preserve in self.writers:
            opts = replace(self.options, preserve_vectors=preserve)
            paths = process_file(source, opts).output_paths
            saved = [p.read_bytes() for p in paths]
            with self.subTest(writer=writer), patch(
                f"src.artboard_cutter_core.{writer}.verify_pdf_output", side_effect=remove_trim,
            ):
                with self.assertRaisesRegex(ExportError, "TrimBox"):
                    process_file(source, replace(opts, overlap_marks=True))
                self.assertEqual([p.read_bytes() for p in paths], saved)
