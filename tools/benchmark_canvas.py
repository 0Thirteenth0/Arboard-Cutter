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
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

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
    if args.opengl:
        from PySide6.QtOpenGLWidgets import QOpenGLWidget

        class GLSurface(QOpenGLWidget):
            """Experimental only. Use the same painter on Qt's OpenGL framebuffer."""
            def initializeGL(self):
                self.renderer = self.context().functions().glGetString(0x1F01)  # GL_RENDERER

            def paintGL(self):
                canvas = self.parentWidget()
                canvas.paint_surface(self)
                canvas.frames += 1

    class Observed(window.Canvas):
        frames = 0
        gl = None

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if self.gl is not None:
                self.gl.setGeometry(self.rect())

        def update(self, *args):
            if self.gl is not None:
                return self.gl.update()
            return super().update(*args)

        def paintEvent(self, event):
            if self.gl is None:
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
    w.ask_save_changes = lambda: QMessageBox.StandardButton.Discard
    w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    w.resize(1300, 865)
    w.show()
    app.processEvents()
    c = w.canvas
    result = {"count": args.count, "large": args.large, "import_files": args.import_files,
              "platform": app.platformName(), "renderer": "QWidget", "dpr": c.devicePixelRatioF()}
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
            samples.append((clock() - start) * 1000)
        warm = samples[4:]
        result[name + "_ms"] = {"first": round(samples[0], 2), "median": round(median(warm), 2),
                                "p95": round(sorted(warm)[-2], 2), "max": round(max(samples), 2)}

    try:
        if args.opengl:
            c.gl = GLSurface(c)
            c.gl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            c.gl.setGeometry(c.rect())
            c.gl.lower()
            c.gl.show()
            app.processEvents()
            if not c.gl.isValid():
                raise RuntimeError("No valid OpenGL context on this Qt platform")
            result["renderer"] = c.gl.renderer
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

        middle = Qt.MouseButton.MiddleButton
        center = c.rect().center()

        def wheel(i):
            point = QPointF(center + QPoint(80, 30))
            event = QWheelEvent(point, c.mapToGlobal(point), QPoint(), QPoint(0, 120 if i < 14 else -120),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            app.sendEvent(c, event)

        c.fit()
        app.processEvents()
        measure("wheel", wheel)
        wait(lambda: c.motion.state() == c.motion.State.Stopped)
        assert abs(c.zoom - 1.) < .0001 and c.pan.manhattanLength() < .01
        c.fit()
        app.processEvents()
        QTest.mousePress(c, middle, pos=center)
        measure("pan", lambda i: QTest.mouseMove(c, center + QPoint(10 + i, 5 + i)))
        QTest.mouseRelease(c, middle, pos=center + QPoint(37, 32))
        c.fit()
        measure("switch", lambda i: w.tree.select_key(keys[0 if i % 2 else -1]))
        c.fit()
        app.processEvents()
        w.select_artboard(False)
        left, shift = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier

        def drag(name):
            key = next(k for k in c.scene.visible(c) if k != c.scene.active)
            start = c.scene.visible(c)[key].center().toPoint()
            original = c.scene.rects[key].topLeft()
            QTest.mousePress(c, left, pos=start)
            measure(name, lambda i: QTest.mouseMove(c, start + QPoint(10 + i, 5 + i)))
            assert c.scene.rects[key].topLeft() != original
            assert c.cancel_drag()
            QTest.mouseRelease(c, left, pos=start)
            assert c.scene.rects[key].topLeft() == original
            app.processEvents()

        drag("move")
        QTest.mousePress(c, left, shift, QPoint(2, 2))
        measure("selection_box", lambda i: QTest.mouseMove(
            c, QPoint(round(c.width() * (.55 + i * .015)), c.height() - 2)))
        start = clock()
        QTest.mouseRelease(c, left, shift, QPoint(c.width() - 2, c.height() - 2))
        app.processEvents()
        result["select_all_ms"] = round((clock()-start)*1000, 2)
        assert c.selected_boards == set(keys) == set(w.tree.selected_keys())
        assert w.tree.checked == set(keys) and all(row.selected for row in w.profiles.values())
        drag("move_all")
        result["canvas"] = [c.width(), c.height()]
        if args.proof or args.opengl:
            image = c.gl.grabFramebuffer() if args.opengl else c.grab().toImage()
            assert not image.isNull()
            if args.proof and not image.save(str(args.proof)):
                raise OSError(f"Could not write {args.proof}")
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
    parser.add_argument("--opengl", action="store_true", help="Test QOpenGLWidget in this benchmark process only")
    parser.add_argument("--proof", type=Path, help="Save a final canvas PNG to a new path")
    args = parser.parse_args()
    if args.proof and (args.proof.suffix.lower() != ".png" or args.proof.exists()):
        parser.error("Specify an unused PNG path for --proof")
    if args.count < 2 or not 0 <= args.large <= args.count:
        parser.error("Need at least two files and 0 <= large <= count")
    if sys.platform == "win32" and os.getenv("QT_QPA_PLATFORM") == "offscreen":
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
    with tempfile.TemporaryDirectory() as path, patch.dict(os.environ, LOCALAPPDATA=path):
        print(json.dumps(benchmark(Path(path), args), indent=2))


if __name__ == "__main__":
    main()
