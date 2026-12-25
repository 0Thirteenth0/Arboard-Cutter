"""Short-lived screen layers and alignment helpers. No print coordinates are edited."""
from __future__ import annotations

from bisect import bisect_left
from math import ceil, sqrt

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QRegion

from .glow import REACH as GLOW


def bounds(rects):
    result = QRectF()
    for rect in rects:
        result = result.united(rect)
    return result


REACH = 8  # pixels within which artboards catch on each other, the same on every page of Boothworks


class Alignment:
    """Index stationary edges once on pickup. Snap the group as a rigid rectangle."""

    def __init__(self, rects, moving, across=(), down=()):
        """across and down are more places to catch on, along x and along y."""
        self.start = bounds(rects[k] for k in moving)
        fixed = [r for k, r in rects.items() if k not in moving]
        self.x = sorted({v for r in fixed for v in (r.left(), r.center().x(), r.right())} | set(across))
        self.y = sorted({v for r in fixed for v in (r.top(), r.center().y(), r.bottom())} | set(down))
        self.neighbors = fixed
        self.lines = []
        self.label = ""
        self.offset = QPointF()

    @staticmethod
    def closest(values, points, tolerance):
        best, guide = tolerance, None
        for point in points:
            i = bisect_left(values, point)
            for v in values[max(0, i-1):i+1]:
                if abs(v - point) < abs(best):
                    best, guide = v - point, v
        return (best if guide is not None else 0.), guide

    def move(self, delta, scale, snap):
        box = self.start.translated(delta)
        self.lines = []
        if snap:
            dx, x = self.closest(self.x, (box.left(), box.right(), box.center().x()), REACH / scale)
            dy, y = self.closest(self.y, (box.top(), box.bottom(), box.center().y()), REACH / scale)
            if x is not None:
                self.lines.append((True, x))
            if y is not None:
                self.lines.append((False, y))
            delta += QPointF(dx, dy)
            box.translate(dx, dy)
        self.offset = delta
        self.label = f"ΔX {delta.x():+.1f}   ΔY {delta.y():+.1f} mm"
        if self.lines:
            # Distance along the axis perpendicular to an alignment guide.
            gap = self.gap(box)
            if gap is not None:
                self.label += f"    Gap {gap:.1f} mm"
        return delta

    def gap(self, box):
        smallest = None
        for r in self.neighbors:
            x = max(box.left() - r.right(), r.left() - box.right())
            y = max(box.top() - r.bottom(), r.top() - box.bottom())
            if min(x, y) <= 0 <= max(x, y):
                smallest = min(smallest, max(x, y)) if smallest is not None else max(x, y)
        return smallest

    def badge(self, c, press):
        point = press.start + self.offset * c.scale
        w = c.fontMetrics().horizontalAdvance(self.label) + 20
        return QRectF(max(3, min(c.width()-w-3, point.x()+15)),
                      max(3, min(c.height()-32, point.y()+18)), w, 27)

    def damage(self, c, press):
        """Include the title, glow, guides and floating measurements in drag repaints."""
        origin = c._center() + c.pan
        scale = c.scale
        box = QRectF(origin + (self.start.topLeft()+self.offset)*scale, self.start.size()*scale)
        clipped = box.adjusted(-GLOW, -30, GLOW, GLOW).intersected(QRectF(c.rect()))
        area = QRegion(clipped.toAlignedRect())
        area |= self.badge(c, press).adjusted(-2, -2, 2, 2).toAlignedRect()
        for vertical, value in self.lines:
            if vertical:
                line = QRectF(origin.x()+value*scale-2, 0, 4, c.height())
            else:
                line = QRectF(0, origin.y()+value*scale-2, c.width(), 4)
            area |= line.intersected(QRectF(c.rect())).toAlignedRect()
        return area

    def paint(self, c, p, press):
        origin = c._center() + c.pan
        scale = c.scale
        p.save()
        p.setPen(QPen(QColor("#ff91d5"), 1, Qt.PenStyle.DashLine))
        for vertical, value in self.lines:
            if vertical:
                x = origin.x() + value * scale
                p.drawLine(QLineF(x, 0, x, c.height()))
            else:
                y = origin.y() + value * scale
                p.drawLine(QLineF(0, y, c.width(), y))
        badge = self.badge(c, press)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#282828"))
        p.setPen(QColor("#454545"))
        p.drawRoundedRect(badge, 6, 6)
        p.setPen(QColor("#ffffff"))
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, self.label)
        p.restore()


