"""The preview holds one source image. Qt clips and scales it at paint time."""
from __future__ import annotations

import math
from bisect import bisect_left
from itertools import pairwise

from PySide6.QtCore import (
    QEasingCurve,
    QLineF,
    QPointF,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from src.artboard_cutter_core.cuts import build_layout
from src.artboard_cutter_core.layout import (
    format_panel_label,
    resize_adjacent_panel_widths,
)
from src.artboard_cutter_core.overlap_marks import (
    cut_ticks,
    mark_length_mm,
    mark_strokes,
    panel_marks,
)
from src.artboard_cutter_core.raster_export import cut_mark_span, panel_pixel_grids
from src.artboard_cutter_core.studio_window import client_animation_enabled

from . import cut_canvas, rulers


def preview_image(image):
    """Produce an owned, paint-ready QImage in the decoder thread."""
    if image.mode == "RGB":
        data = image.tobytes()
        source = QImage(data, *image.size, 3 * image.width, QImage.Format.Format_RGB888)
        return source.convertToFormat(QImage.Format.Format_RGB32)
    rgba = image.convert("RGBA")
    data = rgba.tobytes()
    source = QImage(data, *rgba.size, 4 * rgba.width, QImage.Format.Format_RGBA8888)
    return source.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


class Canvas(QWidget):
    previewChanged = Signal()
    proofChanged = Signal(int)
    pieceSelected = Signal(int)
    cutsChanged = Signal(object, int)
    cutError = Signal(str)
    widthsChanged = Signal(list)
    gestureEnded = Signal()
    zoomChanged = Signal(float)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAccessibleName("Artwork preview")
        self.zoom = 1.0
        self.pan = QPointF()
        self.guides = True
        self.show_marks = True
        self.editable = True
        self.message = "Drop artwork here or choose Add files"
        self.options = None
        self.selected = 0
        self.proof_index = -1
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(115)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(self._zoom_frame)
        self.cut_drag = None
        self.cut_moved = False
        self.cut_error = ""
        self.image = QImage()
        self.seams = []
        self._ticks = None
        self.panels = []
        self.page_w = self.page_h = 1.
        self._drag = self._pan_origin = self._hover = None
        self._drag_layout = None

    def set_colors(self, colors):
        self.colors = colors
        self.tile = QPixmap(20, 20)
        self.tile.fill(QColor(colors["desk"]))
        with QPainter(self.tile) as painter:
            painter.setPen(QColor(colors["dot"]))
            painter.drawPoint(10, 10)
        self.update()

    def set_image(self, image):
        self.image = image
        self.fit()
        self.previewChanged.emit()

    def clear_image(self, message):
        self._end_drag()
        self.options = None
        self.panels.clear()
        self.seams.clear()
        self._ticks = None
        self.image = QImage()
        self.message = message
        self.fit()
        self.select_proof(-1)
        self.previewChanged.emit()

    def select_proof(self, index):
        self.proof_index = index
        self.proofChanged.emit(index)
        self.update()

    def set_layout(self, options):
        self.panels, self.page_w, _ = build_layout(
            options.widths_mm, options.height_mm, options.bleed_mm, options.overlap_mm, options.overlap_mode,
            options.cuts)
        manual = options.cuts and not options.cuts.screen
        if manual:
            self.proof_index = min(self.selected, len(self.panels) - 1)
        elif self.proof_index >= len(self.panels) or self.options and self.options.cuts != options.cuts:
            self.proof_index = -1
        self.options = options
        self.page_h = options.height_mm + 2 * options.bleed_mm
        self.seams = [] if options.cuts else [panel.content_right for panel in self.panels[:-1]]
        self._ticks = None
        self._bound_pan()
        self.previewChanged.emit()
        self.update()

    @property
    def scale(self):
        margin = 30 if self.height() < 155 else 78 if self.height() < 320 else 106
        gutter = 90 if self.width() < 620 else 140
        return self.zoom * min(max(1, self.width() - gutter) / self.page_w,
                               max(1, self.height() - margin) / self.page_h)

    def _bound_pan(self):
        s = self.scale
        for size, span, value, assign in (
            (self.width(), self.page_w * s, self.pan.x(), self.pan.setX),
            (self.height(), self.page_h * s, self.pan.y(), self.pan.setY),
        ):
            limit = (size + span) / 2 - min(size * .25, span)
            assign(max(-limit, min(limit, value)))

    def page_rect(self):
        s = self.scale
        box = QRectF(0, 0, self.page_w * s, self.page_h * s)
        box.moveCenter(self._center() + self.pan)
        return box

    def _center(self):
        if self.height() < 155:
            return QPointF(self.width() / 2, self.height() / 2 + 4)
        return QPointF(self.width() / 2 + (12 if self.width() < 620 else 20), self.height() / 2 + 14)

    def seam_x(self, index):
        return self.page_rect().left() + self.seams[index] * self.scale

    def _hit(self, pos):
        if not self.editable or not self.guides or not self.seams or not self.isEnabled():
            return None
        box = self.page_rect()
        if not box.top() - 16 <= pos.y() <= box.bottom() + 3:
            return None
        offset = (pos.x() - box.left()) / self.scale
        index = bisect_left(self.seams, offset)
        candidates = (i for i in (index - 1, index) if 0 <= i < len(self.seams))
        near = min(candidates, key=lambda i: abs(self.seams[i] - offset))
        if abs(self.seams[near] - offset) * self.scale <= 8:
            return near
        return None

    def fit(self):
        self.motion.stop()
        self._end_drag()
        self.zoom, self.pan = 1., QPointF()
        self.zoomChanged.emit(self.zoom)
        self.update()

    def smooth_zoom(self, factor):
        if self.cut_drag or self._drag or self._pan_origin:
            return
        if not client_animation_enabled() or getattr(self.window(), "theme", "") == "High Contrast":
            self.zoom_by(factor)
            return
        base = self.motion.endValue() if self.motion.state() == self.motion.State.Running else self.zoom
        self.motion.stop()
        self.motion.setStartValue(self.zoom)
        self.motion.setEndValue(max(.25, min(base * factor, 8.)))
        self.motion.start()

    def _zoom_frame(self, target):
        self._apply_zoom(target, None)

    def zoom_by(self, factor, anchor=None):
        self.motion.stop()
        if self.cut_drag or self._drag or self._pan_origin:
            return
        target = max(.25, min(self.zoom * factor, 8.))
        self._apply_zoom(target, anchor)

    def _apply_zoom(self, target, anchor):
        delta = QPointF() if anchor is None else anchor - self._center()
        self.pan = delta + (self.pan - delta) * (target / self.zoom)
        self.zoom = target
        self._bound_pan()
        self._hover = None
        self.zoomChanged.emit(self.zoom)
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if delta:
            self.zoom_by(1.12 ** max(-32, min(32, delta / 120)), event.position())
        event.accept()

    def resizeEvent(self, event):
        self._end_drag()
        self._bound_pan()
        super().resizeEvent(event)

    def _end_drag(self):
        moved = self._drag is not None or self.cut_moved
        self.cut_drag = None
        self.cut_moved = False
        self.cut_error = ""
        self._drag = self._pan_origin = self._hover = None
        self._drag_layout = None
        self.unsetCursor()
        if moved:
            self.gestureEnded.emit()
        self.update()

    def mousePressEvent(self, event):
        if not self.options:
            return
        self.motion.stop()
        pos = event.position()
        if (self.guides and self.editable and event.button() == Qt.MouseButton.LeftButton
                and (not self.options.cuts or self.options.cuts.screen)):
            point = (pos - self.page_rect().topLeft()) / self.scale
            self.select_proof(next((i for i, p in enumerate(self.panels)
                                    if p.content_left <= point.x() <= p.content_right
                                    and getattr(p, "content_top", 0) <= point.y()
                                    <= getattr(p, "content_bottom", self.page_h)), -1))
        if self.options.cuts and event.button() == Qt.MouseButton.LeftButton:
            hit = cut_canvas.hit_test(self, pos)
            if hit:
                cut_canvas.begin(self, pos, hit)
                return
        hit = self._hit(pos)
        if event.button() == Qt.MouseButton.LeftButton and hit is not None:
            self._drag = (hit, pos.x(), self.options.widths_mm, self.scale)
            self._drag_layout = self.options
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._pan_origin = (pos, self.pan)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self.cut_drag:
            cut_canvas.move(self, event)
        elif self._pan_origin:
            origin, previous = self._pan_origin
            self.pan = previous + pos - origin
            self._bound_pan()
            self.update()
        elif self._drag:
            # A shortcut, row change or field edit can supersede the gesture
            # while the mouse is still down. Never restore that older layout.
            if not self.guides or not self.editable or self.options is not self._drag_layout:
                self._end_drag()
                return
            i, start, widths, scale = self._drag
            minimum = min(self.options.overlap_mm + .01, widths[i], widths[i + 1])
            if minimum < .01:
                return
            changed = resize_adjacent_panel_widths(widths, i, (pos.x() - start) / scale,
                                                   min_width_mm=minimum)
            if changed != self.options.widths_mm:
                self.widthsChanged.emit(changed)
                self._drag_layout = self.options
        elif self.options and self.options.cuts:
            self.setCursor(cut_canvas.cursor(cut_canvas.hit_test(self, pos)))
        else:
            hit = self._hit(pos)
            if hit != self._hover:
                self._hover = hit
                self.setCursor(Qt.CursorShape.SplitHCursor if hit is not None else Qt.CursorShape.ArrowCursor)
                self.update()

    def mouseReleaseEvent(self, event):
        if self.cut_drag or self._drag or self._pan_origin:
            self.mouseMoveEvent(event)
            error = self.cut_error
            self._end_drag()
            if error:
                self.cutError.emit(error)

    def leaveEvent(self, event):
        if not self.cut_drag and not self._drag and not self._pan_origin:
            self._end_drag()
        super().leaveEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.drawTiledPixmap(self.rect(), self.tile)
            if self.image.isNull() or not self.options:
                p.setPen(QColor("#d6dde6"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
                return
            box = self.page_rect()
            p.fillRect(box, Qt.GlobalColor.white)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(box, self.image)
            if self.options.cuts:
                cut_canvas.draw(self, p, box)
            self._marks(p, box)
            if self.guides and not self.options.cuts:
                self._guides(p, box)
            if self.guides:
                if 0 <= self.proof_index < len(self.panels) and (not self.options.cuts or self.options.cuts.screen):
                    sheet = self.panels[self.proof_index]
                    b = self.options.bleed_mm
                    top = getattr(sheet, "content_top", b)
                    h = getattr(sheet, "content_bottom", self.page_h - b) - top
                    s = self.scale
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor("#77dcff"), 2))
                    p.drawRect(QRectF(box.x() + sheet.content_left * s, box.y() + top * s, sheet.width * s, h * s))
                rulers.draw(self, p, box)

    def prepare_raster_ticks(self, dpi, jpeg):
        """Match the exporter's pixel and JPEG block limits on each cut sheet."""
        self._ticks = []
        skipped = 0
        grids = panel_pixel_grids((), dpi, self.panels)
        for sheet, grid in zip(self.panels, grids, strict=True):
            for segment in cut_ticks(sheet, self.options.bleed_mm):
                if cut_mark_span(sheet, grid, dpi, segment, jpeg=jpeg) is None:
                    skipped += 1
                else:
                    x, y, r, b = segment
                    self._ticks.append(QLineF(sheet.outer_left + x, sheet.outer_top + y,
                                              sheet.outer_left + r, sheet.outer_top + b))
        return len(self._ticks), skipped

    def _marks(self, painter, box):
        opts = self.options
        if not self.show_marks or not opts.overlap_marks or not opts.overlap_mark_opacity:
            return
        scale = self.scale
        length = mark_length_mm(opts.bleed_mm) * scale
        if not opts.cuts and box.top() + length < 0 and box.bottom() - length > self.height():
            return
        # Store the print positions in mm. Panning, resizing and zooming only
        # need a new transform, even for 999 panels with two marks per join.
        if self._ticks is None:
            self._ticks = []
            tick = mark_length_mm(opts.bleed_mm)
            for i, panel in enumerate(self.panels):
                marks = panel_marks(self.panels, i, opts.bleed_mm, enabled=True,
                                    opacity_percent=opts.overlap_mark_opacity)
                if not marks:
                    continue
                for x, y, r, b in marks.segments:
                    self._ticks.append(QLineF(panel.outer_left+x, panel.outer_top+y,
                                              panel.outer_left+r, panel.outer_top+b))
                for position in marks.positions_mm:
                    x = panel.outer_left + position
                    self._ticks.append(QLineF(x, 0, x, tick))
                    self._ticks.append(QLineF(x, self.page_h - tick, x, self.page_h))
        if not self._ticks:
            return
        painter.save()
        painter.setClipRect(box)
        painter.translate(box.topLeft())
        painter.scale(scale, scale)
        for width, gray, alpha in mark_strokes(opts.overlap_mark_opacity):
            pen = QPen(QColor.fromRgbF(gray, gray, gray, alpha), max(width, (2 if gray else 1) / scale))
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            painter.drawLines(self._ticks)
        painter.restore()

    def _guides(self, p, box):
        s = self.scale
        bleed = self.options.bleed_mm * s
        if bleed > 0:
            p.setPen(QPen(QColor(255, 255, 255, 195), 1, Qt.PenStyle.DashLine))
            p.drawRect(box.adjusted(bleed, bleed, -bleed, -bleed))
        font = QFont("Segoe UI")
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self._drag[0] if self._drag else self._hover
        top = box.top()
        occupied = -math.inf
        if top >= 55:
            for panel in self.panels:
                width = panel.width * s
                left = box.left() + panel.content_left * s
                if width < 27 or left + width < 0 or left > self.width():
                    continue
                label = f"Panel {panel.index}   ·   {format_panel_label(panel.width)} mm"
                if p.fontMetrics().horizontalAdvance(label) > width - 22:
                    label = str(panel.index)
                p.setPen(QColor("#e5ebf4"))
                p.drawText(QRectF(left, top - 31, width, 23), Qt.AlignmentFlag.AlignCenter, label)
        bands, seams, handles = [], [], []
        left, height, limit = box.left(), box.height(), self.width()
        for i, (a, b) in enumerate(pairwise(self.panels)):
            x = left + a.content_right * s
            start, end = left + b.outer_left * s, left + a.outer_right * s
            if end < 0 or start > limit:
                continue
            if x - occupied < 1 and i != active:
                continue
            occupied = x
            if end > start:
                bands.append(QRectF(start, top, end - start, height))
            seams.append(QLineF(x, top, x, top + height))
            if min(a.width, b.width) * s > 24 or i == active:
                handles.append((i, x))
        # At high density the one-pixel lines are clearer when pixel-aligned.
        if len(seams) > 80:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if bands:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(124, 197, 255, 70))
            p.drawRects(bands)
        if seams:
            for width, color in ((3, QColor(14, 32, 53, 125)), (1.3, QColor("#ffffff"))):
                pen = QPen(color, width)
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                p.setPen(pen)
                p.drawLines(seams)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, x in handles:
            if i == active:
                p.fillRect(QRectF(x - .65, top, 1.3, height), QColor("#92e4ff"))
            p.setBrush(QColor("#c8f6ff" if i == active else "#8cdcff"))
            p.setPen(QPen(QColor("#102c48"), 1.25))
            y = max(top, 35 if self.height() >= 155 else 10)
            p.drawRoundedRect(QRectF(x - 9, y - 8, 18, 16), 4, 4)
            for dx in (-2, 2):
                p.drawLine(QPointF(x + dx, y - 3), QPointF(x + dx, y + 3))
