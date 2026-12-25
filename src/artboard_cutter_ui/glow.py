"""The glow around every artboard, the light that runs around it, and the trail of light that it leaves behind while it moves."""
from __future__ import annotations

from collections import deque
from functools import lru_cache
from math import ceil, pi, sin
from time import perf_counter

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QImage, QLinearGradient, QPainter, QPen, QPolygonF

# Work to be exported, work that was exported, a warning and a serious problem.
GLOWS = {"regular": "#2f86ff", "done": "#35d07f", "warning": "#ffc83d", "severe": "#ff4b4b"}
RINGS = 9
SPREADS = 32  # sizes of a glow that breathes
NEAR, CLEAR = 2, 5  # pixels from an artboard to its glow, without and with the selection outline between them
REACH = CLEAR + 15 + 2  # nothing of a glow is further out than this


@lru_cache(maxsize=512)
def _frame(level, start, dpr, wide):
    """A glow around an artboard of 2 x 2 pixels. Its corners and sides are used for all sizes."""
    side = 2 * REACH + 2
    image = QImage(ceil(side * dpr), ceil(side * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    box = QRectF(REACH, REACH, 2, 2)
    color = QColor(GLOWS[level])
    with QPainter(image) as p:
        p.scale(dpr, dpr)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for step in range(RINGS, -1, -1):
            color.setAlpha(255 if step == 0 else round(150 * (1 - step / 10) ** 1.6))
            p.setPen(QPen(color, 2.5 if step == 0 else 1.5 * max(1, wide)))
            out = start + step * wide
            p.drawRoundedRect(box.adjusted(-out, -out, out, out), step * wide + 2, step * wide + 2)
    return image


def draw_glow(painter, box, level, selected=False, spread=None):
    """A line around an artboard, fading outwards. It stays clear of the selection outline.

    spread is how far it is breathed out, from 0 to 1. It is put together from a small picture, because drawing the lines for hundreds of artboards takes too long.
    """
    dpr = painter.device().devicePixelRatioF()
    image = _frame(level, CLEAR if selected else NEAR, dpr,
                   1. if spread is None else .7 + .9 * round(spread * SPREADS) / SPREADS)
    size, corner = image.width(), int(REACH * dpr)

    def snap(value):
        return round(value * dpr) / dpr

    reach = corner / dpr
    left, right, top, bottom = snap(box.left()), snap(box.right()), snap(box.top()), snap(box.bottom())
    xs = ((left - reach, reach, 0, corner), (left, right - left, corner, 1), (right, reach, size - corner, corner))
    ys = ((top - reach, reach, 0, corner), (top, bottom - top, corner, 1), (bottom, reach, size - corner, corner))
    for i, (x, w, sx, sw) in enumerate(xs):
        for j, (y, h, sy, sh) in enumerate(ys):
            if (i, j) != (1, 1) and w > 0 and h > 0:
                painter.drawImage(QRectF(x, y, w, h), image, QRectF(sx, sy, sw, sh))


BEAM = 260.  # pixels of a glow that are brighter than the rest, or less around a small artboard


def beam(t):
    """How bright a light is along its length, from 0 to 1: soft at both ends."""
    return sin(pi * t) ** 2 if 0 < t < 1 else 0.


@lru_cache(maxsize=16)
def _bright(level, start, dpr):
    """The same as _frame where the light is."""
    side = 2 * REACH + 2
    image = QImage(ceil(side * dpr), ceil(side * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    box = QRectF(REACH, REACH, 2, 2)
    color = QColor(GLOWS[level])

    def whiter(share, alpha):
        return QColor(*(round(v + (255 - v) * share) for v in color.getRgb()[:3]), alpha)

    with QPainter(image) as p:
        p.scale(dpr, dpr)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for step in range(RINGS + 2, 0, -1):
            p.setPen(QPen(whiter(.3 * (1 - step / 12) ** 2, round(235 * (1 - step / 12) ** 1.7)), 1.6))
            out = start + step
            p.drawRoundedRect(box.adjusted(-out, -out, out, out), step + 2, step + 2)
        p.setPen(QPen(whiter(.6, 255), 2.6))
        p.drawRoundedRect(box.adjusted(-start, -start, start, start), 2, 2)
    return image


def _corner(selected):
    return 1.5 * ((CLEAR if selected else NEAR) + 4)


def around(box, selected=False):
    """How long the way of a light around a box is, in pixels."""
    return 2 * (box.width() + box.height()) + 4 * _corner(selected)


def _way(box, place, selected):
    """The pieces of the way around a box that a light covers now: (which piece, its length, from, to, where its front is).

    The pieces are the top, the corner after it, the right side and so on. A corner is a little way of its own,
    so the light runs around it as fast as along the sides.
    """
    lengths = [box.width(), _corner(selected), box.height(), _corner(selected)] * 2
    whole = sum(lengths)
    long = min(BEAM, round(whole * .4))
    front, begin = place * whole, 0.
    for i, length in enumerate(lengths):
        for head in (front, front + whole):  # its tail can still be before the beginning
            low, high = max(begin, head - long), min(begin + length, head)
            if high > low:
                yield i, length, low - begin, high - begin, head - begin, long
        begin += length


def _piece(box, i, length, low, high):
    """Where a piece of the way is on screen."""
    left, top, right, bottom, r = box.left(), box.top(), box.right(), box.bottom(), REACH
    if i % 2:
        x, y = ((right, top - r), (right, bottom), (left - r, bottom), (left - r, top - r))[i // 2]
        return QRectF(x, y, r, r)
    return (QRectF(left + low, top - r, high - low, r), QRectF(right, top + low, r, high - low),
            QRectF(right - high, bottom, high - low, r), QRectF(left - r, bottom - high, r, high - low))[i // 2]


def light_area(box, place, selected=False):
    """What a light covers. place says how far around the box it is, from 0 to 1."""
    return [_piece(box, i, length, low, high) for i, length, low, high, _head, _long in _way(box, place, selected)]


@lru_cache(maxsize=256)
def _stretch(level, start, dpr, side, long):
    """A whole light along the top, right, bottom or left side of a box."""
    bright = _bright(level, start, dpr)
    size, corner = bright.width(), int(REACH * dpr)
    far, whole = size - corner, ceil(long * dpr)
    source = ((corner, 0, 1, corner), (far, corner, corner, 1), (corner, far, 1, corner), (0, corner, corner, 1))[side]
    image = QImage(*((corner, whole) if side % 2 else (whole, corner)), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    fill = QLinearGradient(0, 0, *((0, whole) if side % 2 else (whole, 0)))
    for n in range(17):
        fill.setColorAt(n / 16, QColor(0, 0, 0, round(255 * beam(n / 16))))
    _faded(image, bright, source, fill)
    return image


@lru_cache(maxsize=2048)
def _turn(level, start, dpr, side, long, length, head):
    """What is seen of a light at the corner after a side, when its front is that far into it."""
    bright, corner = _bright(level, start, dpr), int(REACH * dpr)
    far = bright.width() - corner
    image = QImage(corner, corner, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    # Around the corner of the box, which is a corner of this square. Angles go counterclockwise from the right.
    x, y, begin = ((0, corner, 90), (0, 0, 0), (corner, 0, 270), (corner, corner, 180))[side]
    fill = QConicalGradient(x, y, begin - 90)
    stops = [(.25 * (1 - n / 6), beam((head - length * n / 6) / long)) for n in range(7)]
    for at, strength in (*stops, (.26, stops[0][1]), (.6, stops[0][1]), (.61, stops[-1][1]), (1, stops[-1][1])):
        fill.setColorAt(at, QColor(0, 0, 0, round(255 * strength)))
    _faded(image, bright, (*((far, 0), (far, far), (0, far), (0, 0))[side], corner, corner), fill)
    return image


def _faded(image, bright, source, fill):
    with QPainter(image) as p:
        p.drawImage(QRectF(image.rect()), bright, QRectF(*source))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.fillRect(image.rect(), fill)


def draw_light(painter, box, level, place, selected=False, strength=1.):
    """Part of the glow gets brighter, softly at both ends, so it doesn't step from pixel to pixel."""
    dpr = painter.device().devicePixelRatioF()
    start = CLEAR if selected else NEAR
    corner = int(REACH * dpr)
    # On whole pixels, as in draw_glow.
    snap = lambda value: round(value * dpr) / dpr
    box = QRectF(QPointF(snap(box.left()), snap(box.top())), QPointF(snap(box.right()), snap(box.bottom())))
    view = painter.clipBoundingRect() if painter.hasClipping() else QRectF(painter.viewport())
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setOpacity(strength)
    for i, length, low, high, head, long in _way(box, place, selected):
        target, side = _piece(box, i, length, low, high), i // 2
        if not target.intersects(view):
            continue
        if i % 2:
            image = _turn(level, start, dpr, side, long, length, round(head * 2) / 2)
            painter.drawImage(target, image)
            continue
        # The same picture for its whole way along a side. It lies between pixels, which makes its movement even.
        image = _stretch(level, start, dpr, side, long)
        a = (low - (head - long) if side < 2 else head - high) * dpr
        wide = (high - low) * dpr
        painter.drawImage(target, image, QRectF(0, a, corner, wide) if side % 2 else QRectF(a, 0, wide, corner))
    painter.restore()


def _swept(box, a, b):
    """What a box covers on its way from one offset to another."""
    first, last = box.translated(a), box.translated(b)
    if isinstance(box, QPolygonF):
        return _hull([*first, *last])
    if (b.x() - a.x()) * (b.y() - a.y()) >= 0:
        if b.x() < a.x() or b.y() < a.y():
            first, last = last, first
        return QPolygonF([first.topLeft(), first.topRight(), last.topRight(),
                          last.bottomRight(), last.bottomLeft(), first.bottomLeft()])
    if b.x() < a.x():
        first, last = last, first
    return QPolygonF([first.topLeft(), last.topLeft(), last.topRight(),
                      last.bottomRight(), first.bottomRight(), first.bottomLeft()])


def _hull(points):
    """The convex outline around points."""
    points = sorted({(p.x(), p.y()) for p in points})
    turn = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    found = []
    for way in (points, points[::-1]):
        side = []
        for p in way:
            while len(side) > 1 and turn(side[-2], side[-1], p) <= 0:
                side.pop()
            side.append(p)
        found += side[:-1]
    return QPolygonF([QPointF(*p) for p in found])


class Trail:
    """Where artboards were in the last moments. Nothing is kept from one frame to the next except those places,
    so nothing can stay behind on the canvas."""

    LIFE = .28  # seconds
    STEPS = 36
    SHAPES = 160  # at most in one frame: with many artboards, each has fewer steps
    COARSE = 4  # drawn this much smaller and enlarged, which is fast and softens it
    STRENGTH = 125

    def __init__(self):
        self.clear()

    def clear(self):
        self.boxes = []  # (rectangle or outline on screen where it began, its color)
        self.view = None  # the zoom and place of the canvas that they belong to
        self.places = deque()  # (time, offset)

    @property
    def offset(self):
        return self.places[-1][1] if self.places else QPointF()

    def begin(self, boxes, view):
        """boxes holds rectangles, or outlines as a QPolygonF, with their glows."""
        self.clear()
        self.boxes = [(_hull(box) if isinstance(box, QPolygonF) else box.adjusted(-NEAR, -NEAR, NEAR, NEAR), QColor(GLOWS[level])) for box, level in boxes]
        self.view = view
        if self.boxes:
            self.places.append((perf_counter(), QPointF()))

    def move(self, offset, now=None):
        if not self.boxes or offset == self.offset:
            return
        now = perf_counter() if now is None else now
        when, last = self.places[-1]
        if now - when > .04:  # it rested there until just now
            self.places.append((now - .016, last))
        self.places.append((now, QPointF(offset)))
        while len(self.places) > 2 and self.places[1][0] < now - self.LIFE:
            self.places.popleft()

    def alive(self, now=None):
        now = perf_counter() if now is None else now
        return len(self.places) > 1 and now - self.places[-1][0] < self.LIFE

    def area(self):
        """All that it may cover now."""
        if len(self.places) < 2:
            return QRectF()
        xs, ys = [o.x() for _, o in self.places], [o.y() for _, o in self.places]
        whole = QRectF()
        for box, _ in self.boxes:
            whole = whole.united(box.boundingRect() if isinstance(box, QPolygonF) else box)
        edge = 2 * self.COARSE
        return whole.adjusted(min(xs) - edge, min(ys) - edge, max(xs) + edge, max(ys) + edge)

    def _offsets(self, times):
        """The places at several times, the earliest first."""
        places = iter(self.places)
        (t0, a), (t1, b) = next(places), next(places)
        for t in times:
            while t > t1 and (following := next(places, None)) is not None:
                (t0, a), (t1, b) = (t1, b), following
            yield a + (b - a) * max(0., min(1., (t - t0) / (t1 - t0) if t1 > t0 else 1.))

    @staticmethod
    def _smooth(offsets):
        """Without the small jumps of a mouse that snaps to other artboards on its way."""
        smooth = []
        for i in range(len(offsets)):
            wide = min(3, i, len(offsets) - 1 - i)
            near = offsets[i - wide:i + wide + 1]
            smooth.append(QPointF(sum(o.x() for o in near) / len(near), sum(o.y() for o in near) / len(near)))
        return smooth

    def paint(self, painter, screen, now=None):
        now = perf_counter() if now is None else now
        if not self.alive(now):
            return
        area = self.area().intersected(screen).toAlignedRect()
        if area.isEmpty():
            return
        fine = 1 / self.COARSE
        image = QImage(ceil(area.width() * fine), ceil(area.height() * fine), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        steps = max(1, min(self.STEPS, self.SHAPES // len(self.boxes)))
        ages = [1 - i / steps for i in range(steps + 1)]
        offsets = self._smooth(list(self._offsets([now - age * self.LIFE for age in ages])))
        with QPainter(image) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.scale(fine, fine)
            p.translate(-area.topLeft())
            # The latest replaces what is below it, so it fades evenly and never adds up.
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            for age, a, b in zip(ages, offsets, offsets[1:]):
                if a == b:
                    continue
                alpha = round(self.STRENGTH * (1 - age + .5 / steps) ** 1.7)
                for box, color in self.boxes:
                    color.setAlpha(alpha)
                    p.setBrush(color)
                    p.drawPolygon(_swept(box, a, b))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(QRectF(QPointF(area.topLeft()), QRectF(image.rect()).size() * self.COARSE), image)
        painter.restore()
