"""Millimetre rulers referenced to the finished artwork's top left, excluding bleed."""
import math

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPen

from src.artboard_cutter_core.layout import format_panel_label


def ticks(start, length, scale, limit, spacing):
    """Generate only ticks within the viewport, including the true final measurement."""
    target = spacing / scale
    unit = 10. ** math.floor(math.log10(target))
    major = next(f * unit for f in (1, 2, 5, 10) if f * unit >= target)
    step = major / 5
    first = max(0, math.ceil(-start / (step * scale)))
    end = start + length * scale
    for n in range(first, min(math.ceil(length / step), math.ceil((limit - start) / (step * scale)))):
        pos = start + n * step * scale
        if end - pos < 4:
            continue
        label = n % 5 == 0 and (end - pos > spacing * .65 or n == 0)
        yield pos, format_panel_label(n * step) if label else ""
    if 0 <= end <= limit and length * scale > spacing * .65:
        yield end, format_panel_label(length)


def draw(canvas, painter, page):
    if canvas.height() < 155 or canvas.width() < 340:
        return
    painter.save()
    opts = canvas.options
    s = canvas.scale
    b = opts.bleed_mm * s
    art = page.adjusted(b, b, -b, -b)
    w, h = canvas.width(), canvas.height()
    y = max(24., min(h - 1., page.top() - (18 if opts.cuts else 37)))
    x = max(51., min(w - 1., page.left() - 10.))
    font = QFont(canvas.font())
    font.setPixelSize(11)
    painter.setFont(font)
    painter.setPen(QPen(QColor("#a8a8a8"), 1))
    shade = QColor(32, 32, 32, 225)
    if page.top() < y:
        painter.fillRect(QRectF(0, 0, w, 25), shade)
    if page.left() < x:
        painter.fillRect(QRectF(0, 25, 53, h - 25), shade)
    labels = []
    if art.right() > 0 and art.left() < w:
        painter.drawLine(QLineF(art.left(), y, art.right(), y))
        for pos, title in ticks(art.left(), sum(opts.widths_mm), s, w, 88):
            painter.drawLine(QLineF(pos, y, pos, y - (8 if title else 4)))
            if title:
                left = max(0., min(pos - 37, w - 74))
                labels.append((QRectF(left, y - 24, 74, 15), Qt.AlignmentFlag.AlignCenter, title))
        if 0 <= art.right() < w - 48:
            labels.append((QRectF(art.right() + 19, y - 24, 28, 15), Qt.AlignmentFlag.AlignCenter, "mm"))
    if art.bottom() > 0 and art.top() < h:
        painter.drawLine(QLineF(x, art.top(), x, art.bottom()))
        for pos, title in ticks(art.top(), opts.height_mm, s, h, 66):
            painter.drawLine(QLineF(x, pos, x - (8 if title else 4), pos))
            if title and pos > 24:
                labels.append((QRectF(0, pos - 8, x - 11, 16),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, title))
    painter.setPen(QColor("#ededed"))
    for rect, alignment, value in labels:
        painter.drawText(rect, alignment, value)
    painter.restore()
