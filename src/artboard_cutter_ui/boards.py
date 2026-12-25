"""Physical artboard placement and painting. Scene positions never enter a print job."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import accumulate

from PySide6.QtCore import QLineF, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from src.artboard_cutter_core.batch import validate_profile
from src.artboard_cutter_core.cuts import build_layout
from src.artboard_cutter_core.layout import format_panel_label, parse_widths_list

from .cut_canvas import draw_sheets
from .glow import REACH
from .workspace import Alignment


@dataclass
class BoardPress:
    """A canvas gesture stays provisional until the left button is released."""
    key: str | None
    part: str
    start: QPointF
    origins: dict[str, QPointF] = field(default_factory=dict)
    box: QRectF | None = None
    hits: frozenset[str] = frozenset()
    add: bool = False  # the box adds to the selection instead of replacing it
    alignment: Alignment | None = None
    outlines: dict[str, QRectF] = field(default_factory=dict)


@dataclass
class Board:
    width: float
    height: float
    bleed: float
    seams: tuple
    dimensions: str
    valid: bool = True
    sheets: tuple | None = None

    def cut_sheets(self, profile):
        if self.sheets is None:
            try:
                v = validate_profile(profile, preview=True)
                sheets, _, _ = build_layout(v.widths_mm, v.height_mm, v.bleed_mm, v.overlap_mm,
                                             v.overlap_mode, v.cuts)
                self.sheets = tuple(sheets)
            except (ValueError, OverflowError):
                # Invalid drafts can still be selected for correction.
                self.sheets = ()
        return self.sheets

    @classmethod
    def from_profile(cls, profile):
        try:
            widths = parse_widths_list(profile.panel_widths)
            w, h, b = sum(widths), float(profile.height_mm), profile.active_bleed_mm if profile.bleed_mm else 0.0
            if (not widths or min(widths) <= 0 or min(w, h) <= 0 or b < 0
                    or not math.isfinite(w + h + 2 * b)):
                raise ValueError
            return cls.create(widths, h, b)
        except (ValueError, OverflowError):
            # A draft or missing file still needs a selectable location.
            return cls(1, 1, 0, (), "Check size", False)

    @classmethod
    def create(cls, widths, height, bleed):
        width = sum(widths)
        dims = f"{format_panel_label(width)} × {format_panel_label(height)} mm"
        return cls(width + 2 * bleed, height + 2 * bleed, bleed,
                   tuple(accumulate(widths[:-1], initial=bleed))[1:], dims)


def overlapping(rects):
    """Whether any two artboards cover each other."""
    active = []
    for rect in sorted(rects.values(), key=QRectF.x):
        active = [r for r in active if r.right() > rect.x()]
        if any(r.intersects(rect) for r in active):
            return True
        active.append(rect)
    return False


class BoardScene:
    """Queue order, a common mm scale and a single camera for the whole job."""

    def __init__(self):
        self.profiles = {}
        self.active = None
        self.boards = {}
        self.rects = {}
        self.levels = {}  # {artboard: "warning" or "severe"}
        self.exported = frozenset()  # artboards that didn't change since they were exported
        self.width = self.height = 1.
        self.gap = 0.
        self.revision = 0
        self.columns = None  # of the grid, kept when only a size changes
        self.held = {}  # {artboard: its corner} since one was removed, those that undo can bring back included

    @property
    def multi(self):
        return len(self.boards) > 1

    def glow(self, key):
        """A warning comes first, also after an export."""
        return self.levels.get(key) or ("done" if key in self.exported else "regular")

    def sync(self, profiles):
        self.profiles = profiles
        if self.boards.keys() == profiles.keys():
            return
        self._hold(profiles)
        self.boards = {k: self.boards.get(k) or Board.from_profile(p) for k, p in profiles.items()}
        self.arrange()

    def _hold(self, profiles):
        """After a removal the others keep their places, and undo puts it back in its own."""
        self.columns = None
        spots = {k: r.topLeft() for k, r in self.rects.items()}
        by = next((spots[k] - self.held[k] for k in spots if k in self.held), QPointF())
        spots = {**{k: spot + by for k, spot in self.held.items()}, **spots}
        self.held = spots if profiles.keys() <= spots.keys() else {}

    def rearrange(self):
        """Put them in a fresh grid."""
        self.columns, self.held = None, {}
        self.arrange()

    def update_active(self, opts, panels):
        if self.active not in self.boards:
            return
        old = self.boards[self.active]
        new = Board.create(opts.widths_mm, opts.height_mm, opts.bleed_mm)
        if opts.cuts:
            new.sheets = tuple(panels)
        self.boards[self.active] = new
        if (old.width, old.height, old.valid) != (new.width, new.height, new.valid):
            self.arrange()

    def update_boards(self, keys):
        """Measure several artboards again after their size changed."""
        self.boards.update({k: Board.from_profile(self.profiles[k]) for k in keys if k in self.boards})
        self.arrange()

    def arrange(self):
        self.revision += 1
        self.rects.clear()
        if not self.multi:
            return
        # Choose the row length that uses a landscape workspace best. Keeping
        # positions in mm means a window resize never reorders the boards.
        valid = [b for b in self.boards.values() if b.valid]
        avg_w = sum(b.width for b in valid) / len(valid) if valid else 1.
        avg_h = sum(b.height for b in valid) / len(valid) if valid else 1.
        sizes = [(k, b.width, b.height) if b.valid else (k, avg_w, avg_h) for k, b in self.boards.items()]
        n = len(sizes)
        gap_x, self.gap = avg_w * .095, avg_h * (.24 if n <= 9 else .48)
        if any(p.canvas_position is not None for p in self.profiles.values()):
            for key, w, h in sizes:
                pos = self.profiles[key].canvas_position
                if pos is not None:
                    self.rects[key] = QRectF(*pos, w, h)
            bounds = self.bounds()
            x = bounds.right() + gap_x
            for key, w, h in sizes:
                if key not in self.rects:
                    self.rects[key] = QRectF(x, bounds.top(), w, h)
                    x += gap_x + w
            self.recenter()
            return
        if self.boards.keys() <= self.held.keys():
            self.rects.update({key: QRectF(self.held[key], QSizeF(w, h)) for key, w, h in sizes})
            if not overlapping(self.rects):
                bounds = self.bounds()
                self.width, self.height = bounds.width(), bounds.height()
                for rect in self.rects.values():
                    rect.translate(-bounds.center())
                return
            self.held = {}
            self.rects.clear()
        ideal = round(math.sqrt(n * 1.8 * (avg_h + self.gap) / (avg_w + gap_x)))
        best = math.inf
        for cols in [self.columns] if self.columns else sorted({1, n, *(max(1, min(n, ideal + i)) for i in range(-2, 3))}):
            rows = [sizes[i:i + cols] for i in range(0, n, cols)]
            widths = [sum(w for _, w, _ in row) + gap_x * (len(row)-1) for row in rows]
            heights = [max(h for _, _, h in row) for row in rows]
            w, h = max(widths), sum(heights) + self.gap * (len(rows)-1)
            score = max(w / 1.8, h)
            if score < best:
                best = score
                layout, columns = (rows, widths, heights), cols
                self.width, self.height = w, h
        self.columns = columns
        y = -self.height / 2
        for row, width, height in zip(*layout, strict=True):
            x = -width / 2
            for key, w, h in row:
                self.rects[key] = QRectF(x, y, w, h)
                x += w + gap_x
            y += height + self.gap

    def bounds(self):
        area = QRectF()
        for rect in self.rects.values():
            area = area.united(rect)
        return area

    def recenter(self):
        self.revision += 1
        bounds = self.bounds()
        self.width, self.height = bounds.width(), bounds.height()
        center = bounds.center()
        for key, rect in self.rects.items():
            rect.translate(-center)
            self.profiles[key].canvas_position = (rect.x(), rect.y())
        return center

    def rect(self, key, scale, center):
        r = self.rects[key]
        return QRectF(center.x() + r.x()*scale, center.y() + r.y()*scale,
                      r.width()*scale, r.height()*scale)

    def intersecting(self, canvas, area):
        """Test artwork bounds at the current zoom without loading any previews."""
        if not self.multi:
            if (self.active and canvas.options and not canvas.image.isNull()
                    and canvas.page_rect().intersects(area)):
                yield self.active
            return
        scale, center = canvas.scale, canvas._center() + canvas.pan
        world = QRectF((area.topLeft()-center)/scale, (area.bottomRight()-center)/scale)
        for key, rect in self.rects.items():
            if world.intersects(rect):
                yield key

    def visible(self, canvas, area=None):
        if not self.multi:
            return {}
        scale, center = canvas.scale, canvas._center() + canvas.pan
        viewport = (area or QRectF(canvas.rect())).adjusted(-REACH, -REACH, REACH, 30)
        visible = {key: self.rect(key, scale, center) for key in self.intersecting(canvas, viewport)}
        if self.active in visible:
            visible[self.active] = visible.pop(self.active)
        return visible

    def header(self, box, scale):
        if box.width() < 19 or self.gap * scale < 16:
            return QRectF()
        h = min(23., self.gap * scale - 2)
        return QRectF(box.x(), box.y() - h - 1, box.width(), h)

    def hit(self, canvas, pos):
        if not self.multi:
            if self.active and canvas.options and not canvas.image.isNull() and canvas.page_rect().contains(pos):
                return self.active, "art"
        else:
            scale = canvas.scale
            # Keep the same label padding and stacking order as the painter.
            visible = self.visible(canvas, QRectF(pos.x() - 1, pos.y() - 1, 2, 2))
            for key, rect in reversed(visible.items()):
                if rect.contains(pos):
                    return key, "art"
                header = self.header(rect, scale)
                if header.contains(pos):
                    return key, "name"
        return None

    @staticmethod
    def _label_font(canvas, painter):
        font = QFont(canvas.font())
        font.setPixelSize(12)
        painter.setFont(font)
        return painter.fontMetrics()

    def draw_labels(self, canvas, painter, visible, dirty):
        metrics, scale, highlighted = self._label_font(canvas, painter), canvas.scale, canvas.highlighted_boards
        for key, box in visible.items():
            header = self.header(box, scale)
            if not header.isEmpty() and dirty.intersects(header.toAlignedRect()):
                self._label(painter, metrics, header, self.profiles[key], self.boards[key], key in highlighted)

    def draw(self, canvas, painter, visible, *, moving=False, dirty=None, everything=True):
        """dirty is the only part of the canvas that is painted, if not all of it. Glows and labels are only drawn with everything."""
        cache = canvas.cache
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not moving)
        metrics = self._label_font(canvas, painter)
        scale = canvas.scale
        highlighted = canvas.kept_boards if moving else canvas.highlighted_boards
        if dirty is not None:
            visible = {key: box for key, box in visible.items()
                       if dirty.intersects(box.adjusted(-REACH, -30, REACH, REACH).toAlignedRect())}
        touched = lambda box: dirty is None or dirty.intersects(box.toAlignedRect())
        first, allowed = canvas.effects.chosen(), canvas.effects.allowed
        for key, box in sorted(visible.items(), key=lambda item: item[0] in self.levels) if everything else ():  # warnings over the others
            canvas.effects.draw(painter, key, box, self.glow(key), key in first, key in highlighted, allowed)
        for key, box in visible.items():
            b, profile = self.boards[key], self.profiles[key]
            current = key == self.active
            selected = key in highlighted
            header = self.header(box, scale)
            if box.width() >= 56 and box.height() >= 30:
                painter.fillRect(box.adjusted(1, 3, 2, 4), QColor(0, 0, 0, 48))
                painter.fillRect(box.adjusted(0, 1, 1, 2), QColor(0, 0, 0, 67))
            if everything and not header.isEmpty() and touched(header):
                self._label(painter, metrics, header, profile, b, selected)
            if selected:
                painter.setPen(QPen(QColor("#80cdff"), 2))
                painter.drawRect(box.adjusted(-2, -2, 2, 2))
            elif key == canvas.hovered_board and not moving:
                painter.setPen(QPen(QColor("#95b7d0"), 1))
                painter.drawRect(box.adjusted(-1, -1, 1, 1))
            if current and canvas.options and not canvas.image.isNull():
                continue
            if not touched(box):
                continue
            thumb = cache.thumbnail(key)
            if not moving and max(box.width(), box.height()) > cache.edge:
                thumb = cache.details[key][0] if key in cache.details else cache.refined.get(key) or thumb
            if thumb is None:
                painter.fillRect(box, QColor("#3c3c3c"))
                if box.width() > 66 and box.height() > 20:
                    painter.setPen(QColor("#ededed"))
                    painter.drawText(box, Qt.AlignmentFlag.AlignCenter,
                                     "Unavailable" if key in cache.failed else "Loading…")
                continue
            painter.drawImage(box, thumb)
            if not b.valid or min(box.width(), box.height()) < 16:
                continue
            if profile.cuts:
                sheets = b.cut_sheets(profile)
                if sheets:
                    draw_sheets(painter, box, scale, sheets, canvas.guides)
            elif canvas.guides:
                painter.setPen(QPen(QColor(225, 245, 255, 195), 1))
                last = -math.inf
                for seam in b.seams:
                    x = box.x() + seam * scale
                    if x-last >= 3:
                        painter.drawLine(QLineF(x, box.top(), x, box.bottom()))
                        last = x
        painter.restore()

    @staticmethod
    def _label(p, metrics, rect, profile, board, selected):
        p.setPen(QColor("#8bdaff" if selected else "#ededed"))
        text = rect.adjusted(0, 0, -1, 0)
        name = profile.file_name
        if text.width() > metrics.horizontalAdvance(name + board.dimensions) + 24:
            p.drawText(text, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, board.dimensions)
        p.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, int(text.width())))
