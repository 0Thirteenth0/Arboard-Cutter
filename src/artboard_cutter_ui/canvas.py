"""Shared canvas with one detail image and bounded overview thumbnails."""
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
from .boards import BoardPress, BoardScene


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
    boardPicked = Signal(str)
    boardsSelected = Signal(object)
    boardsMoved = Signal()
    previewChanged = Signal()
    selectionRequested = Signal(bool, QPointF)
    proofChanged = Signal(int)
    pieceSelected = Signal(int)
    cutsChanged = Signal(object, int)
    cutError = Signal(str)
    widthsChanged = Signal(list)
    gestureStarted = Signal()
    gestureCancelled = Signal()
    gestureEnded = Signal()
    zoomChanged = Signal(float)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAccessibleName("Artwork preview")
        self.setAccessibleDescription("Click artwork to select it for export. Shift-click or Shift-drag to add "
                                      "artboards. Ctrl-click to toggle one. Click empty canvas to clear.")
        self.selected_boards: frozenset[str] = frozenset()
        self.inspector_open = False
        self.scene = BoardScene()
        self.cache = None
        self._board_press: BoardPress | None = None
        self.can_move = True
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
        self._panning = False
        self._drag_layout = None

    @property
    def highlighted_boards(self):
        press = self._board_press
        return self.selected_boards | press.hits if press and press.box is not None else self.selected_boards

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
        self.update()
        self.previewChanged.emit()

    def clear_image(self, message):
        self._end_drag()
        self.options = None
        self.panels.clear()
        self.seams.clear()
        self._ticks = None
        self.image = QImage()
        self.message = message
        if not self.scene.multi:
            self.fit()
        else:
            self.update()
        self.select_proof(-1)
        self.previewChanged.emit()

    def select_proof(self, index):
        if not self.inspector_open:
            index = -1
        self.proof_index = index
        self.proofChanged.emit(index)
        self.update()

    def set_layout(self, options):
        self.panels, self.page_w, _ = build_layout(
            options.widths_mm, options.height_mm, options.bleed_mm, options.overlap_mm, options.overlap_mode,
            options.cuts)
        manual = options.cuts and not options.cuts.screen
        if manual and self.inspector_open:
            self.proof_index = min(self.selected, len(self.panels) - 1)
        elif self.proof_index >= len(self.panels) or self.options and self.options.cuts != options.cuts:
            self.proof_index = -1
        self.options = options
        self.scene.update_active(options, self.panels)
        self.page_h = options.height_mm + 2 * options.bleed_mm
        self.seams = [] if options.cuts else [panel.content_right for panel in self.panels[:-1]]
        self._ticks = None
        self._bound_pan()
        self.previewChanged.emit()
        self.update()

    @property
    def scale(self):
        if self.scene.multi:
            return self.zoom * min(max(1, self.width()-70) / self.scene.width,
                                   max(1, self.height()-64) / self.scene.height)
        margin = 30 if self.height() < 155 else 78 if self.height() < 320 else 106
        gutter = 90 if self.width() < 620 else 140
        return self.zoom * min(max(1, self.width() - gutter) / self.page_w,
                               max(1, self.height() - margin) / self.page_h)

    def _bound_pan(self):
        s = self.scale
        w, h = (self.scene.width, self.scene.height) if self.scene.multi else (self.page_w, self.page_h)
        for size, span, value, assign in (
            (self.width(), w * s, self.pan.x(), self.pan.setX),
            (self.height(), h * s, self.pan.y(), self.pan.setY),
        ):
            limit = (size + span) / 2 - min(size * .25, span)
            assign(max(-limit, min(limit, value)))

    def page_rect(self):
        s = self.scale
        if self.scene.active in self.scene.rects:
            return self.scene.rect(self.scene.active, s, self._center() + self.pan)
        box = QRectF(0, 0, self.page_w * s, self.page_h * s)
        box.moveCenter(self._center() + self.pan)
        return box

    def _center(self):
        if self.scene.multi:
            return QPointF(self.width()/2, self.height()/2 + 11)
        if self.height() < 155:
            return QPointF(self.width() / 2, self.height() / 2 + 4)
        return QPointF(self.width() / 2 + (12 if self.width() < 620 else 20), self.height() / 2 + 14)

    def seam_x(self, index):
        return self.page_rect().left() + self.seams[index] * self.scale

    def _hit(self, pos):
        if not self.editable or not self.guides or not self.seams or not self.isEnabled():
            return None
        box = self.page_rect()
        if self.scene.multi and (not box.contains(pos) or box.width() < 55):
            return None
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

    def arrange(self):
        if not self.can_move or not self.scene.multi:
            return
        self._end_drag()
        for profile in self.scene.profiles.values():
            profile.canvas_position = None
        self.scene.arrange()
        self.fit()
        self.boardsMoved.emit()

    def focus_artboard(self):
        key = self.scene.active
        if key not in self.scene.rects:
            self.fit()
            return
        self.motion.stop()
        self._end_drag()
        rect = self.scene.rects[key]
        target = min(max(1, self.width()-110)/rect.width(), max(1, self.height()-100)/rect.height())
        self.zoom = self._limit_zoom(target * self.zoom / self.scale)
        self.pan = -rect.center() * self.scale
        self.zoomChanged.emit(self.zoom)
        self.update()

    def _limit_zoom(self, value):
        return max(.01, min(value, 64.)) if self.scene.multi else max(.25, min(value, 8.))

    def smooth_zoom(self, factor):
        if self.cut_drag or self._drag or self._pan_origin or self._board_press:
            return
        if not client_animation_enabled() or getattr(self.window(), "theme", "") == "High Contrast":
            self.zoom_by(factor)
            return
        base = self.motion.endValue() if self.motion.state() == self.motion.State.Running else self.zoom
        self.motion.stop()
        self.motion.setStartValue(self.zoom)
        self.motion.setEndValue(self._limit_zoom(base * factor))
        self.motion.start()

    def _zoom_frame(self, target):
        self._apply_zoom(target, None)

    def zoom_by(self, factor, anchor=None):
        self.motion.stop()
        if self.cut_drag or self._drag or self._pan_origin or self._board_press:
            return
        target = self._limit_zoom(self.zoom * factor)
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

    @property
    def editing_gesture(self):
        return bool(self._board_press or self.cut_drag or self._drag)

    def cancel_drag(self):
        if not self.editing_gesture and not self._pan_origin:
            return False
        if self._pan_origin:
            self.pan = self._pan_origin[1]
        self._end_drag(cancel=True)
        return True

    def _end_drag(self, *, cancel=False):
        if self._board_press:
            for key, original in self._board_press.origins.items():
                if key in self.scene.rects:
                    self.scene.rects[key].moveTopLeft(original)
        self._board_press = None
        layout_gesture = self._drag is not None or self.cut_drag is not None
        rollback = cancel and self.editable and self.options is self._drag_layout
        self.cut_drag = None
        self.cut_moved = False
        self.cut_error = ""
        self._drag = self._pan_origin = self._hover = None
        self._panning = False
        self._drag_layout = None
        self.unsetCursor()
        if layout_gesture:
            if rollback:
                self.gestureCancelled.emit()
            else:
                self.gestureEnded.emit()
        self.update()

    def _pick_artwork(self, pos):
        point = (pos - self.page_rect().topLeft()) / self.scale
        self.selectionRequested.emit(True, pos)
        if self.guides and self.editable and (not self.options.cuts or self.options.cuts.screen):
            self.select_proof(next((i for i, p in enumerate(self.panels)
                                    if p.content_left <= point.x() <= p.content_right
                                    and getattr(p, "content_top", 0) <= point.y()
                                    <= getattr(p, "content_bottom", self.page_h)), -1))

    def mousePressEvent(self, event):
        if self._board_press or self._pan_origin or self.cut_drag or self._drag:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            target = self.scene.hit(self, pos)
            shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            toggle = target and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            if self.scene.boards and (shift or toggle):
                if not self.can_move:
                    return
                self.motion.stop()
                self._board_press = BoardPress(target[0] if target else None, "select" if shift else "toggle", pos)
                self.setCursor(Qt.CursorShape.CrossCursor)
                return
            if self.scene.multi and target:
                key, part = target
                if (key != self.scene.active or part != "art" or self.image.isNull()
                        or not self.options or not self.inspector_open):
                    self.motion.stop()
                    self._board_press = BoardPress(key, part, pos)
                    return
            elif self.scene.multi and (not self.options or self.image.isNull() or not self.inspector_open):
                self.motion.stop()
                self._pan_origin = (pos, self.pan, event.button())
                return
        if not self.options or self.image.isNull():
            if (self.inspector_open or self.selected_boards) and event.button() == Qt.MouseButton.LeftButton:
                self._pan_origin = (event.position(), self.pan, event.button())
            return
        self.motion.stop()
        pos = event.position()
        if self.options.cuts and event.button() == Qt.MouseButton.LeftButton:
            hit = cut_canvas.hit_test(self, pos)
            if hit:
                cut_canvas.begin(self, pos, hit)
                self.gestureStarted.emit()
                return
        hit = self._hit(pos)
        if event.button() == Qt.MouseButton.LeftButton and hit is not None:
            self._drag = (hit, pos.x(), self.options.widths_mm, self.scale)
            self._drag_layout = self.options
            self.gestureStarted.emit()
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._pan_origin = (pos, self.pan, event.button())
            self._panning = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def _drag_board(self, pos):
        press = self._board_press
        delta = pos - press.start
        if press.box is None and not press.origins and delta.manhattanLength() < 4:
            return
        if press.part == "select":
            box = QRectF(press.start, pos).normalized()
            box.setWidth(max(1., box.width()))
            box.setHeight(max(1., box.height()))
            press.box = box.intersected(QRectF(self.rect()))
            press.hits = frozenset(self.scene.intersecting(self, press.box))
            self.update()
        elif self.can_move and press.part != "toggle" and press.key in self.scene.rects:
            if not press.origins:
                keys = self.selected_boards if press.key in self.selected_boards else (press.key,)
                press.origins = {key: self.scene.rects[key].topLeft() for key in keys}
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            offset = delta / self.scale
            for key, original in press.origins.items():
                self.scene.rects[key].moveTopLeft(original + offset)
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._board_press:
            self._drag_board(pos)
        elif self.cut_drag:
            cut_canvas.move(self, event)
        elif self._pan_origin:
            origin, previous, _ = self._pan_origin
            if not self._panning and (pos - origin).manhattanLength() < 4:
                return
            self._panning = True
            if not self.scene.multi and (self.image.isNull() or not self.options):
                return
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
        elif self.scene.multi and self._board_hover(pos):
            return
        elif self.options and self.options.cuts:
            self.setCursor(cut_canvas.cursor(cut_canvas.hit_test(self, pos)))
        else:
            hit = self._hit(pos)
            if hit != self._hover:
                self._hover = hit
                self.setCursor(Qt.CursorShape.SplitHCursor if hit is not None else Qt.CursorShape.ArrowCursor)
                self.update()

    def _board_hover(self, pos):
        hit = self.scene.hit(self, pos)
        if hit and (hit[0] != self.scene.active or hit[1] != "art" or not self.inspector_open):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._hover = None
            return True
        if self._hover is None:
            self.unsetCursor()
        return False

    def mouseDoubleClickEvent(self, event):
        if event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            self.mousePressEvent(event)
            return
        if self.scene.multi and event.button() == Qt.MouseButton.LeftButton:
            hit = self.scene.hit(self, event.position())
            if hit:
                self.boardPicked.emit(hit[0])
                self.focus_artboard()
                return
        super().mouseDoubleClickEvent(event)

    def _release_board(self, event):
        self._drag_board(event.position())
        press = self._board_press
        if press.part == "toggle":
            self._end_drag()
            if (event.position() - press.start).manhattanLength() < 4:
                self.boardsSelected.emit(self.selected_boards ^ {press.key})
            return
        if press.part == "select":
            keys = self.highlighted_boards
            if press.box is None and press.key is not None:
                keys = keys | {press.key}
            self._end_drag()
            if keys != self.selected_boards:
                self.boardsSelected.emit(keys)
            return
        if press.origins and self.can_move:
            # Refit the world bounds, leaving the current screen transform intact.
            scale = self.scale
            center = self.scene.recenter()
            self.zoom = self._limit_zoom(self.zoom * scale / self.scale)
            self.pan += center * scale
            self.zoomChanged.emit(self.zoom)
            press.origins.clear()
            self._end_drag()
            self.boardsMoved.emit()
            return
        self._end_drag()
        if ((event.position() - press.start).manhattanLength() >= 4
                or self.scene.hit(self, event.position()) != (press.key, press.part)):
            return
        self.boardPicked.emit(press.key)

    def mouseReleaseEvent(self, event):
        if self._board_press and event.button() == Qt.MouseButton.LeftButton:
            self._release_board(event)
            return
        if self.cut_drag or self._drag or self._pan_origin:
            button = self._pan_origin[2] if self._pan_origin else Qt.MouseButton.LeftButton
            if event.button() != button:
                return
            self.mouseMoveEvent(event)
            # Only a click on a stationary handle should change selection.
            handle_click = ((self.cut_drag is not None and not self.cut_moved)
                            or (self._drag is not None and self.options.widths_mm == self._drag[2]))
            pos = event.position()
            artwork = self.page_rect() if self.options and not self.image.isNull() else QRectF()
            inside = artwork.contains(pos)
            click = (self._pan_origin is not None and not self._panning and button == Qt.MouseButton.LeftButton
                     and artwork.contains(self._pan_origin[0]) == inside)
            error = self.cut_error
            self._end_drag()
            if handle_click or (click and inside):
                self._pick_artwork(pos)
            elif click:
                self.selectionRequested.emit(False, pos)
            if error:
                self.cutError.emit(error)

    def leaveEvent(self, event):
        if not self.cut_drag and not self._drag and not self._pan_origin and not self._board_press:
            self._end_drag()
        super().leaveEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.drawTiledPixmap(self.rect(), self.tile)
            self._draw_artwork(p)
            if (not self.scene.multi and self.scene.active in self.highlighted_boards
                    and self.options and not self.image.isNull()):
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor("#80cdff"), 2))
                p.drawRect(self.page_rect().adjusted(-2, -2, 2, 2))
            press = self._board_press
            if press and press.box is not None:
                p.setBrush(QColor(48, 156, 255, 48))
                p.setPen(QPen(QColor("#80cdff"), 1.5))
                p.drawRect(press.box)

    def _draw_artwork(self, p):
        if self.scene.multi:
            self.scene.draw(self, p, self.cache)
            if (self.image.isNull() or not self.options or self.scene.active not in self.scene.rects
                    or not self.page_rect().intersects(QRectF(self.rect()))):
                return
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
            if not self.scene.multi:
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
        if top >= 55 and not self.scene.multi:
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
            if (not self.scene.multi or self.inspector_open) and (min(a.width, b.width) * s > 24 or i == active):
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
            if self.scene.multi:
                # Keep the handle inside the art, clear of the draggable title.
                y = min(box.bottom() - 8, max(y, top + 9))
            p.drawRoundedRect(QRectF(x - 9, y - 8, 18, 16), 4, 4)
            for dx in (-2, 2):
                p.drawLine(QPointF(x + dx, y - 3), QPointF(x + dx, y + 3))
