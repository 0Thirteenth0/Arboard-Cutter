"""Canvas interactions in finished artwork coordinates. Preview zoom only affects hit distances."""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen

from src.artboard_cutter_core.cuts import EPS, Cuts, Piece, build_layout, panel_labels
from src.artboard_cutter_core.layout import format_panel_label as mm


@dataclass(frozen=True)
class Gesture:
    index: int
    handle: str
    start: tuple[float, float]
    cuts: Cuts


def _point(canvas, pos):
    delta = (pos - canvas.page_rect().topLeft()) / canvas.scale
    b = canvas.options.bleed_mm
    return delta.x() - b, delta.y() - b


def hit_test(canvas, pos):
    if not canvas.editable or not canvas.guides or not canvas.isEnabled() or canvas.image.isNull():
        return None
    opts = canvas.options
    cuts = opts.cuts
    x, y = _point(canvas, pos)
    radius = 6 / canvas.scale
    pieces = (cuts.screen,) if cuts.screen else cuts.pieces
    order = sorted(range(len(pieces)), key=lambda i: i != canvas.selected)
    for i in order:
        p = pieces[i]
        if p.x - radius <= x <= p.right + radius and p.y - radius <= y <= p.bottom + radius:
            dx, dy = min(radius, p.width / 4), min(radius, p.height / 4)
            action = "l" if abs(x - p.x) < dx else "r" if abs(x - p.right) < dx else ""
            action += "t" if abs(y - p.y) < dy else "b" if abs(y - p.bottom) < dy else ""
            if action or (p.x <= x <= p.right and p.y <= y <= p.bottom):
                return i, action or "move"
    if 0 <= x <= sum(opts.widths_mm) and 0 <= y <= opts.height_mm:
        return -1, "draw"
    return None


def cursor(hit):
    if hit is None:
        return Qt.CursorShape.ArrowCursor
    h = hit[1]
    if h == "move":
        return Qt.CursorShape.SizeAllCursor
    if h == "draw":
        return Qt.CursorShape.CrossCursor
    if len(h) == 2:
        return Qt.CursorShape.SizeFDiagCursor if h in ("lt", "rb") else Qt.CursorShape.SizeBDiagCursor
    return Qt.CursorShape.SizeHorCursor if h in ("l", "r") else Qt.CursorShape.SizeVerCursor


def begin(canvas, pos, hit):
    i, handle = hit
    if i >= 0:
        canvas.pieceSelected.emit(i)
    # The first click opens the artboard. Clicks after that choose its pieces.
    canvas.piece_picked = canvas.inspector_open and not canvas.options.cuts.screen
    canvas.cut_drag = Gesture(i, handle, _point(canvas, pos), canvas.options.cuts)
    canvas._drag_layout = canvas.options
    canvas.setCursor(cursor(hit))


def _snap(start, end, targets, tolerance, low, high):
    offsets = (t - v for v in (start, end) for t in targets)
    return min(
        (d for d in offsets if abs(d) <= tolerance and start + d >= low - EPS and end + d <= high + EPS),
        key=abs,
        default=0,
    )


def _axis(a, b, da, limit, targets, tolerance, handle_a, handle_b, moving, margin):
    lo, hi = margin, limit - margin
    if moving:
        delta = min(hi - b, max(lo - a, da))
        delta += _snap(a + delta, b + delta, targets, tolerance, lo, hi)
        return a + delta, b + delta
    if handle_a:
        a = max(lo, min(hi, a + da))
        a += _snap(a, a, targets, tolerance, lo, hi)
    if handle_b:
        b = max(lo, min(hi, b + da))
        b += _snap(b, b, targets, tolerance, lo, hi)
    return a, b


def _follow(p, old, new, handle):
    """Move a common divider of matching rows/columns without resizing the whole artboard."""
    if abs(p.x - old.x) <= EPS and abs(p.width - old.width) <= EPS:
        if handle == "b" and abs(p.y - old.bottom) <= EPS:
            return replace(p, y=new.bottom, height=p.bottom - new.bottom)
        if handle == "t" and abs(p.bottom - old.y) <= EPS:
            return replace(p, height=new.y - p.y)
    if abs(p.y - old.y) <= EPS and abs(p.height - old.height) <= EPS:
        if handle == "r" and abs(p.x - old.right) <= EPS:
            return replace(p, x=new.right, width=p.right - new.right)
        if handle == "l" and abs(p.right - old.x) <= EPS:
            return replace(p, width=new.x - p.x)
    return p


