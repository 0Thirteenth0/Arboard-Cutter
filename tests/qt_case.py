"""Isolated, event-driven Qt test windows with strict callback error handling."""
import logging
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_ui.window import Studio


def desktop_application():
    # The Windows offscreen platform has no system font discovery of its own.
    # Without an explicit directory it measures every letter as a square.
    if sys.platform == "win32" and os.getenv("QT_QPA_PLATFORM") == "offscreen":
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
    app = QApplication.instance() or QApplication([])
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    return app


class DesktopCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = desktop_application()

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root / "state")))
        logger = logging.getLogger("isolated-export")
        self.enterContext(patch.object(logger, "handlers", [logging.NullHandler()]))
        self.enterContext(patch.object(logger, "propagate", False))
        self.enterContext(patch("src.artboard_cutter_core.export.get_logger", return_value=logger))
        self.errors, self.messages, self.windows = [], [], []
        self.enterContext(patch.object(sys, "excepthook", lambda kind, error, tb: self.errors.append(error)))
        # As on Linux: lights and breathing glows would get into pictures. Tests of what moves turn it on.
        self.enterContext(patch("src.artboard_cutter_ui.canvas.client_animation_enabled", return_value=False))
        self.addCleanup(self._cleanup)
        self.source = self.png("Wall")
        self.out = self.root / "prints"
        self.w = self.open_window()
        self.w.set_directory(self.out)

    def open_window(self):
        w = Studio()
        self.windows.append(w)
        w.message = lambda title, text, **kw: self.messages.append((title, text)) or kw.get("question", False)
        w.ask_save_changes = lambda: QMessageBox.StandardButton.Discard
        w.show()
        self.app.processEvents()
        return w

    def png(self, name):
        path = self.root / (name + ".png")
        Image.new("RGB", (98, 47), (111, 83, 202)).save(path)
        return path

    def row(self, path=None, **changes):
        p, = create_artwork_profiles(path or self.source)
        p.panel_widths, p.height_mm, p.dpi, p.selected = "18 18", "18", "72", True
        for key, value in changes.items():
            setattr(p, key, value)
        p.apply_export_mode_rules()
        return p

    def wait(self, predicate=None, window=None):
        w = window or self.w
        if predicate is None:
            predicate = lambda: not w.workers.pending and not w._exporting and not w.job_busy
        end = time.monotonic() + 12
        while True:
            self.app.processEvents()
            if self.errors:
                raise self.errors.pop(0)
            if predicate():
                self.app.processEvents()
                return
            if time.monotonic() > end:
                self.fail(f"Qt timeout. State: {w.status.toolTip()}. Messages: {self.messages[-3:]}")
            time.sleep(.002)

    def queue(self, *profiles):
        self.w.replace_queue(list(profiles or [self.row()]))
        self.wait()
        return list(self.w.profiles)

    def _cleanup(self):
        for w in self.windows:
            self.wait(window=w)
            if not w._closed:
                w.close()
            self.wait(lambda window=w: window._closed, w)
            w.deleteLater()
        # These tests pump events without app.exec(). Explicitly drain deferred
        # deletions so later tests don't restyle every previously closed window.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        if self.errors:
            raise self.errors[0]