class MotionLayer:
    """Bounded overscan for short camera moves. Rebuild before a cached edge enters view."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.pixmap = None
        self.key = None

    def paint(self, c, painter, key, draw, offset=None):
        pad = min(192, max(c.width(), c.height()) // 6)
        area = QRectF(c.rect()).adjusted(-pad, -pad, pad, pad)
        # Cap the temporary surface even on a 4K monitor. Resting frames always
        # draw from the original previews at the screen's full pixel density.
        dpr = min(c.devicePixelRatioF(), sqrt(7_950_000 / (area.width()*area.height())))
        w, h = ceil(area.width()*dpr), ceil(area.height()*dpr)
        if w*h > 8_000_000:
            return False
        origin = c._center() + c.pan
        if offset is not None:
            origin += offset * c.scale
        signature = (key, dpr, w, h)
        if self.pixmap is not None and self.key == signature:
            ratio = c.scale / self.scale
            target = QRectF(origin + (area.topLeft() - self.origin)*ratio, area.size()*ratio)
            if .78 < ratio < 1.32 and target.contains(QRectF(c.rect())):
                painter.drawPixmap(target, self.pixmap, QRectF(self.pixmap.rect()))
                return True
        self.clear()
        image = QPixmap(w, h)
        if image.isNull():
            return False
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as layer:
            layer.translate(-area.topLeft())
            draw(layer, area)
        self.key, self.origin, self.scale, self.pixmap = signature, origin, c.scale, image
        painter.drawPixmap(area, image, QRectF(image.rect()))
        return True


class Navigator:
    """A tiny world map, independent of the detailed artwork cache."""

    def __init__(self):
        self.enabled = False
        self.dragging = False
        self.snapshot = None

    def frame(self, c):
        if not self.enabled or not c.scene.multi or c.height() < 116 or c.width() < 480:
            return QRectF()
        if c.height() < 210:
            return QRectF(10, c.height() - 82, 118, 72)
        return QRectF(14, c.height() - 128, 184, 112)

    @staticmethod
    def ratio(frame, scene):
        return min((frame.width()-18)/scene.width, (frame.height()-18)/scene.height)

    def center_on(self, c, pos):
        frame = self.frame(c)
        if not frame.isEmpty():
            c._view(c.zoom, (frame.center()-pos)*(c.scale/self.ratio(frame, c.scene)))

    def paint(self, c, p):
        frame = self.frame(c)
        if frame.isEmpty():
            return
        scale = self.ratio(frame, c.scene)
        key = (c.scene.revision, c.selected_boards, c.devicePixelRatioF(), frame.size())
        if self.snapshot != key:
            self.snapshot = key
            self.image = QPixmap((frame.size()*c.devicePixelRatioF()).toSize())
            self.image.setDevicePixelRatio(c.devicePixelRatioF())
            self.image.fill(QColor("#141414"))
            with QPainter(self.image) as canvas:
                for k in c.scene.rects:
                    rect = c.scene.rect(k, scale, frame.center()-frame.topLeft())
                    canvas.fillRect(rect, QColor("#5eb5ff" if k in c.selected_boards else "#6a6a6a"))
        p.save()
        p.drawPixmap(frame.topLeft(), self.image)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QColor("#6a6a6a"))
        p.drawRect(frame)
        p.setClipRect(frame.adjusted(1, 1, -1, -1))
        view = QRectF(c.rect())
        ratio = scale / c.scale
        origin = frame.center() - (c._center()+c.pan)*ratio
        p.setBrush(QColor(184, 225, 255, 28))
        p.setPen(QPen(QColor("#e9f6ff"), 1.5))
        p.drawRect(QRectF(origin, view.size()*ratio))
        p.restore()