def proposal(gesture, point, size, tolerance, guides=((), ())):
    i, handle, (sx, sy), cuts = gesture.index, gesture.handle, gesture.start, gesture.cuts
    x, y = point
    w, h = size
    others = [p for j, p in enumerate(cuts.pieces) if j != i]
    xs = [0, w, *(v for p in others for v in (p.x, p.right)), *guides[0]]
    ys = [0, h, *(v for p in others for v in (p.y, p.bottom)), *guides[1]]
    margin = min(1, w / 10, h / 10) if cuts.screen else 0
    if handle == "draw":
        x, y = max(margin, min(w - margin, x)), max(margin, min(h - margin, y))
        sx = max(margin, min(w - margin, sx))
        sy = max(margin, min(h - margin, sy))
        left, right = sorted(
            (
                sx + _snap(sx, sx, xs, tolerance, margin, w - margin),
                x + _snap(x, x, xs, tolerance, margin, w - margin),
            )
        )
        top, bottom = sorted(
            (
                sy + _snap(sy, sy, ys, tolerance, margin, h - margin),
                y + _snap(y, y, ys, tolerance, margin, h - margin),
            )
        )
        if min(right - left, bottom - top) <= EPS:
            return None
        p = Piece(left, top, right - left, bottom - top, anchor=4 if cuts.screen else 0)
        if cuts.screen:
            return Cuts(screen=p), 0
        return Cuts(pieces=(*cuts.pieces, replace(p, group=cuts.pieces[-1].group + 1))), len(cuts.pieces)
    old = cuts.screen or cuts.pieces[i]
    left, right = _axis(
        old.x, old.right, x - sx, w, xs, tolerance, "l" in handle, "r" in handle, handle == "move", margin
    )
    top, bottom = _axis(
        old.y, old.bottom, y - sy, h, ys, tolerance, "t" in handle, "b" in handle, handle == "move", margin
    )
    new = replace(old, x=left, y=top, width=right - left, height=bottom - top)
    if cuts.screen or len(handle) != 1 or not tolerance:
        return cuts.changed(i, new), i
    pieces = tuple(new if j == i else _follow(p, old, new, handle) for j, p in enumerate(cuts.pieces))
    return Cuts(pieces=pieces), i


def move(canvas, event):
    opts = canvas.options
    if not canvas.guides or not canvas.editable or opts is not canvas._drag_layout:
        canvas._end_drag()
        return
    pos = _point(canvas, event.position())
    no_snap = bool(event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ControlModifier))
    if not canvas.cut_moved:
        if max(abs(a - b) for a, b in zip(pos, canvas.cut_drag.start)) * canvas.scale < 2:
            return
        canvas.cut_moved = True
    try:
        candidate = proposal(
            canvas.cut_drag, pos, (sum(opts.widths_mm), opts.height_mm), 0 if no_snap else 8 / canvas.scale,
            canvas.guides_on_artwork(),
        )
        if not candidate:
            return
        cuts, index = candidate
        if cuts != opts.cuts:
            build_layout(opts.widths_mm, opts.height_mm, opts.bleed_mm, opts.overlap_mm, opts.overlap_mode, cuts)
            canvas.cutsChanged.emit(cuts, index)
            canvas._drag_layout = canvas.options
        canvas.cut_error = ""
    except (ValueError, OverflowError) as exc:
        canvas.cut_error = str(exc)
    canvas.setCursor(
        Qt.CursorShape.ForbiddenCursor
        if canvas.cut_error
        else cursor((canvas.cut_drag.index, canvas.cut_drag.handle))
    )


