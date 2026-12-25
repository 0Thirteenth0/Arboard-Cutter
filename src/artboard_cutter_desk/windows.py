"""The windows of a big canvas: lists, settings and other views that float over it.

A window has a home at the left, the right or the bottom of the canvas. Dragging its title puts it elsewhere, and a
double-click on the title takes it home. Its edges resize it. Places, sizes and what is open are kept between starts.
Stickies has its own in stickies/docking.py, which can be docked too.
"""

from __future__ import annotations

import json

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .floating import EDGE

LEFT, RIGHT, BOTTOM = "left", "right", "bottom"
LEAST = QSize(220, 120)
GRIP = 6  # the width of the edges that resize a window


def scrolled(inside, wide):
    """A widget in a scroll area that is as wide as needed and scrolls only up and down."""
    area = QScrollArea()
    area.setObjectName("clear")
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setMinimumWidth(wide)
    area.setWidget(inside)
    return area


class Title(QWidget):
    """The top of a window, to drag it by."""

    def __init__(self, window):
        super().__init__()
        self.window_, self.start = window, None
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("Drag to move this window. Double-click to put it back.")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.start = event.globalPosition().toPoint() - self.window_.pos()
            self.window_.raise_()

    def mouseMoveEvent(self, event):
        if self.start is not None:
            at = event.globalPosition().toPoint() - self.start
            if self.window_.spot is None and (at - self.window_.pos()).manhattanLength() < 6:
                return
            self.window_.spot = at.x(), at.y()
            self.window_.floats.place()

    def mouseReleaseEvent(self, _event):
        if self.start is not None:
            self.start = None
            self.window_.floats.keep()

    def mouseDoubleClickEvent(self, _event):
        self.start = self.window_.spot = self.window_.sized = None
        self.window_.floats.place()
        self.window_.floats.keep()


class Edge(QWidget):
    """An edge or corner of a window that resizes it."""

    def __init__(self, window, sides, cursor):
        super().__init__(window)
        self.window_, self.sides, self.start = window, sides, None
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        self.start = event.globalPosition().toPoint(), self.window_.geometry()

    def mouseMoveEvent(self, event):
        if not self.start:
            return
        by, box, least = event.globalPosition().toPoint() - self.start[0], QRect(self.start[1]), self.window_.least()
        if "l" in self.sides:
            box.setLeft(min(box.left() + by.x(), box.right() + 1 - least.width()))
        if "r" in self.sides:
            box.setRight(max(box.right() + by.x(), box.left() - 1 + least.width()))
        if "t" in self.sides:
            box.setTop(min(box.top() + by.y(), box.bottom() + 1 - least.height()))
        if "b" in self.sides:
            box.setBottom(max(box.bottom() + by.y(), box.top() - 1 + least.height()))
        window = self.window_
        window.sized = box.width(), box.height()
        # At home it keeps to its edge, so only the size counts there.
        if window.spot is not None:
            window.spot = box.x(), box.y()
        window.floats.place()

    def mouseReleaseEvent(self, _event):
        self.start = None
        self.window_.floats.keep()


