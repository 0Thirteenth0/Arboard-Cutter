"""Independent geometry and output checks for manual crops and screen openings."""

import json
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile
from PIL import Image

from src.artboard_cutter_core.batch import freeze_job, inspect_outputs, run_batch
from src.artboard_cutter_core.cuts import Cuts, Piece, build_layout, panel_labels
from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.jobs import load_job, save_job
from src.artboard_cutter_core.overlap_marks import panel_marks
from src.artboard_cutter_core.preflight import estimate_export_job
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.units import mm_to_pt, pt_to_mm
from src.artboard_cutter_core.verification import original_image_xref
from tests.test_lossless_16bit import _bundled_profile

LED = Cuts(screen=Piece(20, 15, 50, 30, anchor=4))
# 94 by 66 finished. With 3 bleed and 10 shared overlap, in full-source mm.
CROPS = [(0, 0, 28, 72), (18, 0, 78, 21), (18, 45, 78, 72), (68, 0, 100, 72)]


def layout(cuts=LED, method="shared", bleed=3, overlap=10):
    return build_layout([94], 66, bleed, overlap, method, cuts)[0]


class GeometryTests(unittest.TestCase):
    def test_led_generates_four_prints_and_no_center_piece(self):
        pieces = LED.leaves(94, 66)
        self.assertEqual(panel_labels(pieces), ["1", "2-1", "2-2", "3"])
        self.assertEqual(sum(p.width * p.height for p in pieces), 94 * 66 - 50 * 30)
        sheets = layout()
        self.assertEqual(sheets, layout(Cuts(pieces=pieces)))
        self.assertEqual([(p.outer_left, p.outer_top, p.outer_right, p.outer_bottom) for p in sheets], CROPS)
        for cuts in (LED, Cuts(pieces=pieces)):
            for bleed in (0, 3, 7):
                for method, a, b in (("shared", 5, 5), ("left", 0, 10)):
                    left, top, bottom, right = layout(cuts, method, bleed)
                    self.assertEqual(left.sides["right"].extra, a)
                    self.assertEqual(right.sides["left"].extra, b)
                    self.assertEqual(left.outer_width, bleed + 20 + a)
                    self.assertEqual(right.outer_width, bleed + 24 + b)
                    self.assertEqual(top.sides["bottom"].extra, bleed)
                    self.assertEqual(bottom.sides["top"].extra, bleed)
                    self.assertIsNone(top.sides["bottom"].neighbor_extra)
                    self.assertIsNone(bottom.sides["top"].neighbor_extra)

    def test_partial_contact_extends_full_side_but_marks_only_actual_seam_ends(self):
        for start, count in ((0, 1), (15, 0), (36, 1)):
            cuts = Cuts(pieces=(Piece(0, 0, 20, 66), Piece(20, start, 50, 30, 2)))
            sheets = layout(cuts, bleed=7)
            self.assertEqual(sheets[0].outer_width, 32)
            marks = panel_marks(sheets, 0, 7, enabled=True)
            self.assertEqual(len(marks.segments) if marks else 0, count)

    def test_only_joins_reaching_the_full_artwork_perimeter_get_marks(self):
        for cuts in (LED, Cuts(pieces=LED.leaves(94, 66))):
            for method, counts in (("shared", [2, 2, 2, 2]), ("left", [2, 1, 1, 0])):
                sheets = layout(cuts, method)
                for i, sheet in enumerate(sheets):
                    marks = panel_marks(sheets, i, 3, enabled=True)
                    segments = marks.segments if marks else ()
                    self.assertEqual(len(segments), counts[i])
                    for x, y, x2, y2 in segments:
                        self.assertEqual(x, x2)
                        self.assertEqual(abs(y2 - y), 1.5)
                        self.assertIn(sheet.outer_top + y, (0, 72))

    def test_inset_manual_joins_never_get_marks_in_gap_bleed(self):
        for horizontal in (True, False):
            cuts = Cuts(pieces=(Piece(6, 9, 80, 50),)).split(0, 2, horizontal=horizontal)
            sheets = layout(cuts)
            for i in range(2):
                self.assertIsNone(panel_marks(sheets, i, 3, enabled=True))
        cuts = Cuts(pieces=(Piece(0, 9, 80, 50),)).split(0, 2, horizontal=True)
        sheets = layout(cuts)
        for i in range(2):
            (tick,) = panel_marks(sheets, i, 3, enabled=True).segments
            self.assertEqual(tick[::2], (0, 1.5))

    def test_horizontal_marks_never_paint_the_finished_area(self):
        pieces = Cuts(pieces=(Piece(0, 0, 94, 66),)).split(0, 2, horizontal=True)
        sheets = layout(pieces)
        self.assertEqual([(p.outer_top, p.outer_bottom) for p in sheets], [(0, 41), (31, 72)])
        self.assertEqual(panel_marks(sheets, 0, 3, enabled=True).segments, ((0, 31, 1.5, 31), (100, 31, 98.5, 31)))
        self.assertEqual(panel_marks(sheets, 1, 3, enabled=True).segments, ((0, 10, 1.5, 10), (100, 10, 98.5, 10)))
        upper, lower = layout(pieces, method="left")
        self.assertEqual((upper.outer_bottom, lower.outer_top), (36, 26))
        self.assertIsNone(panel_marks([upper, lower], 1, 3, enabled=True))
        self.assertEqual(tuple(round(pt_to_mm(x)) for x in upper.trim), (3, 0, 97, 33))
        self.assertEqual(tuple(round(pt_to_mm(x)) for x in lower.trim), (3, 3, 97, 46))

    def test_gaps_and_corner_contacts_only_receive_bleed(self):
        panels = Cuts(pieces=(Piece(0, 0, 20, 15), Piece(20, 15, 20, 15, 2), Piece(0, 40, 20, 15, 3)))
        sheets = layout(panels)
        for i, sheet in enumerate(sheets):
            self.assertEqual((sheet.outer_width, sheet.outer_height), (26, 21))
            self.assertIsNone(panel_marks(sheets, i, 3, enabled=True))

    def test_invalid_intersections_and_impossible_openings_block_export(self):
        for cuts in (
            Cuts(screen=Piece(0, 10, 20, 20)),
            Cuts(screen=Piece(25, 30, 80, 40)),
            Cuts(pieces=(Piece(0, 0, 10, 10), Piece(5, 5, 20, 10))),
            Cuts(pieces=(Piece(0, 0, 94, 5), Piece(0, 5, 94, 20))),
        ):
            with self.subTest(cuts=cuts), self.assertRaises(ValueError):
                layout(cuts)

    def test_nine_resize_anchors(self):
        for anchor in range(9):
            before = Piece(0, 0, 3200, 3800, anchor=anchor)
            after = before.resize(2000, 2400)
            self.assertEqual((after.x, after.y), ((anchor % 3) * 600, (anchor // 3) * 700))


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        y, x = np.indices((360, 500))
        self.rgb = np.stack([x // 2, y // 2, 50 + (x + y) // 5], axis=2).astype(np.uint8)
        self.options = ExportOptions(3, [94], 66, 10, 127, self.root / "prints", cuts=LED, preserve_vectors=True)
        self.png = self.root / "source.png"
        Image.fromarray(self.rgb).save(self.png, dpi=(127, 127))

    def expected(self, i):
        l, t, r, b = (v * 5 for v in CROPS[i])
        return self.rgb[t:b, l:r]

    def test_vector_ink_in_allowance_facing_opening_survives(self):
        path = self.root / "masked.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(100), height=mm_to_pt(72))
            for bounds, color in (((27.5, 24, 64, 40), (1, 0, 0)), ((37, 5, 50, 10), (0, 0, 1))):
                page.draw_rect(fitz.Rect(*map(mm_to_pt, bounds)), color=None, fill=color)
            doc.save(path)
        for n, cuts in enumerate((LED, Cuts(pieces=LED.leaves(94, 66)))):
            options = replace(self.options, cuts=cuts, overlap_mm=16, output_name=f"masked{n}")
            outputs = process_file(path, options).output_paths
            self.assertEqual(len(outputs), 4)
            with fitz.open(outputs[0]) as left, fitz.open(outputs[1]) as top:
                self.assertFalse(left[0].get_pixmap().is_unicolor)
                self.assertFalse(top[0].get_pixmap().is_unicolor)

    def test_manual_partial_joins_keep_source_ink_across_both_horizontal_edges(self):
        # Full-width pieces above and below an opening, with narrow uprights.
        # All numbers below include 3 mm of outer bleed on the input grid.
        cuts = Cuts(pieces=(Piece(0, 0, 94, 15), Piece(0, 15, 20, 30, 2),
                            Piece(70, 15, 24, 30, 3), Piece(0, 45, 94, 21, 4)))
        for method, overlap, top_end, bottom_start in (
            ("shared", 10, 23, 43), ("left", 10, 18, 38), ("shared", 2, 19, 47), ("left", 0, 18, 48)
        ):
            with self.subTest(method=method, overlap=overlap):
                options = replace(self.options, cuts=cuts, overlap_mode=method, overlap_mm=overlap,
                                  output_name=f"{method}-{overlap}", export_fmt="tif", preserve_vectors=False)
                top, left, right, bottom = process_file(self.png, options).output_paths
                np.testing.assert_array_equal(tifffile.imread(top), self.rgb[:top_end*5])
                np.testing.assert_array_equal(tifffile.imread(bottom), self.rgb[bottom_start*5:])
                row = (12 + (overlap if method == "left" else overlap // 2)) * 5
                np.testing.assert_array_equal(tifffile.imread(left)[row], self.rgb[150, :26*5])
                np.testing.assert_array_equal(tifffile.imread(right)[row], self.rgb[150, 70*5:])

    def test_vector_seams_without_overlap_keep_solid_colors_in_both_directions(self):
        for horizontal in (True, False):
            path = self.root / f"seam-{horizontal}.pdf"
            with fitz.open() as doc:
                page = doc.new_page(width=mm_to_pt(100), height=mm_to_pt(70))
                page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
                rect = page.rect
                if horizontal:
                    rect.y0 = rect.height / 2
                else:
                    rect.x0 = rect.width / 2
                page.draw_rect(rect, color=None, fill=(0, 0, 1))
                doc.save(path)
            cuts = Cuts(pieces=(Piece(0, 0, 100, 70),)).split(0, 2, horizontal=horizontal)
            for dpi in (72, 150, 300):
                opts = replace(self.options, widths_mm=[100], height_mm=70, bleed_mm=0, overlap_mm=0,
                               preserve_vectors=False, export_fmt="tif", cuts=cuts, dpi=dpi, output_name=f"v{horizontal}{dpi}")
                a, b = process_file(path, opts).output_paths
                self.assertTrue(np.all(tifffile.imread(a) == [255, 0, 0]))
                self.assertTrue(np.all(tifffile.imread(b) == [0, 0, 255]))

    def test_marked_solid_jpg_survives_one_percent_opacity(self):
        Image.new("RGB", (220, 120), (127, 127, 127)).save(self.png)
        layouts = (Cuts(screen=Piece(25, 12.5, 50, 25)),
                   Cuts(pieces=(Piece(0, 0, 50, 50), Piece(50, 0, 50, 50, 2))))
        for i, cuts in enumerate(layouts):
            opts = replace(self.options, cuts=cuts, widths_mm=[100], height_mm=50, dpi=150, bleed_mm=5,
                           export_fmt="jpg", preserve_vectors=False, overlap_marks=True, overlap_mark_opacity=1,
                           output_name=f"gray{i}")
            self.assertEqual(process_file(self.png, opts).panel_count, cuts.count)

    def test_fractional_bleed_cannot_paint_outside_physical_margin(self):
        Image.new("RGB", (220, 120), "white").save(self.png)
        for fmt, height, bleed in (("jpg", 65.2, 2.6), ("tif", 70.1, .15)):
            for axis in (True, False):
                w, h = (height, 94) if axis else (94, height)
                cuts = Cuts(pieces=(Piece(0, 0, w, h),)).split(0, 2, horizontal=axis)
                opts = replace(self.options, cuts=cuts, widths_mm=[w], height_mm=h, bleed_mm=bleed, dpi=72,
                               overlap_marks=True, overlap_mark_opacity=100, export_fmt=fmt, preserve_vectors=False,
                               output_name=f"thin-{fmt}-{axis}")
                for path in process_file(self.png, opts).output_paths:
                    with Image.open(path) as im:
                        self.assertTrue(np.all(np.array(im) == 255))

    def test_overlap_lost_to_rounding_warns_and_cannot_receive_a_mark(self):
        Image.new("RGB", (220, 120), "white").save(self.png)
        for horizontal in (True, False):
            cuts = Cuts(pieces=(Piece(0, 0, 94, 66),)).split(0, 2, horizontal=horizontal)
            estimate = estimate_export_job(widths_mm=[94], height_mm=66, bleed_mm=3, overlap_mm=.01,
                                           overlap_mode="Shared", dpi=127, color_mode="RGB", export_format="tif",
                                           preserve_vectors=False, cuts=cuts, overlap_marks=True)
            self.assertTrue(any("no overlap" in s for s in estimate.warnings))
            opts = replace(self.options, cuts=cuts, overlap_mm=.01, export_fmt="tif", preserve_vectors=False,
                           overlap_marks=True, overlap_mark_opacity=100, output_name=f"rounded-{horizontal}")
            for path in process_file(self.png, opts).output_paths:
                self.assertTrue(np.all(tifffile.imread(path) == 255))

    def test_native_tiff_crop_preserves_16_bit_pixels_alpha_and_icc(self):
        src = self.root / "wall.tif"
        icc = _bundled_profile(fitz.csRGB)
        rgba = np.empty((360, 500, 4), dtype=np.uint16)
        rgba[:, :, :3] = self.rgb.astype(np.uint16) * 117 + 13
        rgba[:, :, 3] = np.arange(360, dtype=np.uint16)[:, None] + 34000
        tifffile.imwrite(
            src,
            rgba,
            photometric="rgb",
            extrasamples=["ASSOCALPHA"],
            iccprofile=icc,
            rowsperstrip=17,
            compression="deflate",
        )
        paths = process_file(src, self.options).output_paths
        self.assertEqual(len(paths), 4)
        for path, rect in zip(paths, CROPS, strict=True):
            l, t, r, b = (v * 5 for v in rect)
            with fitz.open(path) as pdf:
                (image,) = pdf[0].get_images()
                self.assertEqual(image[2:5], (r - l, b - t, 16))
                original = original_image_xref(pdf, image[0])
                mask = int(pdf.xref_get_key(original, "SMask")[1].split()[0])
                self.assertEqual(pdf.xref_stream(original), rgba[t:b, l:r, :3].astype(">u2").tobytes())
                self.assertEqual(pdf.xref_stream(mask), rgba[t:b, l:r, 3].astype(">u2").tobytes())
                self.assertEqual(pdf.xref_stream(7), icc)

    def assert_render(self, rgb, i):
        expected = self.expected(i)
        self.assertEqual(rgb.shape, expected.shape)
        np.testing.assert_allclose(rgb, expected, atol=1)

    def test_lossless_and_raster_pdf_omit_opening_without_rescaling(self):
        for preserve in (True, False):
            opts = replace(self.options, preserve_vectors=preserve, output_name=str(preserve))
            for i, path in enumerate(process_file(self.png, opts).output_paths):
                with self.subTest(preserve=preserve, index=i), fitz.open(path) as doc:
                    pix = doc[0].get_pixmap(dpi=127)
                    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
                    self.assert_render(rgb, i)

    def test_raster_crop_fills_entire_rectangle_from_source(self):
        for fmt in ("tif", "jpg"):
            for src in (self.png, self.root / "wall.tif"):
                if src.suffix == ".tif":
                    tifffile.imwrite(src, self.rgb, photometric="rgb")
                opts = replace(self.options, preserve_vectors=False, export_fmt=fmt)
                for i, path in enumerate(process_file(src, opts).output_paths):
                    with self.subTest(fmt=fmt, src=src, i=i), Image.open(path) as image:
                        rgb = np.asarray(image)
                        if fmt == "tif":
                            np.testing.assert_array_equal(rgb, self.expected(i))
                        else:
                            self.assertEqual(rgb.shape, self.expected(i).shape)
                            self.assertLess(np.mean(abs(rgb.astype(float) - self.expected(i))), 1.5)

    def test_horizontal_marks_only_touch_exposed_bleed_in_pdf_and_tiff(self):
        cuts = Cuts(pieces=(Piece(0, 0, 94, 66),)).split(0, 2, horizontal=True)
        for method in ("shared", "left"):
            for fmt in ("pdf", "tif"):
                opts = replace(
                    self.options,
                    cuts=cuts,
                    overlap_mode=method,
                    preserve_vectors=fmt == "pdf",
                    export_fmt=fmt,
                    output_name=method,
                    overlap_mark_opacity=60,
                )
                plain = process_file(self.png, opts).output_paths
                marked = process_file(
                    self.png, replace(opts, output_name=method + "-marks", overlap_marks=True)
                ).output_paths

                def samples(path):
                    if path.suffix == ".tif":
                        return tifffile.imread(path)
                    with fitz.open(path) as pdf:
                        pix = pdf[0].get_pixmap(dpi=127)
                        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)

                for i, (before, after) in enumerate(zip(plain, marked, strict=True)):
                    diff = np.any(samples(before) != samples(after), axis=2)
                    if method == "left" and i == 1:
                        self.assertFalse(diff.any())
                    else:
                        self.assertTrue(diff[:, :9].any())
                        self.assertTrue(diff[:, -9:].any())
                        self.assertFalse(diff[:, 9:-9].any())

    def test_outer_marks_in_actual_led_and_manual_exports(self):
        def read(path, reader):
            if reader == "JPG":
                with Image.open(path) as image:
                    return np.array(image)
            if reader == "TIFF":
                return tifffile.imread(path)
            if reader == "Poppler":
                out = self.root / "render"
                subprocess.run(["pdftoppm", "-singlefile", "-r", "127", str(path), str(out)], check=True)
                with Image.open(out.with_suffix(".ppm")) as image:
                    return np.array(image)
            with fitz.open(path) as doc:
                pix = doc[0].get_pixmap(dpi=127)
                return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)

        readers = ["MuPDF"] + (["Poppler"] if shutil.which("pdftoppm") else [])
        for mode, cuts in (("LED", LED), ("Manual", Cuts(pieces=LED.leaves(94, 66)))):
            for fmt, native in (("pdf", True), ("pdf", False), ("tif", False), ("jpg", False)):
                name = f"{mode}-{fmt}-{native}"
                opts = replace(self.options, cuts=cuts, export_fmt=fmt, preserve_vectors=native, output_name=name)
                plain = process_file(self.png, opts).output_paths
                marked = process_file(self.png, replace(opts, output_name=name + "-marks", overlap_marks=True))
                self.assertEqual(len(marked.output_paths), 4)
                for i, (a, b) in enumerate(zip(plain, marked.output_paths, strict=True)):
                    for reader in (readers if fmt == "pdf" else ["TIFF" if fmt == "tif" else "JPG"]):
                        with self.subTest(output=name, panel=i, reader=reader):
                            diff = (read(a, reader) != read(b, reader)).any(axis=2)
                            self.assertEqual(diff[:9].any(), i != 2)
                            self.assertEqual(diff[-9:].any(), i != 1)
                            self.assertFalse(diff[9:-9].any())

    def test_offset_manual_crop_is_not_scaled_to_the_artboard(self):
        custom = Cuts(pieces=(Piece(11, 13, 40, 24, anchor=8),))
        opts = replace(self.options, cuts=custom)
        (path,) = process_file(self.png, opts).output_paths
        with fitz.open(path) as doc:
            (img,) = doc[0].get_images()
            expected = self.rgb[65:215, 55:285]
            self.assertEqual(doc.xref_stream(img[0]), expected.tobytes())
            pix = doc[0].get_pixmap(dpi=127)
            self.assertEqual(pix.samples, expected.tobytes())

    def test_horizontal_overlap_restarts_on_common_grid_when_enlarging(self):
        cuts = Cuts(pieces=(Piece(0, 0, 94, 66),)).split(0, 3, horizontal=True)
        opts = replace(self.options, cuts=cuts, preserve_vectors=False, export_fmt="tif", dpi=203)
        upper, middle, lower = [tifffile.imread(p) for p in process_file(self.png, opts).output_paths]
        np.testing.assert_array_equal(upper[-80:], middle[:80])
        np.testing.assert_array_equal(middle[-80:], lower[:80])

    def test_solid_panels_with_mixed_allowances_and_marks(self):
        Image.new("RGB", (500, 360), (31, 91, 201)).save(self.png)
        for fmt in ("tif", "jpg"):
            with self.subTest(fmt=fmt):
                opts = replace(self.options, preserve_vectors=False, export_fmt=fmt, overlap_marks=True)
                self.assertEqual(process_file(self.png, opts).panel_count, 4)

    def test_rotated_vector_pdf_and_lossless_jpeg_crop_same_full_artwork(self):
        src = self.root / "colors.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=mm_to_pt(72), height=mm_to_pt(100))
            page.draw_rect((0, 0, mm_to_pt(30), page.rect.height), width=0, fill=(1, 0, 0))
            page.draw_rect((mm_to_pt(30), 0, page.rect.width, page.rect.height), width=0, fill=(0, 0, 1))
            page.set_rotation(90)
            doc.save(src)
            jpg = self.root / "colors-jpeg.jpg"
            page.get_pixmap(dpi=127).save(jpg)
        for path in (src, jpg):
            panels = process_file(path, self.options).output_paths
            self.assertEqual(len(panels), 4)
            for i, panel in enumerate(panels):
                with self.subTest(path=path, i=i), fitz.open(panel) as doc:
                    pix = doc[0].get_pixmap(dpi=127)
                    self.assertEqual((pix.width, pix.height), self.expected(i).shape[1::-1])
                    if i == 0:
                        np.testing.assert_allclose(pix.pixel(135, 140), (255, 0, 0), atol=3)
                        self.assertGreater(pix.pixel(135, 30)[0], 240)
                    if i == 1:
                        self.assertGreater(pix.pixel(110, 45)[0], 240)
                    if i == 2:
                        self.assertGreater(pix.pixel(110, 45)[2], 240)
                    if i == 3:
                        np.testing.assert_allclose(pix.pixel(3, 140), (255, 0, 0), atol=3)

    @unittest.skipUnless(shutil.which("pdftoppm"), "Poppler unavailable")
    def test_poppler_sees_the_same_cutout_in_lossless_pdf(self):
        paths = process_file(self.png, self.options).output_paths
        for i, path in enumerate(paths):
            target = self.root / f"poppler-{i}"
            subprocess.run(["pdftoppm", "-singlefile", "-r", "127", str(path), str(target)], check=True)
            with Image.open(target.with_suffix(".ppm")) as image:
                self.assert_render(np.asarray(image), i)

    def test_job_round_trip_batch_and_preflight_freeze_custom_leaves(self):
        (profile,) = create_artwork_profiles(
            self.png, bleed_mm="3", overlap_mm="10", export_format="TIFF", dpi="127"
        )
        profile.panel_widths, profile.height_mm = "20 50 24", "66"
        for cuts in (LED, Cuts(pieces=LED.leaves(94, 66))):
            profile.cuts = cuts
            job_path = self.root / "wall.artboard-job"
            save_job(job_path, [profile])
            data = json.loads(job_path.read_text())
            self.assertEqual(data["version"], 3)
            (loaded,) = load_job(job_path)
            self.assertEqual(loaded.cuts, cuts)
            job = freeze_job("id", loaded)
            loaded.cuts = None
            out = self.root / str(bool(cuts.screen))
            plans, estimates = inspect_outputs(out, [job], [self.png], lambda: None)
            self.assertEqual(len(plans["id"].final_paths), 4)
            self.assertEqual(estimates[0][1].estimated_raw_bytes, sum(self.expected(i).size for i in range(4)))
            result = run_batch([job], plans, out, lambda: False, lambda *args: None)
            self.assertEqual(result.completed, 1)
            data["profiles"][0]["cuts"] = {"screen": None, "pieces": [{"width": -1}]}
            job_path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                load_job(job_path)
