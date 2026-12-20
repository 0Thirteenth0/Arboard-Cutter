"""Compare files made by the two full UI paths, including their preflight callbacks."""
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.compare_outputs import compare, without_id


class OutputComparisonTests(unittest.TestCase):
    def test_comparison_ignores_only_trailer_identifiers(self):
        lead = b"stream\n/ID[(Art)(Work)]\nendstream\ntrailer\n<< /Root 1 0 R "
        end = b">>\nstartxref\n42\n%%EOF"
        first = lead + b"/ID[(A\\)B)(test)]" + end
        second = lead + b"/ID [<0123456789abcdef0123456789abcdef> (new)]" + end
        self.assertEqual(without_id(first), lead + end)
        self.assertEqual(without_id(second), lead + end)
        for change in (second.replace(b"Art", b"Ink"), second.replace(b"Root 1", b"Root 9")):
            self.assertNotEqual(without_id(first), without_id(change))
        self.assertEqual(without_id(b"/ID[(A)(B)]"), b"/ID[(A)(B)]")

    def test_desktop_exports_match_the_reference_queue(self):
        with tempfile.TemporaryDirectory() as temp:
            results = compare(Path(temp), 1)
        match = results["matching"]
        self.assertEqual(match["panels"], 30)
        self.assertEqual(match["identical_files"] + match["pdf_id_only"], 30)
        self.assertEqual((match["tif"], match["jpg"], match["mupdf"]), (6, 6, 18))
        self.assertEqual(match["poppler"], 18 if shutil.which("pdftoppm") else 0)
        for ui in ("tk", "qt"):
            self.assertEqual(results[ui]["jobs"], 10)
