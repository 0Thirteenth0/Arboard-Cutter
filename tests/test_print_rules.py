"""PDF print events may turn on layers that were hidden in the default view."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.vector_export import print_pixmap, printable_page


class PrintRuleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "layers.pdf"

    def make_layers(self, *, annotation=False, all_layers=False, category="Print"):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            page.draw_rect(page.rect, color=None, fill=(0, 0, 1))
            left, right = (doc.add_ocg("Ink", on=False) for _ in range(2))
            for layer in (left, right):
                doc.xref_set_key(layer, "Usage/Print/PrintState", "/ON")
                doc.xref_set_key(layer, "Usage/View/ViewState", "/OFF")
            groups = "" if all_layers else f"/OCGs [{left} 0 R]"
            doc.xref_set_key(
                doc.pdf_catalog(), "OCProperties/D/AS",
                f"[<< /Event /View /Category [/View] /OCGs [{right} 0 R] >>"
                f" << /Event /Print /Category [/{category}] {groups} >>]",
            )
            if annotation:
                mark = page.add_rect_annot((0, 0, 72, 72))
                mark.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
                mark.set_flags(fitz.PDF_ANNOT_IS_PRINT | fitz.PDF_ANNOT_IS_NO_VIEW)
                mark.update()
                doc.xref_set_key(mark.xref, "OC", f"{left} 0 R")
            else:
                page.draw_rect((0, 0, 72, 72), color=None, fill=(1, 0, 0), oc=left)
            page.draw_rect((72, 0, 144, 72), color=None, fill=(0, 1, 0), oc=right)
            doc.save(self.source)

    def test_print_rule_uses_object_identity_and_restores_layer_visibility(self):
        for annotation in (False, True):
            for all_layers in (False, True):
                with self.subTest(annotation=annotation, all_layers=all_layers):
                    self.make_layers(annotation=annotation, all_layers=all_layers)
                    right = (0, 255, 0) if all_layers else (0, 0, 255)
                    with fitz.open(self.source) as doc, printable_page(doc, 0) as (prepared, index):
                        page = prepared[index]
                        before = prepared.get_layer()
                        pix = print_pixmap(page)
                        self.assertEqual(pix.pixel(36, 36), (255, 0, 0))
                        self.assertEqual(pix.pixel(108, 36), right)
                        self.assertEqual(prepared.get_layer(), before)
                        self.assertEqual(page.get_pixmap().pixel(36, 36), (0, 0, 255))
                    options = ExportOptions(0, [50.8], 25.4, 0, 72, self.root, overwrite=True)
                    result = process_file(self.source, options)
                    with fitz.open(result.output_paths[0]) as panel:
                        rendered = panel[0].get_pixmap()
                        self.assertEqual(rendered.pixel(36, 36), (255, 0, 0))
                        self.assertEqual(rendered.pixel(108, 36), right)

    def test_failed_render_does_not_change_default_visibility(self):
        self.make_layers()
        with fitz.open("pdf", self.source.read_bytes()) as doc:
            page = doc[0]
            pdf = fitz.mupdf.PdfDocument(doc.this)
            with (
                patch.object(fitz.mupdf, "pdf_run_page_with_usage", side_effect=RuntimeError("render error")),
                self.assertRaisesRegex(RuntimeError, "render error"),
            ):
                print_pixmap(page)
            self.assertFalse(fitz.mupdf.pdf_layer_is_enabled(pdf, 0))

    def test_unsupported_print_rule_is_reported_before_flattening(self):
        self.make_layers(category="User")
        with fitz.open(self.source) as doc, self.assertRaisesRegex(ValueError, "print layer"):
            print_pixmap(doc[0])
