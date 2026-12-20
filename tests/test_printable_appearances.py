"""Preview and print exports must agree on printable appearances, including form fields."""

import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pymupdf as fitz
from PIL import Image

import artboard_cutter_gui_advanced as gui
from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import pt_to_mm
from tests.test_transparency_rendering import _PDFTOPPM, _render_poppler


def _render(path, index=0):
    with fitz.open(path) as doc:
        pix = doc[index].get_pixmap(alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)


def _square(page, rect, color, flags=fitz.PDF_ANNOT_IS_PRINT):
    annotation = page.add_rect_annot(rect)
    annotation.set_colors(stroke=color, fill=color)
    annotation.set_flags(flags)
    annotation.update()
    return annotation.xref


class PrintableAppearanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "art.pdf"
        self.out = self.root / "out"

    def _export(self, *, index=0, panels=1, fit="stretch"):
        with fitz.open(self.source) as doc:
            rect = doc[index].rect
        options = ExportOptions(
            0, [pt_to_mm(rect.width / panels)] * panels, pt_to_mm(rect.height), 0, 72, self.out,
            preserve_vectors=True, vector_fit_mode=fit, page_index=index, overwrite=True,
        )
        return process_file(self.source, options).output_paths

    def test_printable_rectangle_survives_rotation_and_split_without_modifying_source(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                with fitz.open() as doc:
                    page = doc.new_page(width=144, height=144)
                    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
                    _square(page, (36, 36, 108, 108), (1, 0, 0))
                    page.set_rotation(rotation)
                    doc.save(self.source)
                original = self.source.read_bytes()
                expected = _render(self.source)
                self.assertEqual(tuple(expected[72, 72]), (255, 0, 0))
                for fit in ("stretch", "width", "height"):
                    paths = self._export(panels=2, fit=fit)
                    actual = np.concatenate([_render(path) for path in paths], axis=1)
                    np.testing.assert_array_equal(actual, expected)
                self.assertEqual(self.source.read_bytes(), original)

    def test_print_flag_controls_inclusion_independently_of_screen_visibility(self):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=144)
            _square(page, (4, 4, 40, 40), (1, 0, 0), flags=0)
            _square(page, (52, 4, 88, 40), (0, 1, 0), flags=4 | fitz.PDF_ANNOT_IS_HIDDEN)
            _square(page, (100, 4, 136, 40), (0, 0, 1), flags=4 | fitz.PDF_ANNOT_IS_NO_VIEW)
            doc.save(self.source)
        (panel,) = self._export()
        pixels = _render(panel)
        self.assertEqual(tuple(pixels[20, 20]), (255, 255, 255))
        self.assertEqual(tuple(pixels[20, 72]), (255, 255, 255))
        self.assertEqual(tuple(pixels[20, 120]), (0, 0, 255))

    def test_no_rotate_keeps_page_space_appearance_upright_about_its_top_left(self):
        # The square's stored appearance uses page coordinates, not a local
        # origin. Rotate the anchor, while retaining the original 40 x 20 fill.
        for angle, x, y in ((0, 50, 66), (90, 136, 50), (180, 152, 136), (270, 66, 152)):
            with fitz.open() as doc:
                page = doc.new_page(width=200, height=200)
                mark = _square(page, (50, 66, 90, 86), (1, 0, 0))
                doc.xref_set_key(mark, "F", str(fitz.PDF_ANNOT_IS_PRINT | fitz.PDF_ANNOT_IS_NO_ROTATE))
                page.set_rotation(angle)
                doc.save(self.source)
            saved = self.source.read_bytes()
            expected = np.zeros((200, 200), dtype=bool)
            expected[y:y + 20, x:x + 40] = True
            for preserve in (True, False):
                with self.subTest(rotation=angle, lossless=preserve):
                    options = ExportOptions(
                        0, [pt_to_mm(200)], pt_to_mm(200), 0, 72, self.out,
                        preserve_vectors=preserve, overwrite=True,
                    )
                    output, = process_file(self.source, options).output_paths
                    # Compare the solid interior independently of edge antialiasing.
                    np.testing.assert_array_equal(np.all(_render(output) == (255, 0, 0), axis=2), expected)
                    if _PDFTOPPM:
                        pixels = _render_poppler(output)
                        self.assertEqual(tuple(pixels[y + 10, x + 35]), (255, 0, 0))
                        self.assertEqual(tuple(pixels[y + 25, x + 10]), (255, 255, 255))
                    self.assertEqual(self.source.read_bytes(), saved)

    def test_screen_only_comment_does_not_make_uniform_panel_fail_verification(self):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=144)
            _square(page, (36, 36, 108, 108), (1, 0, 0), flags=0)
            doc.save(self.source)
        for fit in ("stretch", "width", "height"):
            (panel,) = self._export(fit=fit)
            self.assertTrue(np.all(_render(panel) == 255))

    def _mixed_annotations(self):
        with fitz.open() as doc:
            doc.new_page()
            page = doc.new_page(width=240, height=168)
            _square(page, (20, 22, 76, 146), (1, 0, 0), flags=0)
            _square(page, (92, 22, 148, 146), (0, 1, 0), flags=4 | fitz.PDF_ANNOT_IS_NO_VIEW)
            _square(page, (164, 22, 220, 146), (0, 0, 1))
            page.set_cropbox((12, 12, 228, 156))
            page.set_rotation(90)
            doc.save(self.source)

    def test_preview_uses_print_visibility_on_selected_rotated_cropped_page(self):
        self._mixed_annotations()
        app = SimpleNamespace(_active_iid="selected", _export_events=queue.Queue())
        gui.App._load_preview_image(app, self.source, page_index=1)
        event, request, image, error = app._export_events.get(timeout=10)
        self.assertEqual(event, "preview_ready")
        self.assertEqual(request, app._preview_request)
        self.assertIsNone(error)
        self.assertEqual(image.width * 3, image.height * 2)
        samples = [image.getpixel((image.width // 2, image.height * i // 6)) for i in (1, 3, 5)]
        self.assertEqual(samples, [(255, 255, 255), (0, 255, 0), (0, 0, 255)])

    def test_raster_formats_use_same_print_visibility_as_lossless(self):
        self._mixed_annotations()
        original = self.source.read_bytes()
        (lossless,) = self._export(index=1)
        expected = _render(lossless)
        for fmt in ("pdf", "tif", "jpg"):
            with self.subTest(fmt=fmt):
                options = ExportOptions(
                    0, [pt_to_mm(144)], pt_to_mm(216), 0, 72, self.out / fmt,
                    export_fmt=fmt, page_index=1,
                )
                (panel,) = process_file(self.source, options).output_paths
                if fmt == "pdf":
                    actual = _render(panel)
                else:
                    with Image.open(panel) as image:
                        actual = np.asarray(image)
                self.assertEqual(actual.shape, expected.shape)
                np.testing.assert_allclose(actual[36::72, 72], expected[36::72, 72], atol=3)
        self.assertEqual(self.source.read_bytes(), original)

    def test_rotation_layer_visibility_text_and_selected_checkbox_remain_vector(self):
        with fitz.open() as doc:
            doc.new_page()
            page = doc.new_page(width=220, height=175)
            hidden = doc.add_ocg("Guides", on=False)
            mark = _square(page, (20, 20, 80, 80), (1, 0, 0))
            doc.xref_set_key(mark, "OC", f"{hidden} 0 R")
            note = page.add_text_annot((120, 36), "note")
            note.set_flags(fitz.PDF_ANNOT_IS_PRINT | fitz.PDF_ANNOT_IS_NO_ROTATE)
            text = fitz.Widget()
            text.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            text.field_name = "client"
            text.field_value = "Print me"
            text.rect = fitz.Rect(16, 88, 130, 120)
            text.text_fontsize = 12
            field = page.add_widget(text)
            # This widget inherits its type and value from a parent field.
            # The stored appearance carries the printable font resources.
            parent = doc.get_new_xref()
            doc.update_object(parent, f"<< /FT /Tx /T (client) /V (Print me) /Kids [{field.xref} 0 R] >>")
            for key in ("FT", "T", "V"):
                doc.xref_set_key(field.xref, key, "null")
            doc.xref_set_key(field.xref, "Parent", f"{parent} 0 R")
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm/Fields", f"[{parent} 0 R]")
            box = fitz.Widget()
            box.field_type = fitz.PDF_WIDGET_TYPE_CHECKBOX
            box.field_name = "checked"
            box.field_value = True
            box.rect = fitz.Rect(140, 90, 166, 116)
            page.add_widget(box)
            page.set_cropbox((10, 10, 210, 150))
            page.set_rotation(90)
            doc.save(self.source)
        expected = _render(self.source, index=1)
        self.assertFalse(np.any(np.all(expected == (255, 0, 0), axis=2)))
        (panel,) = self._export(index=1)
        np.testing.assert_array_equal(_render(panel), expected)
        with fitz.open(panel) as doc:
            self.assertIn("Print me", doc[0].get_text())
            self.assertFalse(doc[0].annot_xrefs())
            self.assertFalse(doc[0].get_images())
            self.assertTrue(doc.get_ocgs())

    def test_interactive_link_excluded_and_unsupported_printed_link_rejected(self):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=144)
            page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(5, 5, 20, 20), "uri": "https://example.com"})
            mark = _square(page, (36, 36, 108, 108), (1, 0, 0))
            doc.save(self.source)
            (panel,) = self._export()
            with fitz.open(panel) as result:
                self.assertFalse(result[0].get_links())
            doc.xref_set_key(mark, "Subtype", "/Link")
            doc.save(self.source)
        previous = panel.read_bytes()
        with self.assertRaisesRegex(ExportError, "custom print appearance"):
            self._export()
        self.assertEqual(panel.read_bytes(), previous)

    def _link(self, appearance, *, direct, flags=4):
        with fitz.open() as doc:
            page = doc.new_page(width=216, height=144)
            if appearance == "custom":
                mark = _square(page, (42, 42, 174, 102), (1, 0, 0))
                normal = doc.xref_get_key(mark, "AP/N")[1]
                appearance = f"/AP << /N {normal} >>"
            link = (
                f"<< /Type /Annot /Subtype /Link /Rect [42 42 174 102] /F {flags} "
                f"/C [1 0 0] /A << /S /URI /URI (https://example.com) >> {appearance} >>"
            )
            if not direct:
                xref = doc.get_new_xref()
                doc.update_object(xref, link)
                link = f"{xref} 0 R"
            doc.xref_set_key(page.xref, "Annots", f"[{link}]")
            doc.save(self.source)

    def test_printable_borders_and_inline_link_appearances_must_be_flattened(self):
        for direct in (True, False):
            for appearance in ("/Border [0 0 8]", "/BS << /W 8 >> /Border [0 0 0]", "custom"):
                with self.subTest(direct=direct, appearance=appearance):
                    self._link(appearance, direct=direct)
                    with self.assertRaisesRegex(ExportError, r"(?i)printable.*flatten.*link"):
                        self._export()
                    self.assertFalse((self.out / "art_1.pdf").exists())

    def test_zero_width_or_hidden_link_borders_need_no_flattening(self):
        for appearance, flags in (
            ("/Border [0 0 0]", 4),
            ("/BS << /W 0 >> /Border [0 0 8]", 4),
            ("/Border [0 0 8]", 0),
            ("/Border [0 0 8]", 4 | fitz.PDF_ANNOT_IS_HIDDEN),
        ):
            with self.subTest(appearance=appearance, flags=flags):
                self._link(appearance, direct=True, flags=flags)
                (panel,) = self._export()
                self.assertTrue(np.all(_render(panel) == 255))

    def test_dynamic_form_does_not_export_stale_appearance(self):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=144)
            widget = fitz.Widget()
            widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            widget.field_name = "value"
            widget.field_value = "old"
            widget.rect = fitz.Rect(10, 10, 120, 40)
            field = page.add_widget(widget)
            doc.xref_set_key(field.xref, "V", "(new)")
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm/NeedAppearances", "true")
            doc.save(self.source)
        with self.assertRaisesRegex(ExportError, r"(?i)printable.*flatten"):
            self._export()
        self.assertFalse(list(self.out.iterdir()))

    def test_missing_printable_appearance_fails_before_replacing_existing_output(self):
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=144)
            mark = _square(page, (36, 36, 108, 108), (1, 0, 0))
            doc.xref_set_key(mark, "AP", "null")
            doc.save(self.source)
        self.out.mkdir()
        existing = self.out / "art_1.pdf"
        existing.write_bytes(b"prior output")
        with self.assertRaisesRegex(ExportError, r"(?i)printable.*flatten"):
            self._export()
        self.assertEqual(existing.read_bytes(), b"prior output")
        self.assertEqual(list(self.out.iterdir()), [existing])
