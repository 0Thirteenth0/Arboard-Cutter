import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz

from src.artboard_cutter_core.errors import ExportError
from src.artboard_cutter_core.export import ExportOptions, process_file
from tests.test_vector_fidelity import _export, _render


class VectorBlankDetectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_tall_solid_panels_exclude_neighboring_color_on_fractional_probe_grid(self):
        for fit in ("stretch", "width", "height"):
            with self.subTest(fit=fit):
                source = self.root / f"seam-{fit}.pdf"
                with fitz.open() as doc:
                    page = doc.new_page(width=144, height=216)
                    page.draw_rect((0, 0, 72, 216), color=None, fill=(1, 0, 0))
                    page.draw_rect((72, 0, 144, 216), color=None, fill=(0, 1, 0))
                    doc.save(source)

                left, right = _export(source, [72, 72], 216, fit=fit)
                self.assertTrue(np.all(_render(left) == (255, 0, 0)))
                self.assertTrue(np.all(_render(right) == (0, 255, 0)))

    def test_solid_or_patterned_panel_replaced_by_blank_is_never_published(self):
        save = fitz.Document.save

        def blank_panel(doc, path):
            with fitz.open() as blank:
                blank.new_page(width=doc[0].rect.width, height=doc[0].rect.height)
                save(blank, path)

        for patterned in (False, True):
            for fit in ("stretch", "width"):
                with self.subTest(patterned=patterned, fit=fit):
                    source = self.root / f"lost-{patterned}-{fit}.pdf"
                    with fitz.open() as doc:
                        page = doc.new_page(width=72, height=144)
                        page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
                        if patterned:
                            page.draw_rect(
                                (12, 12, 48, 128), color=None, fill=(0, 0, 1)
                            )
                        doc.save(source)

                    with (
                        patch.object(fitz.Document, "save", blank_panel),
                        self.assertRaisesRegex(ExportError, "blank/uniform"),
                    ):
                        _export(source, [72], 144, fit=fit)
                    self.assertFalse(
                        (self.root / "out" / f"{source.stem}_1.pdf").exists()
                    )

    def test_stretch_lost_master_must_be_detected_before_publication(self):
        source = self.root / "lost-master.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            page.insert_text((8, 34), "Left")
            page.insert_text((80, 34), "Right")
            doc.save(source)

        place = fitz.Page.show_pdf_page

        def blank_master(page, rect, doc, *args, **kwargs):
            result = place(page, rect, doc, *args, **kwargs)
            # Drop the painting commands on the first placement only.
            if doc.name:
                for xref in page.get_contents():
                    page.parent.update_stream(xref, b"q Q")
            return result

        with (
            patch.object(fitz.Page, "show_pdf_page", blank_master),
            self.assertRaisesRegex(ExportError, "blank/uniform"),
        ):
            _export(source, [72, 72], 72)
        self.assertFalse(list((self.root / "out").iterdir()))

    def test_overlap_marks_cannot_hide_missing_vector_artwork(self):
        source = self.root / "marked.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=96)
            page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
            doc.save(source)

        save = fitz.Document.save

        def keep_only_marks(doc, path):
            page = doc[0]
            streams = page.get_contents()
            self.assertGreaterEqual(len(streams), 2)
            for xref in streams[:-1]:
                doc.update_stream(xref, b"q Q")
            self.assertFalse(page.get_pixmap().is_unicolor)
            save(doc, path)

        for fit in ("stretch", "width"):
            options = ExportOptions(
                bleed_mm=5, widths_mm=[40, 40], height_mm=50, overlap_mm=6,
                dpi=72, output_root=self.root / fit, preserve_vectors=True,
                vector_fit_mode=fit, overlap_marks=True,
            )
            with (
                self.subTest(fit=fit),
                patch.object(fitz.Document, "save", keep_only_marks),
                self.assertRaisesRegex(ExportError, "blank/uniform"),
            ):
                process_file(source, options)
            self.assertFalse(list(options.output_root.iterdir()))

    def test_stretch_verifies_each_rotated_solid_panel_against_its_own_source_crop(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                source = self.root / f"rotated-solid-{rotation}.pdf"
                with fitz.open() as doc:
                    page = doc.new_page(width=184, height=126)
                    crop = fitz.Rect(12, 8, 172, 108)
                    page.draw_rect(crop, color=None, fill=(0, 1, 0))
                    # The two output panels are a horizontal split in the rotated view.
                    half = (12, 8, 172, 58) if rotation % 180 else (12, 8, 92, 108)
                    page.draw_rect(half, color=None, fill=(1, 0, 0))
                    page.set_cropbox(crop)
                    page.set_rotation(rotation)
                    doc.xref_set_key(page.xref, "UserUnit", "2")
                    doc.save(source)
                expected = _render(source)
                # Halve X only, keeping the seam on an exact pixel boundary.
                panels = _export(source, [expected.shape[1] / 4] * 2, expected.shape[0])
                for index, panel in enumerate(panels):
                    color = expected[0, expected.shape[1] * (2 * index + 1) // 4]
                    self.assertTrue(np.all(_render(panel) == color))

    def test_both_probe_axes_are_bounded_even_for_extreme_panel_shapes(self):
        source = self.root / "banner.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=12, height=12000)
            page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
            doc.save(source)

        render = fitz.Page.get_pixmap
        sizes = []

        def measure(page, *args, **kwargs):
            pix = render(page, *args, **kwargs)
            sizes.append((pix.width, pix.height))
            return pix

        with patch.object(fitz.Page, "get_pixmap", measure):
            _export(source, [12], 12000)
        self.assertGreaterEqual(len(sizes), 2)
        self.assertTrue(all(0 < min(size) <= max(size) <= 128 for size in sizes), sizes)
