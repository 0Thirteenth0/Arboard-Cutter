"""Memory-bounded preview images. Only the GUI thread owns the cache and scheduling."""

from collections import OrderedDict
from math import isqrt
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QTimer

from .backend import load_document
from .canvas import preview_image
from .render_process import large_source


class PreviewCache:
    THUMB_BYTES = 64 * 1024**2
    DETAIL_BYTES = 128 * 1024**2

    def __init__(self, studio):
        self.studio = studio
        self.thumbs = {}
        self.details = OrderedDict()
        self.detail_bytes = 0
        self.failed = set()
        self.wanted = ()
        self.edge = 320
        self.pending = None
        self.timer = QTimer(studio, singleShot=True)
        self.timer.timeout.connect(self.start)
        self.refresh = QTimer(studio, singleShot=True, interval=45)
        self.refresh.timeout.connect(studio.canvas.update)

    def sync(self):
        live = self.studio.profiles.keys()
        for key in self.thumbs.keys() - live:
            del self.thumbs[key]
        for key in self.details.keys() - live:
            self._remove_detail(key)
        self.failed.intersection_update(live)
        if self.pending and self.pending[0] not in live:
            self.cancel()
        # Budget a square image for each possible row, allowing for rounding
        # when the PDF rasterizer maps non-integral page bounds to pixels.
        # Include the backlog to avoid repeatedly resampling every existing
        # thumbnail as successive batches from a large drop arrive.
        count = max(1, len(live) + len(self.studio.pending))
        edge = max(1, min(320, isqrt(self.THUMB_BYTES // (4 * count)) - 2))
        if edge < self.edge:
            for key, image in self.thumbs.items():
                self.thumbs[key] = self._small(image, edge)
        self.edge = edge
        if len(live) < 2:
            self.wanted = ()
            self.cancel()

    @staticmethod
    def _small(image, edge):
        if max(image.width(), image.height()) <= edge:
            return image
        return image.scaled(edge, edge, Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)

    def _remove_detail(self, key):
        if key in self.details:
            self.detail_bytes -= self.details.pop(key)[0].sizeInBytes()

    def lookup(self, key):
        if key in self.details:
            self.details.move_to_end(key)
            return self.details[key]
        return None

    def remember(self, key, image, page):
        self.failed.discard(key)
        self.thumbs[key] = self._small(image, self.edge)
        self._remove_detail(key)
        self.details[key] = image, page
        self.detail_bytes += image.sizeInBytes()
        while self.detail_bytes > self.DETAIL_BYTES:
            self._remove_detail(next(iter(self.details)))

    def invalidate(self, key):
        if self.pending and self.pending[0] == key:
            self.cancel()
        self._remove_detail(key)
        self.thumbs.pop(key, None)
        self.failed.discard(key)
        self.studio.canvas.update()

    def fail(self, key):
        self.invalidate(key)
        self.failed.add(key)

    def thumbnail(self, key):
        return self.thumbs.get(key)

    def request(self, visible):
        wanted = tuple(visible)
        if wanted != self.wanted:
            self.wanted = wanted
            if self.pending and self.pending[0] not in visible:
                self.cancel()
        if not self.pending and not self.timer.isActive():
            self.timer.start(0)

    def cancel(self):
        self.timer.stop()
        if self.pending:
            self.pending[1].set()

    def start(self):
        w = self.studio
        if (self.pending or w.busy or w._closing or w.current_preview or not w.canvas.isVisible()
                or not w.canvas.scene.multi):
            return
        key = next((k for k in self.wanted if k in w.profiles and k != w.active
                    and k not in self.thumbs and k not in self.failed), None)
        if key is None:
            return
        profile = w.profiles[key]
        path, index, edge = Path(profile.file_path), profile.source_page_index, self.edge
        cancel = Event()
        self.pending = key, cancel

        def read():
            if large_source(path):
                image = w.workers.renderer.call("thumbnail", path, index, edge, cancelled=cancel.is_set)
            else:
                image = load_document(path, index, preview_only=True, max_pixels=edge, cancelled=cancel.is_set).image
            return preview_image(image)

        def finished(image, error):
            self.pending = None
            if not w._closing and not cancel.is_set() and w.profiles.get(key) is profile and key != w.active:
                if error:
                    self.fail(key)
                    w.log(f"[WARN] Thumbnail unavailable for {path}: {error}")
                else:
                    self.thumbs[key] = self._small(image, self.edge)
                if not self.refresh.isActive():
                    self.refresh.start()
            self.start()

        w.workers.start(read, finished)