class Float(QFrame):
    """One window. `body` fills it. `size` is what it wants, with a height of 0 for as much as its content needs."""

    def __init__(self, floats, name, title, body, home, size):
        super().__init__(floats.stage)
        self.setObjectName("float")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.floats, self.name, self.body, self.home, self.size_ = floats, name, body, home, size
        self.on = self.wanted = True  # open as far as the person decides, and whether there is something to show
        self.firm = 0  # the height it keeps when another window needs the room
        self.folded = False
        self.spot = self.sized = None  # where the person put it, and its size
        self.high = False  # one at the bottom that lies at the top for now, see keep_clear
        box = QVBoxLayout(self)
        box.setContentsMargins(1, 1, 1, 1)
        box.setSpacing(0)
        self.bar = Title(self)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(13, 7, 6, 5)
        self.title = QLabel(title)
        self.title.setObjectName("floatTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.title, 1)
        self.fold = QToolButton()
        self.fold.setObjectName("flat")
        self.fold.setCursor(Qt.CursorShape.ArrowCursor)
        self.fold.clicked.connect(lambda: floats.fold(name))
        row.addWidget(self.fold)
        self.row = row
        box.addWidget(self.bar)
        box.addWidget(body, 1)
        shape = Qt.CursorShape
        self.edges = [
            Edge(self, "l", shape.SizeHorCursor), Edge(self, "r", shape.SizeHorCursor), Edge(self, "t", shape.SizeVerCursor), Edge(self, "b", shape.SizeVerCursor),
            Edge(self, "lt", shape.SizeFDiagCursor), Edge(self, "rb", shape.SizeFDiagCursor), Edge(self, "rt", shape.SizeBDiagCursor), Edge(self, "lb", shape.SizeBDiagCursor),
        ]
        self.inside().installEventFilter(self)
        self.hide()

    def inside(self):
        return self.body.widget() if isinstance(self.body, QScrollArea) else self.body

    def eventFilter(self, _watched, event):
        """A window that is as tall as its content follows it, also when a line in it appears or wraps later."""
        if event.type() == QEvent.Type.LayoutRequest and not (self.sized or self.size_)[1]:
            self.floats.again.start()
        return False

    def least(self):
        return QSize(max(LEAST.width(), self.body.minimumSizeHint().width(), self.body.minimumWidth()) + 2, LEAST.height())

    def need(self):
        """The height that shows everything in it at its width."""
        inside = self.inside()
        wide = (self.sized or self.size_)[0] - 2
        layout = inside.layout()
        if layout is None:
            tall = inside.sizeHint().height()
        else:
            layout.activate()
            tall = layout.totalHeightForWidth(wide) if layout.hasHeightForWidth() else layout.totalSizeHint().height()
        return tall + self.bar.sizeHint().height() + 6

    def wants(self):
        wide, tall = self.sized or self.size_
        if self.folded:
            return QSize(wide, self.bar.sizeHint().height() + 2)
        return QSize(max(wide, self.least().width()), tall or self.need())

    def resizeEvent(self, _event):
        w, h, g, c = self.width(), self.height(), GRIP, 2 * GRIP
        for edge, box in zip(self.edges, (
            (0, c, g, h - 2 * c), (w - g, c, g, h - 2 * c), (c, 0, w - 2 * c, 4), (c, h - g, w - 2 * c, g),
            (0, 0, c, 4), (w - c, h - c, c, c), (w - c, 0, c, 4), (0, h - c, c, c),
        )):
            edge.setGeometry(*box)
            edge.setVisible(not self.folded)
            edge.raise_()


class Floats(QObject):
    """The windows over one stage, and their places."""

    changed = Signal()  # one was opened, closed or folded
    moved = Signal()  # the person put one elsewhere, or made it larger

    def __init__(self, stage, settings, key):
        super().__init__(stage)
        self.stage, self.settings, self.key = stage, settings, f"{key}/windows"
        self.windows = {}
        self.again = QTimer(self, singleShot=True, interval=0)
        self.again.timeout.connect(self.place)
        stage.resized.connect(self.place)
        try:
            self.kept = dict(json.loads(settings.value(self.key, "") or "{}"))
        except (ValueError, TypeError):
            self.kept = {}

    def add(self, name, title, body, home, size, on=True):
        window = self.windows[name] = Float(self, name, title, body, home, size)
        window.on = on
        try:
            kept = self.kept[name]
            spot, sized = (tuple(map(int, kept[part])) if kept[part] else None for part in ("spot", "size"))
            if all(pair is None or len(pair) == 2 for pair in (spot, sized)):
                window.on, window.folded, window.spot, window.sized = bool(kept["on"]), bool(kept["folded"]), spot, sized
        except (KeyError, TypeError, ValueError):
            pass
        return window

    def shown(self, name):
        window = self.windows[name]
        return window.on and window.wanted

    def show(self, name, on=True):
        """Open or close a window for the person, which is remembered."""
        window = self.windows[name]
        window.on = on
        if on:
            window.folded = False
            window.raise_()
        self.place()
        self.keep()
        self.changed.emit()

    def want(self, name, wanted, title=None):
        """Say whether a window has something to show now."""
        window = self.windows[name]
        if title is not None:
            window.title.setText(title)
        if wanted != window.wanted:
            window.wanted = wanted
            self.place()
            self.changed.emit()

    def fold(self, name):
        window = self.windows[name]
        window.folded = not window.folded
        self.place()
        self.keep()
        self.changed.emit()

    def reset(self):
        for window in self.windows.values():
            window.spot = window.sized = None
            window.folded = False
        self.place()
        self.keep()

    # Placing them

    def _at(self, home):
        return [w for w in self.windows.values() if w.home == home and w.spot is None and self.shown(w.name)]

    def place(self):
        """Give every window its place: those at the sides under each other, those at the bottom between them."""
        room = self.stage.free()
        if room.width() < 50 or room.height() < 50:
            return
        for window in self.windows.values():
            window.body.setVisible(not window.folded)
            window.fold.setText("+" if window.folded else "–")
            window.fold.setToolTip("Open this window" if window.folded else "Fold this window away")
            window.setVisible(self.shown(window.name))
        start, end = room.left(), room.right() + 1
        for home in (LEFT, RIGHT):
            here = self._at(home)
            if not here:
                continue
            sizes = [w.wants().boundedTo(room.size()) for w in here]
            free = room.height() - EDGE * (len(here) - 1)
            tall = self._shared([s.height() for s in sizes], free, [w.folded for w in here], [min(w.firm, int(free * 0.62)) for w in here])
            y = room.top()
            for window, size, height in zip(here, sizes, tall):
                window.setGeometry(room.left() if home == LEFT else room.right() + 1 - size.width(), y, size.width(), height)
                y += height + EDGE
            wide = max(s.width() for s in sizes)
            if home == LEFT:
                start += wide + EDGE
            else:
                end -= wide + EDGE
        for window in self._at(BOTTOM):
            size = window.wants()
            wide = min(size.width() if window.folded else window.sized[0] if window.sized else end - start, end - start)
            if wide < window.least().width():  # no room between them
                start, end = room.left(), room.right() + 1
                wide = min(size.width(), end - start)
            tall = min(size.height(), room.height())
            window.setGeometry(start, room.top() if window.high else room.bottom() + 1 - tall, wide, tall)
        for window in self.windows.values():
            if window.spot is not None and self.shown(window.name):
                size = window.wants().boundedTo(room.size())
                x = max(room.left(), min(window.spot[0], room.right() + 1 - size.width()))
                y = max(room.top(), min(window.spot[1], room.bottom() + 1 - size.height()))
                window.setGeometry(QRect(QPoint(x, y), size))

    def keep_clear(self, name, box):
        """Move a window from the bottom to the top when it would hide what it is about, unless it would hide that at the top too."""
        window, room = self.windows[name], self.stage.free()
        tall = min(window.wants().height(), room.height())
        low, high = (QRect(room.left(), y, room.width(), tall) for y in (room.bottom() + 1 - tall, room.top()))
        window.high = box is not None and low.intersects(box) and not high.intersects(box)

    @staticmethod
    def _shared(wanted, room, fixed, firm=()):
        """Heights that fit into the room. When there is too little, the tallest ones give up most, but none goes below what it holds on to."""
        tall, firm = list(wanted), list(firm) or [0] * len(wanted)
        while sum(tall) > room:
            open_ = [n for n in range(len(tall)) if not fixed[n] and tall[n] > firm[n]]
            if not open_:
                break
            most = max(tall[n] for n in open_)
            top = [n for n in open_ if tall[n] == most]
            below = max((tall[n] for n in open_ if tall[n] < most), default=0)
            cut = min(most - below, *(most - firm[n] for n in top), -(-(sum(tall) - room) // len(top)))
            for n in top:
                tall[n] -= cut
        return tall

    def covered(self, coming=()):
        """How much of the canvas the windows at home cover at the left, right and bottom.

        coming: windows that will have something to show soon, so that the view needn't change when they open.
        """
        out = {LEFT: 0, RIGHT: 0, BOTTOM: 0}
        for name, window in self.windows.items():
            if window.on and (window.wanted or name in coming) and window.spot is None and not window.folded:
                wide, tall = window.sized or window.size_
                out[window.home] = max(out[window.home], (tall if window.home == BOTTOM else max(wide, window.least().width())) + EDGE)
        return out[LEFT], out[RIGHT], out[BOTTOM]

    def keep(self):
        self.settings.setValue(self.key, json.dumps({
            name: {"on": w.on, "folded": w.folded, "spot": w.spot, "size": w.sized} for name, w in self.windows.items()
        }))
        self.moved.emit()
