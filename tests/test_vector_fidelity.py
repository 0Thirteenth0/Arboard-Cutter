import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.units import pt_to_mm


def _render(path, index=0):
    with fitz.open(path) as doc:
        pix = doc[index].get_pixmap(alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)


def _export(source, widths_pt, height_pt, *, index=0, fit="stretch"):
    options = ExportOptions(
        bleed_mm=0,
        widths_mm=[pt_to_mm(w) for w in widths_pt],
        height_mm=pt_to_mm(height_pt),
        overlap_mm=0,
        dpi=72,
        output_root=source.parent / "out",
        page_index=index,
        preserve_vectors=True,
        vector_fit_mode=fit,
    )
    return process_file(source, options).output_paths


class VectorFidelityTests(unittest.TestCase):
    def test_rotated_cropped_source_matches_reassembled_vector_panels(self):
        for rotation in (0, 90, 180, 270):
            for fit in ("stretch", "width", "height"):
                with self.subTest(rotation=rotation, fit=fit), tempfile.TemporaryDirectory() as td:
                    source = Path(td) / "rotated.pdf"
                    with fitz.open() as doc:
                        page = doc.new_page(width=300, height=200)
                        page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
                        crop = fitz.Rect(60, 55, 260, 175)
                        page.draw_rect(crop, color=None, fill=(0, 1, 0))
                        page.draw_rect((80, 70, 139, 140), color=None, fill=(0, 0, 1))
                        page.draw_rect((175, 111, 245, 141), color=None, fill=(0, 0, 0))
                        page.set_cropbox(crop)
                        page.set_rotation(rotation)
                        doc.xref_set_key(page.xref, "UserUnit", "2")
                        doc.save(source)

                    expected = _render(source)
                    height, width = expected.shape[:2]
                    paths = _export(source, [width // 2] * 2, height, fit=fit)
                    actual = np.concatenate([_render(path) for path in paths], axis=1)
                    np.testing.assert_array_equal(actual, expected)
                    for path in paths:
                        with fitz.open(path) as panel:
                            self.assertEqual(panel[0].get_images(), [])

    def test_base_state_off_keeps_unlisted_group_hidden(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "base-off.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=200, height=100)
                visible = doc.add_ocg("Artwork", on=True)
                hidden = doc.add_ocg("Guides", on=False)
                page.draw_rect((0, 0, 100, 100), color=None, fill=(1, 0, 0), oc=visible)
                page.draw_rect((100, 0, 200, 100), color=None, fill=(0, 0, 1), oc=hidden)
                doc.xref_set_key(
                    doc.pdf_catalog(),
                    "OCProperties",
                    f"<< /OCGs [{visible} 0 R {hidden} 0 R] /D << /BaseState /OFF /ON [{visible} 0 R] >> >>",
                )
                doc.save(source)

            expected = _render(source)
            self.assertTrue(np.all(expected[:, 100:] == 255))
            (output,) = _export(source, [200], 100)
            np.testing.assert_array_equal(_render(output), expected)

    def test_same_name_on_other_page_does_not_override_hidden_group(self):
        for fit, rotation in (("stretch", 0), ("stretch", 90), ("width", 0), ("width", 90)):
            with self.subTest(fit=fit, rotation=rotation), tempfile.TemporaryDirectory() as td:
                source = Path(td) / "duplicate.pdf"
                with fitz.open() as doc:
                    first = doc.new_page(width=200, height=100)
                    visible = doc.add_ocg("Label", on=True)
                    first.draw_rect(first.rect, color=None, fill=(1, 0, 0), oc=visible)
                    second = doc.new_page(width=200, height=100)
                    hidden = doc.add_ocg("Label", on=False)
                    second.draw_rect((0, 0, 100, 100), color=None, fill=(1, 0, 0))
                    second.draw_rect((100, 0, 200, 100), color=None, fill=(0, 0, 1), oc=hidden)
                    second.set_rotation(rotation)
                    doc.save(source)

                expected = _render(source, 1)
                self.assertTrue(np.all(expected[-1, -1] == 255))
                height, width = expected.shape[:2]
                (output,) = _export(source, [width], height, index=1, fit=fit)
                np.testing.assert_array_equal(_render(output), expected)

    def test_hidden_marks_do_not_trigger_blank_panel_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "marks.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=200, height=100)
                hidden = doc.add_ocg("Marks", on=False)
                page.draw_rect((0, 0, 50, 100), color=None, fill=(1, 0, 0))
                page.draw_rect((110, 10, 125, 20), color=None, fill=(0, 0, 1), oc=hidden)
                doc.save(source)
            paths = _export(source, [100, 100], 100)
            self.assertTrue(np.all(_render(paths[1]) == 255))
