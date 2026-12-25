"""Moving around a canvas the way Artboard Cutter does, so that every page feels the same.

The wheel zooms around the pointer. Space or the middle button moves the view. A drag from an empty spot selects
with a box, and a drag on an object moves it. Where there is nothing to select, any drag moves the view.
A double-click on an empty spot shows everything. LIT has its own copy in lit/qt/navigation.py, because it also runs alone.
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPen

STEP = 1.12  # for each notch of the wheel
NEAREST, FARTHEST = 64.0, 0.25  # times the size at which everything fits
CLICK = 4  # pixels a click may wander


def box_between(a, b):
    """The selection box between two places on screen, never without a width or height."""
    box = QRectF(a, b).normalized()
    return QRectF(box.x(), box.y(), max(box.width(), 1.0), max(box.height(), 1.0))


def paint_box(p, box):
    p.setPen(QPen(QColor("#1f6feb"), 1))
    p.setBrush(QColor(31, 111, 235, 40))
    p.drawRect(box)


def animated():
    """Follows the Animation effects switch of Windows."""
    if sys.platform != "win32":
        return False
    on = ctypes.c_int()
    return bool(ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0) and on.value)


class Wheel(QVariantAnimation):
    """Zooms a canvas with the wheel, in a short glide.

    The canvas has a zoom, zoom_at(zoom, anchor) that keeps the anchor in place, and pan_by(step in pixels).
    It calls stop() before it changes the view in another way.
    """

    def __init__(self, canvas, low=FARTHEST, high=NEAREST):
        super().__init__(canvas)
        self.canvas, self.low, self.high = canvas, low, high
        self.goal, self.anchor = 1.0, QPointF()
        self.setDuration(86)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(self._frame)

    def turn(self, event):
        event.accept()
        pixels, modifiers = event.pixelDelta(), event.modifiers()
        if not pixels.isNull() and not modifiers & Qt.KeyboardModifier.ControlModifier:  # two fingers on a touchpad
            self.stop()
            self.canvas.pan_by(QPointF(pixels))
            return
        delta = event.angleDelta() if pixels.isNull() else pixels
        # Alt turns the wheel sideways. Without it, sideways is a tilted wheel, which does nothing.
        turned = delta.y() or (delta.x() if modifiers & Qt.KeyboardModifier.AltModifier else 0)
        if not turned:
            return
        running = self.state() == self.State.Running
        self.stop()
        start = self.canvas.zoom
        goal = (self.goal if running else start) * STEP ** max(-32.0, min(32.0, turned / 120))
        self.goal, self.anchor = max(self.low, min(self.high, goal)), event.position()
        if not pixels.isNull() or not animated():
            self.canvas.zoom_at(self.goal, self.anchor)
            return
        self.canvas.zoom_at(start + 0.22 * (self.goal - start), self.anchor)  # an answer before the first frame
        self.setStartValue(float(self.canvas.zoom))
        self.setEndValue(float(self.goal))
        self.start()

    def _frame(self, zoom):
        if self.state() == self.State.Running:  # setting the ends also reports a value
            self.canvas.zoom_at(zoom, self.anchor)


class Hand:
    """Space held down on a canvas. Goes before QWidget in the bases."""

    space = False

    def keyPressEvent(self, event):
        if event.key() != Qt.Key.Key_Space:
            super().keyPressEvent(event)
        elif not event.isAutoRepeat():
            self.space = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def keyReleaseEvent(self, event):
        if event.key() != Qt.Key.Key_Space:
            super().keyReleaseEvent(event)
        elif not event.isAutoRepeat():
            self.let_go()

    def focusOutEvent(self, event):
        self.let_go()
        super().focusOutEvent(event)

    def let_go(self):
        if self.space:
            self.space = False
            self.unsetCursor()
