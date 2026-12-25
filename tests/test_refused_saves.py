"""Job and settings files that Windows refuses to replace for a moment."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.artboard_cutter_core import concurrency
from src.artboard_cutter_core.concurrency import replace_file


class RefusedSaveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.new, self.old = Path(folder.name) / "new", Path(folder.name) / "old"
        self.new.write_bytes(b"new")
        self.old.write_bytes(b"old")
        self.tries, self.refusals, self.real = 0, 0, os.replace

    def _replace(self, source, destination):
        self.tries += 1
        if self.tries <= self.refusals:
            raise PermissionError(13, "Access is denied")
        self.real(source, destination)

    def _run(self, **options):
        fake = mock.Mock(replace=self._replace)
        fake.name = "nt"
        with mock.patch.object(concurrency, "os", fake):
            replace_file(self.new, self.old, **options)

    def test_tries_again_until_the_file_is_free(self):
        self.refusals = 3
        self._run(patience=5)
        self.assertEqual((self.old.read_bytes(), self.tries), (b"new", 4))

    def test_gives_up_and_keeps_the_earlier_file(self):
        self.refusals = 10**9
        with self.assertRaises(PermissionError):
            self._run(patience=0.2)
        self.assertEqual(self.old.read_bytes(), b"old")

    def test_a_file_changed_meanwhile_is_not_replaced(self):
        self.refusals = 1
        check = mock.Mock(side_effect=[None, ValueError("changed")])
        with self.assertRaisesRegex(ValueError, "changed"):
            self._run(patience=5, check=check)
        self.assertEqual(self.old.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
