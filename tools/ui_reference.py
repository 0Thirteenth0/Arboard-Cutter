"""Select the embedded Tk test window or the original, pinned v1.4.0 checkout."""
from __future__ import annotations

import io
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

RELEASE = "92397d343c31265800a18f22df665187a1e260c9"
ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def reference_window(use_release: bool):
    """Run in a fresh worker only. A missing release must never silently fall back."""
    if not use_release:
        from tests import tk_reference

        yield tk_reference
        return
    if "src" in sys.modules or "artboard_cutter_gui_advanced" in sys.modules:
        raise RuntimeError("The v1.4.0 worker must start before any application imports.")
    result = subprocess.run(
        ["git", "archive", "--format=zip", RELEASE, "--", "src", "artboard_cutter_gui_advanced.py",
         "assets/artboard_cutter.ico"],
        cwd=ROOT, capture_output=True, check=True, timeout=30,
    )
    with TemporaryDirectory() as directory:
        # The pinned, local commit is the only source of executable files.
        with ZipFile(io.BytesIO(result.stdout)) as archive:
            archive.extractall(directory)
        sys.path.insert(0, directory)
        try:
            import artboard_cutter_gui_advanced as gui
            from src.artboard_cutter_core import export

            if gui.APP_VERSION != "1.4.0" or not all(
                Path(module.__file__).resolve().is_relative_to(Path(directory).resolve()) for module in (gui, export)
            ):
                raise RuntimeError("Wrong desktop or engine loaded in the release worker.")
            yield gui
        finally:
            sys.path.remove(directory)
