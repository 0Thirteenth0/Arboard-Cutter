"""Rulers along the top and the left of any canvas, and the guides that are dragged out of them.

The top ruler gives a guide that lies level, and the left one a guide that stands upright. Dragged back into its ruler, a
guide is gone. Stickies and Panels keep theirs with the job, so that they can be undone. The other pages put a `Guides`
over their canvas, which needs nothing from the canvas itself.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRegion
from PySide6.QtWidgets import QInputDialog, QWidget

from . import look

RULER = 20  # pixels
CATCH = 8  # pixels within which something is caught
REACH = 4  # pixels beside a guide where the mouse takes it
GUIDE, MET = QColor("#00b7c7"), QColor("#ff4fc3")
ACROSS, UPRIGHT = "y", "x"  # what the place of a guide counts along


def on_ruler(point):
    """Which guide a drag from here makes: "y" from the top ruler, "x" from the left one."""
    return ACROSS if point.y() < RULER <= point.x() else UPRIGHT if point.x() < RULER <= point.y() else None


def paint_rulers(p, view, zoom, origin, up=True):
    """Draw both rulers on a canvas. zoom is pixels for a millimetre, and origin is where they count from, on screen.

    They count to the right, and upwards or downwards.
    """
    step = 10.0 ** math.ceil(math.log10(60 / zoom))
    step = next((step / d for d in (5, 2) if step / d * zoom >= 60), step)
    small = step * zoom / 10
    wide, high = view.width(), view.height()
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.fillRect(QRectF(0, 0, wide, RULER), QColor(look.RULER))
    p.fillRect(QRectF(0, 0, RULER, high), QColor(look.RULER))
    font = QFont(view.font())
    font.setPixelSize(10)
    p.setFont(font)
    for across, zero, way, size in ((True, origin.x(), 1, wide), (False, origin.y(), -1 if up else 1, high)):
        p.setClipRect(QRectF(RULER, 0, wide, RULER) if across else QRectF(0, RULER, RULER, high))
        ends = sorted((way * (0 - zero) / small, way * (size - zero) / small))
        for n in range(math.floor(ends[0]) - 10, math.ceil(ends[1]) + 11):
            at, long = zero + way * n * small, RULER if n % 10 == 0 else 7 if n % 5 == 0 else 4
            p.setPen(QPen(QColor(look.DIM), 1))
            p.drawLine(QPointF(at, RULER - long), QPointF(at, RULER)) if across else p.drawLine(QPointF(RULER - long, at), QPointF(RULER, at))
            if n % 10 == 0:
                p.setPen(QColor(look.MUTED))
                p.save()
                p.translate(*((at + 3, 10) if across else (10, at - 3)))
                p.rotate(0 if across else -90)
                p.drawText(QPointF(0, 0), f"{n // 10 * step:g}")
                p.restore()
    p.setClipping(False)
    p.fillRect(QRectF(0, 0, RULER, RULER), QColor(look.BUTTON))
    p.restore()


class Guides(QWidget):
    """Rulers and guides over a canvas that has none of its own. It only looks at the mouse there, and takes what is its own.

    to_screen(x, y) gives the QPointF of a place in millimetres, and to_place(point) gives (x, y) of a point. zero() is the
    place that the rulers count from. up says whether y counts upwards. free(point) says whether a guide can be taken there,
    which it can't where a tool draws. unit() is what they count, when that is not always millimetres. Call update() when the view moves.
    """

    changed = Signal()  # there are other guides now
    turned = Signal()  # the rulers or the guides are shown or hidden
    said = Signal(str)

    def __init__(self, canvas, to_screen, to_place, zero=lambda: (0.0, 0.0), up=True, free=lambda _point: True, unit=lambda: "mm"):
        super().__init__(canvas)
        self.canvas, self.to_screen, self.to_place, self.zero, self.up, self.free = canvas, to_screen, to_place, zero, up, free
        self.unit = unit
        self.rows = []  # [("x" or "y", where in millimetres)]
        self.rulers = self.shown = True
        self.on = True  # off while there is nothing to measure
        self.held = None  # [axis, its number or None for a new one, where or None]
        self.over = False  # whether the mouse has the cursor from here
        self.met = []  # what a drag caught on
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(canvas.rect())
        canvas.installEventFilter(self)

    def inset(self):
        """What the rulers take at the top and the left."""
        return RULER if self.rulers and self.on else 0

    def turn(self, rulers=None, shown=None):
        self.rulers = self.rulers if rulers is None else rulers
        self.shown = self.shown if shown is None else shown
        self.update()
        self.turned.emit()

    def set_on(self, on):
        if on != self.on:
            self.on = on
            self.update()
            self.turned.emit()

    def zoom(self):
        a, b = self.to_screen(0, 0), self.to_screen(1, 0)
        return max(abs(b.x() - a.x()), 1e-9)

    def set_rows(self, rows):
        self.rows, self.held, self.met = [(axis, float(place)) for axis, place in rows], None, []
        self.update()

    def clear(self):
        self.set_rows(())
        self.changed.emit()

    def at(self, point):
        """The number of the guide under the mouse, or None."""
        for n in reversed(range(len(self.rows))) if self.shown and self.on else ():
            axis, place = self.rows[n]
            spot = self.to_screen(place, place)
            if abs(spot.x() - point.x() if axis == UPRIGHT else spot.y() - point.y()) <= REACH:
                return n
        return None

    def catch(self, box, keys=Qt.KeyboardModifier.NoModifier):
        """How far a box (x0, y0, x1, y1) in millimetres goes so that its sides or middle meet the guides. Ctrl leaves it."""
        by, self.met = [0.0, 0.0], []
        if self.shown and self.on and not keys & Qt.KeyboardModifier.ControlModifier:
            for n, axis in enumerate((UPRIGHT, ACROSS)):
                low, high = box[n], box[n + 2]
                steps = [(place - edge, place) for kind, place in self.rows if kind == axis for edge in (low, high, (low + high) / 2)]
                step, place = min(steps, key=lambda s: abs(s[0]), default=(math.inf, 0.0))
                if abs(step) * self.zoom() <= CATCH:
                    by[n] = step
                    self.met.append((axis, place))
        self.update()
        return tuple(by)

    # The mouse

    def eventFilter(self, _canvas, event):
        kind = event.type()
        if kind == QEvent.Type.Resize:
            self.setGeometry(self.canvas.rect())
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            return self._press(event.position())
        elif kind == QEvent.Type.MouseMove:
            return self._move(event.position(), event.buttons())
        elif kind == QEvent.Type.MouseButtonRelease and self.held and event.button() == Qt.MouseButton.LeftButton:
            self._drop()
            return True
        elif kind == QEvent.Type.MouseButtonRelease and self.met:  # what caught on them was let go
            self.met = []
            self.update()
        elif kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            point = event.position()
            if self.inset() and min(point.x(), point.y()) < RULER:
                return True
            if self.free(point) and (n := self.at(point)) is not None:
                self._ask(n)
                return True
        elif kind == QEvent.Type.KeyPress and self.held and event.key() == Qt.Key.Key_Escape:
            self.held = None
            self.update()
            return True
        elif kind == QEvent.Type.Leave:
            self._point(None)
        return False

    def _press(self, point):
        if self.inset() and min(point.x(), point.y()) < RULER:
            axis = on_ruler(point)
            if axis:
                self.shown = True
                self.held = [axis, None, None]
            return True
        if self.free(point) and (n := self.at(point)) is not None:
            self.held = [self.rows[n][0], n, self.rows[n][1]]
            return True
        return False

    def _move(self, point, buttons):
        if self.held is None:
            if not buttons:
                ruler = self.inset() and min(point.x(), point.y()) < RULER
                n = None if ruler or not self.free(point) else self.at(point)
                self._point("ruler" if ruler else self.rows[n][0] if n is not None else None)
                return self.over
            return False
        axis = self.held[0]
        n = 0 if axis == UPRIGHT else 1
        if (point.x() if n == 0 else point.y()) < self.inset() or not self.canvas.rect().contains(point.toPoint()):
            self.held[2] = None
            self.said.emit("Let go here to remove the guide.")
        else:
            zero = self.zero()[n]
            zoom = self.zoom()  # whole millimetres, or finer when they are large on screen
            place = round(self.to_place(point)[n] - zero, 0 if zoom < 4 else 1 if zoom < 20 else 2)
            self.held[2] = zero + place
            self.said.emit(f"Guide at {place + 0.0:g} {self.unit()}. Double-click it later to type an exact place.")
        self._point(axis)
        self.update()
        return True

    def _point(self, what):
        """Show with the cursor what a drag from here does, and give the canvas its own back."""
        shape = {None: None, "ruler": Qt.CursorShape.ArrowCursor, UPRIGHT: Qt.CursorShape.SplitHCursor, ACROSS: Qt.CursorShape.SplitVCursor}[what]
        if shape is not None:
            self.canvas.setCursor(shape)
        elif self.over:
            self.canvas.unsetCursor()
        self.over = shape is not None

    def _drop(self):
        (axis, number, place), self.held = self.held, None
        if number is not None:
            self.rows.pop(number)
        if place is not None:
            self.rows.insert(len(self.rows) if number is None else number, (axis, place))
        self.said.emit("")
        self.update()
        self.changed.emit()

    def _ask(self, number):
        self.held = None
        axis, place = self.rows[number]
        n = 0 if axis == UPRIGHT else 1
        zero = self.zero()[n]
        where = "to the right of" if n == 0 else "above" if self.up else "below"
        place, ok = QInputDialog.getDouble(self.canvas.window(), "Guide", f"Distance {where} the ruler's zero, in {self.unit()}", place - zero, -1e6, 1e6, 2)
        if ok:
            self.rows[number] = axis, place + zero
            self.update()
            self.changed.emit()

    def paintEvent(self, event):
        if not self.on:
            return
        p = QPainter(self)
        rows = [(axis, place, GUIDE) for n, (axis, place) in enumerate(self.rows) if self.shown and not (self.held and self.held[1] == n)]
        if self.held and self.held[2] is not None:
            rows.append((self.held[0], self.held[2], GUIDE))
        for axis, place, color in (*rows, *((axis, place, MET) for axis, place in self.met)):
            at = self.to_screen(place, place)
            p.setPen(QPen(color, 1))
            p.drawLine(*((QPointF(at.x(), 0), QPointF(at.x(), self.height())) if axis == UPRIGHT else (QPointF(0, at.y()), QPointF(self.width(), at.y()))))
        ruled = QRegion(0, 0, self.width(), RULER) + QRegion(0, 0, RULER, self.height())
        if self.rulers and event.region().intersects(ruled):  # drawing them takes longer than a small part of the canvas
            paint_rulers(p, self, self.zoom(), self.to_screen(*self.zero()), self.up)
