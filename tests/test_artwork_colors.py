"""The color mode shown for an artwork is what its page paints with."""
import pymupdf as fitz
from PIL import Image

from src.artboard_cutter_core.artwork_colors import ArtworkColors, page_colors, picture_colors
from tests.qt_case import DesktopCase

SPOT = "/C [/Separation /cutContour /DeviceCMYK <</FunctionType 2/Domain [0 1]/C0 [0 0 0 0]/C1 [0 1 0 0]/N 1>>]"


class ArtworkColorTests(DesktopCase):
    def pdf(self, content, name="art", resources=""):
        path = self.root / f"{name}.pdf"
        doc = fitz.open()
        page = doc.new_page(width=200, height=100)
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(stream, content.encode())
        doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
        doc.xref_set_key(page.xref, "Resources", f"<</ColorSpace <<{SPOT}>>{resources}>>")
        doc.save(path)
        doc.close()
        return path

    def read(self, content):
        with fitz.open(self.pdf(content)) as doc:
            return page_colors(doc[0])

    def test_modes_that_are_painted(self):
        box = " 0 0 50 50 re f "
        for content, label, mixed in (
            ("0 1 0 0 k" + box, "CMYK", False),
            ("1 0 0 rg" + box, "RGB", False),
            ("0.5 g" + box, "Gray", False),
            ("0 g" + box + "0 1 0 0 k" + box, "CMYK", False),
            ("1 0 0 rg" + box + "0 1 0 0 k" + box, "CMYK + RGB", True),
            ("0 1 0 0 k" + box + "/C CS 1 SCN 0 0 9 9 re S", "CMYK + spot", False),
            ("1 0 0 rg 0 1 0 0 k" + box, "CMYK", False),  # chosen, but nothing painted with it
            ("", "No color", False),
        ):
            with self.subTest(content=content):
                found = self.read(content)
                self.assertEqual((found.label, found.mixed), (label, mixed))
        self.assertIn("cutContour", self.read("/C cs 1 scn" + box).details)

    def test_pictures(self):
        for mode, label in (("CMYK", "CMYK"), ("RGB", "RGB"), ("L", "Gray")):
            path = self.root / f"{mode}.tif"
            Image.new(mode, (9, 9)).save(path)
            self.assertEqual(picture_colors(path).label, label)

    def test_a_picture_placed_in_a_pdf_counts(self):
        path = self.root / "placed.jpg"
        Image.new("CMYK", (40, 40), (0, 200, 0, 0)).save(path)
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_image((0, 0, 50, 50), filename=path)
            page.draw_rect((60, 60, 90, 90), color=(1, 0, 0))
            self.assertEqual(page_colors(page).label, "CMYK + RGB")

    def test_settings_show_it_for_the_chosen_artwork(self):
        w = self.w
        mixed = self.pdf("1 0 0 rg 0 0 9 9 re f 0 1 0 0 k 9 9 9 9 re f", "mixed")
        first, second = self.queue(self.row(), self.row(mixed))
        self.assertEqual(w.artwork_color.text(), "RGB")
        self.assertEqual(w.artwork_color.objectName(), "text")
        w.tree.select_key(second)
        self.assertEqual(w.artwork_color.text(), "Reading…")
        self.wait()
        self.assertEqual(w.artwork_color.text(), "CMYK + RGB")
        self.assertEqual(w.artwork_color.objectName(), "warning")
        w.tree.select_key(first)
        self.wait()
        self.assertEqual(w.artwork_color.text(), "RGB")

    def test_unreadable(self):
        self.queue()
        self.w.show_colors(None)
        self.assertEqual(self.w.artwork_color.text(), "Unknown")
        self.assertEqual(ArtworkColors(("Gray",)).label, "Gray")
