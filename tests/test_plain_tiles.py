"""A plain color that the client's file stores as small squares must not become a grid."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz
import tifffile

from src.artboard_cutter_core.export import ExportOptions, process_file
from src.artboard_cutter_core.plain_tiles import join_plain_tiles
from src.artboard_cutter_ui.backend import load_document

RED = "0 0.898 0.758 0 k /Perceptual ri /GS0 gs 28.03 0 -28.03 28.03 re f"  # as Illustrator writes it


def tiled(path, tile=RED, step=28.0296, state="<</ca 1/BM/Normal/SMask/None>>"):
    """A panel of 560 x 34 mm that is filled with a pattern."""
    with fitz.open() as doc:
        page = doc.new_page(width=1587.4, height=96.4)
        page.draw_rect(page.rect, color=None, fill=(0, 0, 0))
        pattern = doc.get_new_xref()
        doc.update_object(pattern, (
            f"<</Type/Pattern/PatternType 1/PaintType 1/TilingType 3/BBox[0 0 28.0296 28.0296]/XStep {step}/YStep {step}"
            f"/Matrix[1 0 0 1 3721.11 6353.23]/Resources<</ExtGState<</GS0 {state}>>>>>>"))
        doc.update_stream(pattern, tile.encode(), new=True)
        doc.xref_set_key(page.xref, "Resources", f"<</Pattern<</P1 {pattern} 0 R>>>>")
        doc.update_stream(page.get_contents()[0], b"/Pattern cs /P1 scn 0 0 1587.4 96.4 re f")
        doc.save(path)
    return path


class PlainTileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def export(self, path, **options):
        made, = process_file(path, ExportOptions(
            bleed_mm=0, widths_mm=[1120], height_mm=68, overlap_mm=0, dpi=100, output_root=self.root / "out", overwrite=True, **options,
        )).output_paths
        return made

    def test_the_preview_and_pictures_for_print_are_one_solid_color(self):
        path = tiled(self.root / "Panel.pdf")
        before = path.read_bytes()
        preview = np.asarray(load_document(path).image)
        self.assertEqual(len(np.unique(preview.reshape(-1, preview.shape[2]), axis=0)), 1)
        with tifffile.TiffFile(self.export(path, export_fmt="tiff", color_mode="CMYK")) as file:
            samples = file.asarray().reshape(-1, 4)
        self.assertEqual(np.unique(samples, axis=0).tolist(), [[0, 228, 193, 0]])
        with fitz.open(self.export(path, color_mode="CMYK")) as doc:
            pix = doc[0].get_pixmap(dpi=100, colorspace=fitz.csCMYK)
            self.assertEqual(len(np.unique(np.frombuffer(pix.samples, np.uint8).reshape(-1, 4), axis=0)), 1)
        self.assertEqual(path.read_bytes(), before)

    def test_lossless_pdf_keeps_the_clients_pattern(self):
        with fitz.open(self.export(tiled(self.root / "Panel.pdf"), preserve_vectors=True)) as doc:
            patterns = [x for x in range(1, doc.xref_length()) if doc.xref_get_key(x, "PatternType")[1] == "1"]
            self.assertEqual([doc.xref_stream(x).split() for x in patterns], [RED.encode().split()])

    def test_real_patterns_stay_as_they_are(self):
        half = "0 1 0 0 k 0 0 14 28.03 re f"
        for name, options in {
            "two colors": {"tile": f"{RED} {half}"},
            "part of the square": {"tile": half},
            "space between": {"step": 40},
            "see-through": {"state": "<</ca 0.5>>"},
            "multiplied": {"state": "<</BM/Multiply>>"},
            "a circle": {"tile": "0 1 0 0 k 0 0 m 28 0 28 28 0 28 c f"},
            "turned": {"tile": f"0.7 0.7 -0.7 0.7 0 0 cm {RED}"},
            "no color of its own": {"tile": "0 0 28.03 28.03 re f"},
        }.items():
            with self.subTest(name), fitz.open(tiled(self.root / f"{name}.pdf", **options)) as doc:
                before = doc.tobytes(no_new_id=True)
                self.assertEqual(join_plain_tiles(doc), 0)
                self.assertEqual(doc.tobytes(no_new_id=True), before)


if __name__ == "__main__":
    unittest.main()
