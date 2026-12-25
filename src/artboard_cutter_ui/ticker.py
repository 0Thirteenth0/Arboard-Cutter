"""The clock behind glows that move while nothing else does: warnings breathe, and a light runs around everything else.

Every canvas in Boothworks with glows uses this one, so that they look the same and none of them takes much time.
"""
from __future__ import annotations

from math import cos, pi
from time import perf_counter

from PySide6.QtCore import QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap, QRegion

from .glow import REACH, SPREADS, around, draw_glow, draw_light, light_area

BREATH = 3.  # seconds
FIRST, OTHERS = 260., 90.  # pixels in a second that a light travels: around what is chosen, and around all else
DIM = .6  # how bright the light of all else is
LIGHTS = 12  # how many chosen ones may have the fast light
MOST = 60  # when more of the others are in sight, their glows stand still
FRAME = 16  # milliseconds between two frames, or more: drawing them never takes more than a SHARE of the time
SHARE = 1 / 5  # of the time in which nobody does anything, because it stops for every drag, zoom and export
GOAL = FRAME * SHARE / 1000  # seconds that one frame should take, so as many of the others move in it as fit
SLOWEST = 50  # with frames that far apart it would only stutter, so the glows stand still
ROUND = .13  # the same for the others, in seconds from one step of theirs to the next
REST = 10.  # seconds until it tries again, or much longer when only the others were too many
BREATHING = ("warning", "severe")


