"""Cropping shows a part of the artwork at the same scale, and never touches the source or its vectors."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.crop import check_crop, crop_pdf_page
from src.artboard_cutter_core.cuts import Cuts, Piece
from src.artboard_cutter_core.export import ExportOptions, process_file, write_cropped
from src.artboard_cutter_core.jobs import load_job, save_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.sizing import cropped_size
from src.artboard_cutter_core.units import mm_to_pt
from src.artboard_cutter_core.white_edges import find_white_edges
from src.artboard_cutter_ui.backend import load_document

CROP = (0.1, 0.2, 0.7, 0.9)


def quarters(path, rotation=0, offset=0):
    """200 x 100 mm with a color in each corner, a word and a thin line."""
    with fitz.open() as doc:
        page = doc.new_page(width=mm_to_pt(200), height=mm_to_pt(100))
        w, h = page.rect.width, page.rect.height
        for x, y, color in ((0, 0, (1, 0, 0)), (1, 0, (0, .6, 0)), (0, 1, (0, 0, 1)), (1, 1, (1, .8, 0))):
            page.draw_rect(fitz.Rect(x * w / 2, y * h / 2, (x + 1) * w / 2, (y + 1) * h / 2), color=None, fill=color)
        page.insert_text((w * .3, h * .5), "Vector", fontsize=30)
        if offset:
            page.set_mediabox(fitz.Rect(offset, offset, w + offset, h + offset))
        page.set_rotation(rotation)
        doc.save(path)


def picture(path, dpi=72, **options):
    y, x = np.mgrid[:100, :200]
    Image.fromarray(np.stack([x, y * 2, 255 - x], 2).astype(np.uint8)).save(path, dpi=(dpi, dpi), **options)


def render(path, width, height):
    with fitz.open(path) as doc:
        page = doc[0]
        pix = page.get_pixmap(matrix=fitz.Matrix(width / page.rect.width, height / page.rect.height), alpha=False)
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).astype(int)[:height, :width]


class CropTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def export(self, path, crop=CROP, **changes):
        out = self.root / f"out{len(list(self.root.glob('out*')))}"
        values = dict(bleed_mm=0, widths_mm=[120.0], height_mm=70.0, overlap_mm=0, dpi=72, output_root=out,
                      preserve_vectors=True, crop=crop)
        return process_file(path, ExportOptions(**{**values, **changes})).output_paths

    def test_only_a_part_of_the_page_can_be_a_crop(self):
        self.assertIsNone(check_crop(None))
        self.assertIsNone(check_crop([0, 0, 1, 1]))
        self.assertEqual(check_crop([0, 0.25, 1, 1]), (0, 0.25, 1, 1))
        for bad in ([0, 0, 1], [0.5, 0, 0.5, 1], [0, 0, 1.1, 1], [-0.1, 0, 1, 1], ["0", 0, 1, 1],
                    [0, 0, float("nan"), 1], [True, 0, 1, 1], "abcd", 3):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_crop(bad)

    def test_a_cropped_pdf_keeps_its_text_and_shapes_at_every_rotation(self):
        for rotation in (0, 90, 180, 270):
            for offset in (0, 40):
                with self.subTest(rotation=rotation, offset=offset):
                    path = self.root / f"art{rotation}-{offset}.pdf"
                    quarters(path, rotation, offset)
                    before = path.read_bytes()
                    size = (120, 70) if rotation % 180 == 0 else (60, 140)
                    whole = (200, 100) if rotation % 180 == 0 else (100, 200)
                    made, = self.export(path, widths_mm=[float(size[0])], height_mm=float(size[1]))
                    with fitz.open(made) as doc:
                        self.assertAlmostEqual(doc[0].rect.width, mm_to_pt(size[0]), 3)
                        self.assertAlmostEqual(doc[0].rect.height, mm_to_pt(size[1]), 3)
                        self.assertEqual(doc[0].get_images(full=True), [])
                        self.assertIn("ctor", doc[0].get_text())
                    full = render(path, whole[0] * 4, whole[1] * 4)
                    w, h = full.shape[1], full.shape[0]
                    expected = full[round(.2 * h):round(.9 * h), round(.1 * w):round(.7 * w)]
                    actual = render(made, size[0] * 4, size[1] * 4)
                    self.assertLess(np.abs(actual - expected).mean(), 0.5)
                    self.assertEqual(path.read_bytes(), before)

    def test_panels_of_a_crop_match_the_whole_crop(self):
        path = self.root / "art.pdf"
        quarters(path)
        single, = self.export(path, bleed_mm=5, widths_mm=[110.0], height_mm=60.0)
        a, b = self.export(path, bleed_mm=5, widths_mm=[50.0, 60.0], height_mm=60.0, overlap_mm=10)
        whole = render(single, 480, 280)
        self.assertLess(np.abs(render(a, 240, 280) - whole[:, :240]).mean(), 1)
        self.assertLess(np.abs(render(b, 280, 280) - whole[:, 200:]).mean(), 1)

    def test_pictures_keep_their_own_pixels(self):
        for name, options in (("art.jpg", {"quality": 95}), ("art.png", {}), ("art.tif", {})):
            with self.subTest(name=name):
                path = self.root / name
                picture(path, **options)
                made, = self.export(path)
                with fitz.open(made) as doc:
                    image, = doc[0].get_images()
                    if name == "art.jpg":
                        self.assertEqual(image[2:4], (200, 100))  # the client's own JPEG data
                    else:
                        self.assertEqual(image[2:4], (120, 70))
                        data = doc.extract_image(image[0])["image"]
                        inner = np.asarray(Image.open(__import__("io").BytesIO(data)).convert("RGB"))
                        np.testing.assert_array_equal(inner, np.asarray(Image.open(path))[20:90, 20:140])
                expected = np.asarray(Image.open(path).convert("RGB")).astype(int)[20:90, 20:140]
                self.assertLess(np.abs(render(made, 120, 70) - expected).mean(), 2)

    def test_a_crop_between_two_pixels_is_exact(self):
        for name in ("art.jpg", "art.png", "art.tif"):
            with self.subTest(name=name):
                path = self.root / name
                Image.fromarray(np.repeat(np.arange(0, 100, 10, np.uint8), 10).reshape(10, 10)).convert("RGB").save(path)
                made, = self.export(path, (0.25, 0.25, 0.75, 0.65), widths_mm=[50.0], height_mm=40.0)
                rows = render(made, 50, 40)[:, 25, 0]
                self.assertLessEqual(abs(rows[2] - 20), 3)  # half of the third row
                self.assertLessEqual(abs(rows[10] - 30), 3)
                self.assertLessEqual(abs(rows[38] - 60), 3)

    def test_manual_pieces_and_led_screens_of_a_cropped_file(self):
        cuts = Cuts(pieces=(Piece(0, 0, 60, 30), Piece(60, 30, 60, 40)))
        for name in ("art.pdf", "art.jpg", "art.png", "art.tif"):
            with self.subTest(name=name):
                path = self.root / name
                quarters(path) if name == "art.pdf" else picture(path)
                whole = render(self.export(path)[0], 480, 280)
                a, b = self.export(path, cuts=cuts)
                self.assertLess(np.abs(render(a, 240, 120) - whole[:120, :240]).mean(), 2)
                self.assertLess(np.abs(render(b, 240, 160) - whole[120:, 240:]).mean(), 2)

    def test_raster_formats_print_the_same_part(self):
        for name in ("art.pdf", "art.jpg", "art.png", "art.tif"):
            path = self.root / name
            quarters(path) if name == "art.pdf" else picture(path)
            whole = render(self.export(path)[0], 240, 140)
            for fmt in ("pdf", "tif", "jpg"):
                with self.subTest(name=name, fmt=fmt):
                    made = self.export(path, preserve_vectors=False, export_fmt=fmt, dpi=144, widths_mm=[50.0, 70.0])
                    w = [round(m * 144 / 25.4) for m in (50, 120)]
                    if fmt == "pdf":
                        parts = [render(p, round(m * 2), 140) for p, m in zip(made, (50, 70), strict=True)]
                    else:
                        parts = [np.asarray(tifffile.imread(p) if fmt == "tif" else Image.open(p)) for p in made]
                        self.assertEqual([p.shape[1] for p in parts], [w[0], w[1] - w[0]])
                        parts = [np.asarray(Image.fromarray(p).resize((m * 2, 140), Image.Resampling.BOX)).astype(int)
                                 for p, m in zip(parts, (50, 70), strict=True)]
                    self.assertLess(np.abs(np.hstack(parts) - whole).mean(), 4)

    def test_the_preview_shows_the_same_part(self):
        for name in ("art.pdf", "art.jpg", "art.png", "art.tif"):
            with self.subTest(name=name):
                path = self.root / name
                quarters(path) if name == "art.pdf" else picture(path)
                doc = load_document(path, preview_only=True, crop=CROP)
                self.assertAlmostEqual(doc.image.width / doc.image.height, 120 / 70 if name == "art.pdf" else 12 / 7, 1)
                actual = np.asarray(doc.image.resize((240, 140), Image.Resampling.BOX)).astype(int)
                self.assertLess(np.abs(actual - render(self.export(path)[0], 240, 140)).mean(), 3)
                self.assertGreater(doc.profile.original_width_mm / doc.profile.original_height_mm, 1.99)

    def test_the_kept_part_stays_as_large_as_it_was(self):
        path = self.root / "art.pdf"
        quarters(path)
        p, = create_artwork_profiles(path)
        p.panel_widths, p.height_mm, p.bleed_mm = "990 990", "990", "10"  # 10 times the file, with its bleed
        widths, height = cropped_size(p, CROP)
        self.assertEqual((widths, height), ("590 590", "687"))
        p.crop, p.panel_widths, p.height_mm = CROP, widths, height
        self.assertEqual(cropped_size(p, None), ("990 990", "990"))
        with self.assertRaisesRegex(ValueError, "bleed"):
            cropped_size(p, (0, 0, 0.005, 1))
        p.cuts = Cuts(pieces=(Piece(0, 0, 100, 100),))
        with self.assertRaisesRegex(ValueError, "Vertical"):
            cropped_size(p, None)

    def test_a_bleed_that_is_switched_off_does_not_count(self):
        path = self.root / "art.pdf"
        quarters(path)
        p, = create_artwork_profiles(path)
        p.panel_widths, p.height_mm, p.bleed_mm, p.bleed_on = "1000", "500", "20", False
        self.assertEqual(cropped_size(p, CROP), ("600", "350"))

    def test_a_reset_gives_the_cropped_part_at_its_own_size(self):
        path = self.root / "art.pdf"
        quarters(path)
        p, = create_artwork_profiles(path)
        p.crop = CROP
        p.reset_size_to_original()
        self.assertEqual((p.panel_widths, p.height_mm), ("120", "70"))

    def test_jobs_keep_the_crop_and_older_programs_refuse_them(self):
        import json

        path = self.root / "art.pdf"
        quarters(path)
        p, = create_artwork_profiles(path)
        job = self.root / "a.artboard-job"
        save_job(job, [p])
        self.assertEqual(json.loads(job.read_text())["version"], 1)
        p.crop = CROP
        save_job(job, [p])
        data = json.loads(job.read_text())
        self.assertEqual(data["version"], 4)
        self.assertEqual(load_job(job)[0].crop, CROP)
        data["profiles"][0]["crop"] = [0, 0, 2, 1]
        job.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "crop"):
            load_job(job)

    def test_a_part_that_is_too_small_is_refused(self):
        path = self.root / "art.pdf"
        quarters(path)
        with fitz.open(path) as doc, self.assertRaisesRegex(ValueError, "one point"):
            crop_pdf_page(doc, 0, (0, 0, 0.0001, 1))

    def test_a_cropped_copy_for_other_programs(self):
        path = self.root / "art.pdf"
        quarters(path)
        made = write_cropped(path, 0, CROP, "Part", self.root / "copies")
        with fitz.open(made) as doc:
            self.assertAlmostEqual(doc[0].rect.width, mm_to_pt(120), 2)
            self.assertIn("Vector", doc[0].get_text())


class WhiteEdgeTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "art.pdf"

    def page(self, draw, width=1000, height=2050):
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(width), height=mm_to_pt(height))
            draw(page)
            doc.save(self.path)
        return find_white_edges(self.path)

    def test_a_white_strip_below_a_poster_goes_without_leaving_a_line(self):
        crop = self.page(lambda page: page.draw_rect(fitz.Rect(0, 0, mm_to_pt(1000), mm_to_pt(2000)), color=None,
                                                     fill=(.9, .2, .2)))
        self.assertEqual(crop[:3], (0, 0, 1))
        self.assertLessEqual(crop[3] * 2050, 2000)
        self.assertGreater(crop[3] * 2050, 1999.7)

    def test_a_logo_on_white_is_kept_whole(self):
        crop = self.page(lambda page: page.draw_circle((mm_to_pt(500), mm_to_pt(1000)), mm_to_pt(300), color=None,
                                                       fill=(0, 0, 0)))
        for share, side, edge, sign in zip(crop, (1000, 2050) * 2, (200, 700, 800, 1300), (1, 1, -1, -1), strict=True):
            self.assertLess(abs(share * side - edge), 1.5)
            self.assertLessEqual((share * side - edge) * sign, 0.4)

    def test_a_small_round_logo_is_not_a_fade(self):
        crop = self.page(lambda page: page.draw_circle((mm_to_pt(500), mm_to_pt(1000)), mm_to_pt(40), color=None,
                                                       fill=(0, 0, 0)))
        self.assertAlmostEqual(crop[1] * 2050, 960, delta=2)
        self.assertAlmostEqual(crop[0] * 1000, 460, delta=2)

    def test_a_poster_that_fades_to_white_keeps_its_white_end(self):
        def fade(page):
            for n in range(200):
                shade = 1 - .9 * n / 199
                page.draw_rect(fitz.Rect(0, mm_to_pt(n * 10), mm_to_pt(1000), mm_to_pt(n * 10 + 10.5)), color=None,
                               fill=(1, shade, shade))
        crop = self.page(fade)
        self.assertEqual(crop[:3], (0, 0, 1))
        self.assertAlmostEqual(crop[3] * 2050, 2000, delta=1)

    def test_nothing_to_cut(self):
        self.assertIsNone(self.page(lambda page: None))
        self.assertIsNone(self.page(lambda page: page.draw_rect(page.rect, color=None, fill=(0, 0, 1))))


if __name__ == "__main__":
    unittest.main()
