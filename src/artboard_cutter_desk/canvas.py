"""The canvas between the bars, with guides that artboards, joints and pieces catch on."""

from __future__ import annotations

import math
from contextlib import contextmanager

from PySide6.QtCore import QPointF, QRectF, Signal

from src.artboard_cutter_ui.boards import BoardScene
from src.artboard_cutter_ui.canvas import Canvas
from src.artboard_cutter_ui.workspace import Navigator

from .guides import ACROSS, UPRIGHT


class Scene(BoardScene):
    """The artboards. Their middle goes back to 0, 0 after each change, but a guide stays where it is among them:
    its place is one here plus shift."""

    def __init__(self):
        super().__init__()
        self.shift = QPointF()
        self.corners = {}  # {artboard: its top left corner after the last change}
        self._arranging = False

    def _corners(self):
        if self.rects or len(self.boards) != 1:
            return {key: rect.topLeft() for key, rect in self.rects.items()}
        return {key: QPointF(-board.width / 2, -board.height / 2) for key, board in self.boards.items()}

    def arrange(self):
        before = self.corners
        self._arranging = True
        try:
            super().arrange()
        finally:
            self._arranging = False
        corners = self._corners()
        # The rows may begin elsewhere now. Guides keep to the first artboard that is still there.
        stays = next((key for key in corners if key in before), None)
        if stays is not None:
            self.shift = self.shift + before[stays] - corners[stays]
        self.corners = corners

    def recenter(self):
        middle = super().recenter()
        if not self._arranging:
            self.shift = self.shift + middle
            self.corners = self._corners()
        return middle

    @staticmethod
    def on_screen(canvas, rect):
        scale, origin = canvas.scale, canvas._center() + canvas.pan
        return QRectF(origin + rect.topLeft() * scale, rect.size() * scale)


class Map(Navigator):
    """The small map, clear of what floats at the edges."""

    def frame(self, c):
        frame = super().frame(c)
        return frame.translated(c.room.left(), -c.room.bottom()) if not frame.isEmpty() else frame


class DeskCanvas(Canvas):
    moved = Signal()  # what is on it is elsewhere on screen

    def __init__(self):
        super().__init__()
        self.scene = Scene()
        self.map = Map()
        self.own_rulers = False
        self.lines = None  # the Guides over it
        self._seen = None

    def set_covered(self, room):
        """What floats over the edges, as QMargins."""
        if room != self.room:
            filling = self.zoom == 1 and self.pan.isNull()
            before, scale = self._center() + self.pan, self.scale
            self.room = room
            if not filling:
                self.zoom *= scale / self.scale
                self.pan = before - self._center()
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        seen = self.scale, self._center() + self.pan, self.selected_boards, self.page_rect(), self.scene.revision
        if seen != self._seen:
            self._seen = seen
            self.moved.emit()

    def guide_lines(self):
        if self.lines is None or not (self.lines.shown and self.lines.on):
            return (), ()
        shift = self.scene.shift
        return (tuple(at - shift.x() for axis, at in self.lines.rows if axis == UPRIGHT),
                tuple(at - shift.y() for axis, at in self.lines.rows if axis == ACROSS))

    def catch_seam(self, place, by, modifiers):
        left = (self.page_rect().x() - self._center().x() - self.pan.x()) / self.scale + self.scene.shift.x() + self.options.bleed_mm
        at = left + place + by
        return by + self.lines.catch((at, math.inf, at, math.inf), modifiers)[0] if self.lines else by

    @contextmanager
    def still(self):
        """Nobody has seen the view before the window was on show, so until then everything fits."""
        if self._seen is None:
            yield
            self.fit()
        else:
            with super().still():
                yield