def draw_sheets(painter, box, scale, sheets, guides, labels=()):
    """Use the same complete print rectangles for overview and detailed guides."""
    painter.save()
    dim = QPainterPath()
    dim.addRect(box)
    # Shade only artwork absent from every sheet. Winding fill keeps the
    # intersection of two overlapping sheets visible across a joint.
    printed = QPainterPath()
    printed.setFillRule(Qt.FillRule.WindingFill)
    for sheet in sheets:
        printed.addRect(QRectF(box.left() + sheet.outer_left * scale,
                               box.top() + sheet.outer_top * scale,
                               sheet.outer_width * scale, sheet.outer_height * scale))
    dim = dim.subtracted(printed)
    painter.fillPath(dim, QColor(9, 16, 26, 196))
    if not guides:
        painter.restore()
        return dim
    painter.fillPath(dim, QBrush(QColor(195, 222, 240, 26), Qt.BrushStyle.BDiagPattern))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = painter.font()
    font.setBold(True)
    painter.setFont(font)
    for i, sheet in enumerate(sheets):
        frame = QRectF(box.left() + sheet.content_left * scale, box.top() + sheet.content_top * scale,
                       sheet.width * scale, (sheet.content_bottom - sheet.content_top) * scale)
        for side, edge in sheet.sides.items():
            depth = edge.extra * scale
            if not depth:
                continue
            if side in ("left", "right"):
                x = frame.left() - depth if side == "left" else frame.right()
                band = QRectF(x, frame.top(), depth, frame.height())
            else:
                y = frame.top() - depth if side == "top" else frame.bottom()
                band = QRectF(frame.left(), y, frame.width(), depth)
            if edge.neighbor_extra is not None:
                painter.fillRect(band, QColor(108, 206, 255, 102))
            else:
                painter.setPen(QPen(QColor(255, 255, 255, 175), 1, Qt.PenStyle.DashLine))
                start = band.topLeft() if side in ("left", "top") else band.bottomRight()
                end = band.topRight() if side in ("right", "top") else band.bottomLeft()
                painter.drawLine(start, end)
        painter.setPen(QPen(QColor(255, 255, 255, 195), 1))
        painter.drawRect(frame)
        if labels and frame.width() > 44 and frame.height() > 32:
            text = labels[i]
            width = painter.fontMetrics().horizontalAdvance(text) + 14
            if width <= frame.width() - 10:
                badge = QRectF(frame.x() + 6, frame.y() + 6, width, 21)
                painter.fillRect(badge, QColor(12, 22, 35, 195))
                painter.setPen(Qt.GlobalColor.white)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()
    return dim


def draw(canvas, painter, box):
    opts, scale = canvas.options, canvas.scale
    cuts = opts.cuts
    w, h = sum(opts.widths_mm), opts.height_mm
    b = opts.bleed_mm
    pieces = cuts.leaves(w, h)
    origin = box.topLeft() + QPointF(b * scale, b * scale)

    def rect(piece):
        return QRectF(
            origin.x() + piece.x * scale, origin.y() + piece.y * scale, piece.width * scale, piece.height * scale
        )

    dim = draw_sheets(painter, box, scale, canvas.panels, canvas.guides, panel_labels(pieces))
    if not canvas.guides:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = painter.font()
    active = cuts.screen or pieces[min(canvas.selected, len(pieces) - 1)]
    r = rect(active)
    font.setBold(False)
    font.setPixelSize(16)
    painter.setFont(font)
    if cuts.screen:
        painter.setPen(QColor("#e5f4ff"))
        text = f"LED screen  ·  No print\n{mm(active.width)} × {mm(active.height)} mm"
        if (
            r.height() >= 52
            and r.width() > max(map(painter.fontMetrics().horizontalAdvance, text.splitlines())) + 14
        ):
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
    else:
        caption = QRectF(0, 0, 92, 32)
        caption.moveCenter(box.center())
        if dim.contains(caption):
            painter.setPen(QColor("#e5f4ff"))
            painter.drawText(caption, Qt.AlignmentFlag.AlignCenter, "No print")
    if not canvas.inspector_open:
        painter.restore()
        return
    painter.setPen(QPen(QColor("#77dcff"), 2))
    painter.drawRect(r)
    painter.setBrush(QColor("#c9f5ff"))
    painter.setPen(QPen(QColor("#102c48"), 1))
    for x in (r.left(), r.center().x(), r.right()):
        for y in (r.top(), r.center().y(), r.bottom()):
            if x != r.center().x() or y != r.center().y():
                painter.drawRoundedRect(QRectF(x - 4, y - 4, 8, 8), 2, 2)
    painter.restore()
