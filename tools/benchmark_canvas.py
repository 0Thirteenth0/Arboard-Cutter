"""Exercise a real Qt window with distinct files, including optional large TIFFs."""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from statistics import median
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_ui import window
from src.artboard_cutter_ui.backend import SAMPLE_PATH


def sources(root, count, large):
    paths = []
    for i in range(count):
        if i < large:
            import numpy as np
            import tifffile

            path = root / f"Large-{i}.tif"
            rng = np.random.default_rng(i)
            strips = (rng.integers(65536, size=(50, 8000, 4), dtype=np.uint16) for _ in range(100))
            tifffile.imwrite(path, strips, shape=(5000, 8000, 4), dtype=np.uint16, photometric="rgb",
                             resolution=(150, 150), extrasamples=["UNASSALPHA"], rowsperstrip=50)
        else:
            path = root / f"Harbor-{i}.pdf"
            shutil.copyfile(SAMPLE_PATH, path)
        paths.append(path)
    return paths


def benchmark(root, args):
    class Observed(window.Canvas):
        frames = 0

        def paintEvent(self, event):
            super().paintEvent(event)
            self.frames += 1

    paths = sources(root, args.count, args.large)
    rows = []
    if not args.import_files:
        for path in paths:
            row, = create_artwork_profiles(path)
            row.panel_widths, row.height_mm = "1000 1000 1000", "1500"
            row.bleed_mm, row.overlap_mm = "10", "40"
            row.selected = True
            rows.append(row)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    with patch.object(window, "Canvas", Observed):
        w = window.Studio()
    w.message = lambda *a, **k: k.get("question", False)
    w.resize(1300, 865)
    w.show()
    app.processEvents()
    c = w.canvas
    result = {"count": args.count, "large": args.large, "import_files": args.import_files,
              "platform": app.platformName()}
    clock = time.perf_counter

    def wait(predicate):
        limit = clock() + 300
        while not predicate():
            app.processEvents()
            if clock() > limit:
                raise TimeoutError(f"{len(w.profiles)} files, {w.status.toolTip()}")
            time.sleep(.001)
        app.processEvents()

    def measure(name, action):
        samples = []
        for i in range(28):
            frame = c.frames
            start = clock()
            action(i)
            app.processEvents()
            wait(lambda frame=frame: c.frames > frame and not c.image.isNull())
            if i >= 4:
                samples.append((clock() - start) * 1000)
        result[name + "_ms"] = {"median": round(median(samples), 2), "p95": round(sorted(samples)[-2], 2)}

    try:
        start = clock()
        if args.import_files:
            w.add_files(paths)
        else:
            w.replace_queue(rows)
        wait(lambda: not c.image.isNull() and c.options)
        result["first_ms"] = round((clock()-start)*1000)
        wait(lambda: len(w.profiles) == args.count and not w.pending)
        result["queue_ms"] = round((clock()-start)*1000)
        if hasattr(c, "cache"):
            wait(lambda: len(c.cache.thumbs) + len(c.cache.failed) == len(paths))
            assert not c.cache.failed, c.cache.failed
            result["overview_ms"] = round((clock()-start)*1000)
            result["thumbnail_bytes"] = sum(i.sizeInBytes() for i in c.cache.thumbs.values())
            assert result["thumbnail_bytes"] <= c.cache.THUMB_BYTES
        keys = list(w.profiles)
        measure("resize", lambda i: w.resize(1290 + i % 2 * 10, 855 + i % 2 * 10))
        measure("zoom", lambda i: c.zoom_by(1.11 if i % 2 == 0 else 1/1.11))

        def pan(i):
            c.pan = QPointF(i % 2 * 12, i % 2 * 8)
            c.update()

        measure("pan", pan)
        measure("switch", lambda i: w.tree.select_key(keys[0 if i % 2 else -1]))
        c.fit()
        app.processEvents()
        w.select_artboard(False)
        left, shift = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier
        QTest.mousePress(c, left, shift, QPoint(2, 2))
        measure("selection_box", lambda i: QTest.mouseMove(
            c, QPoint(round(c.width() * (.55 + i * .015)), c.height() - 2)))
        start = clock()
        QTest.mouseRelease(c, left, shift, QPoint(c.width() - 2, c.height() - 2))
        app.processEvents()
        result["select_all_ms"] = round((clock()-start)*1000, 2)
        assert c.selected_boards == set(keys) == set(w.tree.selected_keys())
        assert w.tree.checked == set(keys) and all(row.selected for row in w.profiles.values())
        if hasattr(c, "cache"):
            result["detail_bytes"] = c.cache.detail_bytes
            assert c.cache.detail_bytes <= c.cache.DETAIL_BYTES
        return result
    finally:
        w.close()
        wait(lambda: w._closed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--large", type=int, default=0, help="Number of 320 MB RGBA TIFFs in the queue")
    parser.add_argument("--import-files", action="store_true", help="Use Add files instead of restoring profiles")
    args = parser.parse_args()
    if args.count < 2 or not 0 <= args.large <= args.count:
        parser.error("Need at least two files and 0 <= large <= count")
    if sys.platform == "win32" and os.getenv("QT_QPA_PLATFORM") == "offscreen":
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
    with tempfile.TemporaryDirectory() as path, patch.dict(os.environ, LOCALAPPDATA=path):
        print(json.dumps(benchmark(Path(path), args), indent=2))


if __name__ == "__main__":
    main()