class Ticker(QObject):
    """Repaints only the thin strips where a glow changes. What lies there besides glows is kept in a picture, so
    that a frame draws nothing but the glows.

    Its clock stands still while the canvas is busy, so that nothing jumps when a drag begins or ends.
    A canvas says what glows with rows, and when to wait with busy and exporting.
    """

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.on = True
        self.clock = 0.
        self.places = {}  # how far around each one its light is, from 0 to 1, so that zooming doesn't move it along
        self.sizes = {}  # how far the glow of each warning was spread out when it was drawn last, from 0 to 1
        self.still = False  # whether the others stand still
        self.batch = 4.  # how many of the others move in one frame
        self.cost = 0.  # seconds for a frame
        self._layer = QPixmap()  # what lies over the glows, for as far as it isn't stale
        self._stale = QRegion()
        self._frame = None  # the region of a frame while it is painted
        self._rows = ()
        self._moved = {}  # when each one of the others moved last, on the clock
        self._rest, self._many = 0., 0  # until when they stand still, if there are at least so many
        self._slow = 0  # how many frames in a row their steps were too far apart
        self._late = 0  # how many frames in a row took too long
        self._last = 0.
        self.timer = QTimer(self, singleShot=True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)

    # What a canvas says

    def rows(self):
        """[(its name, box on screen, its glow, whether it is one of the first, whether it has a selection outline)]"""
        return ()

    def animated(self):
        """Whether anything may move, which Windows has a switch for."""
        return True

    def busy(self):
        """Whether something is dragged or the view moves."""
        return False

    def exporting(self):
        return False

    def more(self):
        """What else looks different at another time of the clock."""
        return QRegion()

    def paint_desk(self, painter):
        """What lies below the glows."""

    def paint_rest(self, painter, region):
        """What lies above the glows, at least within a region. Without text, which looks a little thinner in a picture."""

    def paint_text(self, painter, region):
        """The text above that."""

    # What it makes of that

    def paint(self, painter, region):
        """Paint a frame of the glows. Returns False when the canvas must paint itself, because more than that changed."""
        if self._frame is None or not (region - self._frame).isEmpty():
            self._stale += region
            return False
        self.paint_desk(painter)
        for name, box, level, first, selected in self._rows:
            if region.intersects(box.adjusted(-REACH, -REACH, REACH, REACH).toAlignedRect()):
                self.draw(painter, name, box, level, first, selected, True)
        painter.drawPixmap(0, 0, self._layer)
        self.paint_text(painter, region)
        return True

    def _keep(self, region):
        """Bring the picture of what lies over the glows up to date there. Returns whether there is one."""
        c, dpr = self.canvas, self.canvas.devicePixelRatioF()
        if dpr != int(dpr):  # it wouldn't fit the pixels of the screen
            return False
        if self._layer.size() != c.size() * dpr:
            self._layer = QPixmap(c.size() * dpr)
            self._layer.setDevicePixelRatio(dpr)
            self._layer.fill(Qt.GlobalColor.transparent)
            self._stale = QRegion(c.rect())
        stale = self._stale & region
        if not stale.isEmpty():
            with QPainter(self._layer) as p:
                p.setClipRegion(stale)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                p.fillRect(c.rect(), Qt.GlobalColor.transparent)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                self.paint_rest(p, stale)
            self._stale -= stale
        return True

    @property
    def allowed(self):
        return self.on and self.animated()

    def _paused(self):
        return not self.allowed or self.exporting() or QGuiApplication.applicationState() != Qt.ApplicationState.ApplicationActive

    def set_on(self, on):
        self.on = on
        self.canvas.update()
        self.wake()

    def wake(self):
        if self.canvas.isVisible() and not self.timer.isActive():
            self.timer.start(FRAME)

    @staticmethod
    def first(chosen, most):
        """The ones with the fast light: the chosen ones, or when that are too many those in most."""
        return set(chosen) if len(chosen) <= LIGHTS else set(most) & set(chosen)

    def size(self):
        """How far the glow of a warning is spread out now, from 0 to 1. It has few sizes, so it stays the same for some frames."""
        # It begins a third of the way, where the glow is as large as a still one.
        return round((.5 - .5 * cos(2 * pi * (self.clock / BREATH + .195))) * SPREADS) / SPREADS

    def look(self, name, level, first, allowed=None):
        """(how far its glow is spread out or None, where its light is from 0 to 1 or None). allowed saves asking for it again."""
        if not (self.allowed if allowed is None else allowed):
            return None, None
        if level in BREATHING:
            return self.sizes.get(name), None
        return None, self._place(name) if first or not self.still else None

    def _place(self, name):
        return self.places.setdefault(name, len(self.places) * .618 % 1)  # they don't all begin at the same corner

    def draw(self, painter, name, box, level, first, selected, allowed=None):
        spread, place = self.look(name, level, first, allowed)
        draw_glow(painter, box, level, selected, spread)
        if place is not None:
            draw_light(painter, box, level, place, selected, 1. if first else DIM)

    def zone(self, rows):
        """Where glows that move are now."""
        region = QRegion()
        for name, box, level, first, selected in rows:
            spread, place = self.look(name, level, first, True)
            if spread is not None:
                region += QRegion(box.adjusted(-REACH, -REACH, REACH, REACH).toAlignedRect()) - QRegion(box.adjusted(1, 1, -1, -1).toRect())
            elif place is not None:
                for piece in light_area(box, place, selected):
                    region += piece.toAlignedRect()
        return region & self.canvas.rect()

    def _turns(self, rows):
        """Which glows move in this frame: the first ones always, and those of the others that waited longest."""
        now, size, waiting = self.clock, self.size(), []
        first = [row for row in rows if row[3] and row[2] not in BREATHING]
        others = [row for row in rows if not row[3] or row[2] in BREATHING]
        still = len(others) > MOST or self._rest > self._last and len(others) >= self._many
        if still != self.still:
            self.still = still
            self._slow = 0
            self.canvas.update()
        if not still:
            waiting = [row for row in others if row[2] not in BREATHING or self.sizes.get(row[0]) != size]
            waiting.sort(key=lambda row: self._moved.get(row[0], 0.))
            waiting = waiting[:int(self.batch)]
        return first, waiting, len(others)

    def _step(self, first, others, passed):
        size = self.size()
        for name, box, level, fast, selected in (*first, *others):
            if level in BREATHING:
                self.sizes[name] = size
            else:
                step = FIRST * passed if fast else OTHERS * min(.2, self.clock - self._moved.get(name, self.clock))
                self.places[name] = (self._place(name) + step / around(box, selected)) % 1
            self._moved[name] = self.clock

    def tick(self):
        c = self.canvas
        if not c.isVisible():
            return
        now = perf_counter()
        passed, self._last = min(.1, now - self._last), now
        if self._paused():
            self.timer.start(500)
            return
        if self.busy():
            self.timer.start(100)
            return
        screen = QRectF(c.rect())
        rows = self.rows()
        there = {row[0] for row in rows}
        self.places, self.sizes, self._moved = ({k: v for k, v in kept.items() if k in there} for kept in (self.places, self.sizes, self._moved))
        rows = [row for row in rows if row[1].adjusted(-REACH, -REACH, REACH, REACH).intersects(screen)]
        region = self.more()
        self._stale += region
        self.clock += passed
        first, others, count = self._turns(rows)
        moving = first + others
        region += self.zone(moving)
        self._step(first, others, passed)
        self._stale += self.more()
        region += self.zone(moving) + self.more()
        if region.isEmpty():
            self.timer.start(FRAME if count and not self.still else 100)
            return
        self._rows = sorted(rows, key=lambda row: row[2] in BREATHING)  # warnings over the others
        self._frame = region if self._keep(region) else None
        try:
            c.repaint(region)
        finally:
            self._frame = None
        took = perf_counter() - now
        self.cost = took if not self.cost else .8 * self.cost + .2 * took
        wait = max(1, FRAME - round(took * 1000), round(self.cost * 1000 / SHARE))
        self._pace(wait, len(others), count)
        self._late = self._late + 1 if wait > SLOWEST else 0
        if self._late > 9:  # one slow frame can be the fault of something else
            wait, self._late = round(REST * 1000), 0
        self.timer.start(wait)

    def _pace(self, wait, moved, count):
        """Move as many of the others in a frame as there is time for, and none when that is too few to look smooth."""
        if not moved:
            return
        if self.cost > GOAL:
            self.batch = max(1., self.batch * .95)
        elif moved >= int(self.batch):
            self.batch = min(MOST, self.batch + .5)
        self._slow = self._slow + 1 if count / int(self.batch) * (wait / 1000 + self.cost) > ROUND else 0
        if self._slow > 120:
            self._rest, self._many = perf_counter() + 12 * REST, count
            self.cost = 0.
