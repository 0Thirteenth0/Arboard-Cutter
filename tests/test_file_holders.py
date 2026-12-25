import os
import sys
import tempfile
import unittest
from pathlib import Path

from tests.file_holders import delete, holders


@unittest.skipUnless(sys.platform == "win32", "Only Windows keeps open files from being deleted")
class FileHolderTests(unittest.TestCase):
    def test_a_file_this_program_has_open_is_never_waited_for(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "open.png"
            path.write_bytes(b"picture")
            self.assertEqual(holders(path), [])
            with path.open("rb"):
                self.assertIn(os.getpid(), [pid for pid, _ in holders(path)])
                with self.assertRaisesRegex(PermissionError, str(os.getpid())):
                    delete(path, seconds=60)
            delete(path)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
