"""Pictures with too few pixels are found at the size they print, and never by mistake."""
import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.pdf_io import open_pdf_robust
from src.artboard_cutter_core.picture_quality import lowest_picture, page_pictures
from tests.qt_case import DesktopCase

MM = 72 / 25.4


def checks(width, height):
    """Hard edges, as in a photo or a logo."""
    grid = np.indices((height, width)).sum(axis=0) // 4 % 2 * 255
    return Image.fromarray(grid.astype(np.uint8)).convert("RGB")


class PictureQualityTests(DesktopCase):
    def picture(self, name="Photo.png", size=(100, 50), **save):
        path = self.root / name
        checks(*size).save(path, **save)
        return path

    def page(self, draw, name="Page.pdf", size=(254, 254)):
        path = self.root / name
        with fitz.open() as doc:
            draw(doc.new_page(width=size[0] * MM, height=size[1] * MM))
            doc.save(path)
        return path

    def low(self, path, sx=1.0, sy=1.0, crop=None):
        with open_pdf_robust(path) as doc:
            return lowest_picture(page_pictures(doc.load_page(0)), sx, sy, crop)

    def test_dpi_follows_the_printed_size_of_the_weakest_side(self):
        photo = self.picture()
        path = self.page(lambda p: p.insert_image(fitz.Rect(0, 0, 25.4 * MM, 12.7 * MM), filename=photo))
        low = self.low(path)
        self.assertAlmostEqual(low.dpi, 100, 1)
        self.assertFalse(low.blurry)
        low = self.low(path, 2, 4)
        self.assertAlmostEqual(low.dpi, 25, 1)
        self.assertAlmostEqual(low.width_mm, 50.8, 1)
        self.assertAlmostEqual(low.height_mm, 50.8, 1)
        self.assertTrue(low.blurry)

    def test_a_turned_picture_and_page_measure_the_same(self):
        photo = self.picture()

        def draw(page):
            page.insert_image(fitz.Rect(0, 0, 12.7 * MM, 25.4 * MM), filename=photo, rotate=90)
            page.set_rotation(90)
        self.assertAlmostEqual(self.low(self.page(draw)).dpi, 100, 1)

    def test_only_what_the_crop_keeps_counts(self):
        photo = self.picture()

        def draw(page):
            page.insert_image(fitz.Rect(0, 0, 127 * MM, 63.5 * MM), filename=photo)
            page.insert_image(fitz.Rect(200 * MM, 200 * MM, 225.4 * MM, 212.7 * MM), filename=photo)
        path = self.page(draw)
        self.assertAlmostEqual(self.low(path).dpi, 20, 1)
        self.assertAlmostEqual(self.low(path, crop=(.6, .6, 1, 1)).dpi, 100, 1)
        self.assertIsNone(self.low(path, crop=(.6, 0, 1, .5)))

    def test_shapes_and_soft_shadows_are_not_blurry_pictures(self):
        ramp = np.tile(np.linspace(0, 255, 64).astype(np.uint8), (64, 1))
        shadow = Image.new("RGBA", (64, 64))
        shadow.putalpha(Image.fromarray(ramp))
        shadow.save(self.root / "shadow.png")

        def draw(page):
            page.draw_rect(fitz.Rect(0, 0, 300, 300), fill=(1, 0, 0))
            page.insert_text((20, 20), "Newegg")
            page.insert_image(page.rect, filename=self.root / "shadow.png")
        self.assertIsNone(self.low(self.page(draw)))

    def test_a_cut_out_with_hard_edges_counts(self):
        logo = Image.new("RGBA", (64, 64), "red")
        logo.putalpha(checks(64, 64).convert("L"))
        logo.save(self.root / "logo.png")
        path = self.page(lambda p: p.insert_image(p.rect, filename=self.root / "logo.png"))
        self.assertAlmostEqual(self.low(path).dpi, 6.4, 1)

    def test_picture_files(self):
        turned = Image.Exif()
        turned[274] = 6
        for name, options in (("a.png", {}), ("a.jpg", {}), ("b.jpg", {"exif": turned}), ("b.png", {"exif": turned})):
            with self.subTest(name=name, turned=bool(options)):
                low = self.low(self.picture(name, dpi=(150, 150), **options))
                self.assertAlmostEqual(low.dpi, 150, 0)
        pixels = np.asarray(checks(100, 50))
        for orientation in (1, 6):
            path = self.root / f"t{orientation}.tif"
            tifffile.imwrite(path, pixels, photometric="rgb", resolution=(50, 50), resolutionunit=2,
                             extratags=[(274, "H", 1, orientation, True)])
            self.assertAlmostEqual(self.low(path).dpi, 50, 1)

    def test_inspector_follows_the_size(self):
        w = self.w
        self.queue(self.row(self.picture(size=(300, 300)), panel_widths="50 50", height_mm="100"))
        self.assertEqual(w.picture_quality.text(), "76 dpi")
        self.assertFalse(w.picture_row.isHidden())
        w.height_edit.setText("200")
        w._commit()
        self.assertEqual(w.picture_quality.text(), "38 dpi, blurry")
        self.assertEqual(w.picture_quality.objectName(), "warning")
        w.height_edit.setText("100")
        w._commit()
        self.assertEqual(w.picture_quality.objectName(), "text")
        w.total.setText("200")
        w._commit()
        w.height_edit.setText("200")
        w._commit()
        self.assertIn("lurry picture", w._feedback)

    def test_inspector_is_silent_without_pictures(self):
        path = self.page(lambda p: p.draw_rect(fitz.Rect(0, 0, 300, 300), fill=(1, 0, 0)))
        self.queue(self.row(path))
        self.assertTrue(self.w.picture_row.isHidden())
