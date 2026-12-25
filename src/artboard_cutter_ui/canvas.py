"""Shared canvas with one detail image and bounded overview thumbnails."""
from __future__ import annotations

import math
from bisect import bisect_left
from contextlib import contextmanager
from itertools import pairwise

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QLineF,
    QMargins,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap, QRegion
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
from .controls import studio
from .effects import Effects
from .glow import REACH, Trail
from .workspace import Alignment, MotionLayer, Navigator, bounds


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
    restoreRequested = Signal(object, bool, int)
    proofChanged = Signal(int)
    pieceSelected = Signal(int)
    cutsChanged = Signal(object, int)
    cutError = Signal(str)
    widthsChanged = Signal(list)
    gestureStarted = Signal()
    gestureCancelled = Signal()
    gestureEnded = Signal()
    zoomChanged = Signal(float)
    focusRequested = Signal()

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAccessibleName("Artwork preview")
        self.setAccessibleDescription("Click artwork to select it for export. Drag from empty canvas to select "
                                      "with a box. Shift-click or Shift-drag to add artboards. Ctrl-click to "
                                      "toggle one. Click empty canvas to clear.")
        self.selected_boards: frozenset[str] = frozenset()
        self.inspector_open = False
        self.panel_names = ()  # of the artwork on show, when its wall was planned in Boothworks
        self.scene = BoardScene()
        self.cache = None
        self._board_press: BoardPress | None = None
        self._blank_click = None
        self.can_move = True
        self.zoom = 1.0
        self.pan = QPointF()
        self._view_kept = 1., {}  # the scale, and where each artboard was before the last edit. Undo can bring the only one back
        self.snap = True
        self.grid = False
        self.hand = False
        self.hovered_board = None
        self.background = MotionLayer()
        self.group = MotionLayer()
        self.settle = QTimer(self, singleShot=True, interval=95)
        self.settle.timeout.connect(self._rest)
        self.effects = Effects(self)
        self._dirty = None  # the part being painted now
        self._everything = True  # or without what paint_desk and paint_names do, and without the glows
        self.trail = Trail()
        self.trail_frame = QTimer(self, singleShot=True, interval=16)  # only counts while no mouse move repaints it
        self.trail_frame.setTimerType(Qt.TimerType.PreciseTimer)
        self.trail_frame.timeout.connect(self._fade_trail)
        self._flight = None
        self._touch_delta = QPointF()
        self.glide = False
        self.map = Navigator()
        self.room = QMargins()  # what floats over the edges in Boothworks. The view is fitted between it
        self.own_rulers = True  # Boothworks draws others, along the edges
        self.guides = True
        self.show_marks = True
        self.editable = True
        self.message = "Drop artwork here or choose Add files"
        self.options = None
        self.selected = 0
        self.piece_picked = False  # a piece of a Manual layout was clicked, not just its artboard
        self.proof_index = -1
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(115)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(self._zoom_frame)
        self.motion.finished.connect(self._rest)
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
        return self.kept_boards | press.hits if press and press.box is not None else self.selected_boards

    @property
    def kept_boards(self):
        """The selection that stays, whatever a selection box touches."""
        press = self._board_press
        return frozenset() if press and press.box is not None and not press.add else self.selected_boards

    def set_colors(self, colors):
        self._stop_motion()
        self.colors = colors
        self.tile = QPixmap(20, 20)
        self.tile.fill(QColor(colors["desk"]))
        with QPainter(self.tile) as painter:
            painter.setPen(QColor(colors["dot"]))
            painter.drawPoint(10, 10)
        self.update()

    def set_image(self, image):
        self.background.clear()
        self.group.clear()
        self.image = image
        self.update()
        self.previewChanged.emit()

    def clear_image(self, message):
        self._blank_click = None
        self._stop_motion()
        self._end_drag()
        self.options = None
        self.panels.clear()
        self.seams.clear()
        self._ticks = None
        self.image = QImage()
        self.message = message
        if not self.scene.boards and not self.scene.multi:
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
        self._stop_motion()
        with self.still():
            self._set_layout(options)

    def _set_layout(self, options):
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
        self.previewChanged.emit()
        self.update()

    @property
    def scale(self):
        free = self._free()
        width, height = free.width(), free.height()
        if self.scene.multi:
            return self.zoom * min(max(1, width-70) / self.scene.width,
                                   max(1, height-64) / self.scene.height)
        margin = 30 if height < 155 else 78 if height < 320 else 106
        gutter = 90 if width < 620 or not self.own_rulers else 140
        return self.zoom * min(max(1, width - gutter) / self.page_w,
                               max(1, height - margin) / self.page_h)

    def _free(self):
        """The part of the canvas that nothing floats over."""
        return QRectF(self.rect().marginsRemoved(self.room))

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
        free = self._free()
        x, y = free.x() + free.width() / 2, free.y() + free.height() / 2
        if self.scene.multi:
            return QPointF(x, y + 11)
        if free.height() < 155:
            return QPointF(x, y + 4)
        return QPointF(x + (0 if not self.own_rulers else 12 if free.width() < 620 else 20), y + 14)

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

    def _corners(self):
        """{artboard: the place of its top left corner on screen}"""
        scene, scale, middle = self.scene, self.scale, self._center() + self.pan
        if scene.rects:
            return {key: middle + rect.topLeft() * scale for key, rect in scene.rects.items()}
        return {key: middle - QPointF(self.page_w, self.page_h) * scale / 2 for key in scene.boards}

    @contextmanager
    def still(self):
        """Artboards come, go or change size, and the view neither zooms nor moves. Only the wheel, a pan or Fit does that."""
        if self.scene.boards or self.scene.multi:
            self._view_kept = self.scale, self._corners()
        scale, before = self._view_kept
        yield
        if not self.scene.multi and len(self.scene.boards) == 1 and self.options is None:
            board, = self.scene.boards.values()
            if board.valid:
                self.page_w, self.page_h = board.width, board.height
        after = self._corners()
        both = [key for key in before if key in after]
        if not both:
            return
        seen = QRectF(self.rect())
        key = next((k for k in (self.scene.active, *both) if k in both and seen.contains(before[k])), both[0])
        self.zoom *= scale / self.scale
        self.pan += before[key] - self._corners()[key]
        self.zoomChanged.emit(self.zoom)
        self.update()

    def reveal(self, keys):
        """Show everything when none of these new artboards is in sight."""
        scene, seen, middle = self.scene, QRectF(self.rect()), self._center() + self.pan
        if not any(seen.contains(scene.rect(k, self.scale, middle).center()) for k in keys if k in scene.rects):
            self.fit()

    def fit(self):
        self._stop_motion()
        self._end_drag()
        self.zoom, self.pan = 1., QPointF()
        self.zoomChanged.emit(self.zoom)
        self.update()

    def arrange(self, *, stay=False):
        if not self.can_move or not self.scene.multi:
            return
        self._end_drag()
        for profile in self.scene.profiles.values():
            profile.canvas_position = None
        if stay:
            with self.still():
                self.scene.rearrange()
        else:
            self.scene.rearrange()
            self.fit()
        self.boardsMoved.emit()

    def focus_artboard(self, *, animate=False, selection=False):
        key = self.scene.active
        if key not in self.scene.rects or (selection and not self.selected_boards):
            if animate:
                self.fit_view()
            else:
                self.fit()
            return
        self._stop_motion()
        self._end_drag()
        rect = self.scene.rects[key]
        if selection and self.selected_boards:
            rect = bounds(self.scene.rects[k] for k in self.selected_boards if k in self.scene.rects)
            if rect.isEmpty():
                return
        free = self._free()
        target = min(max(1, free.width()-110)/rect.width(), max(1, free.height()-100)/rect.height())
        zoom = self._limit_zoom(target * self.zoom / self.scale)
        self._travel(zoom, -rect.center() * (self.scale * zoom / self.zoom), animate)

    def fit_view(self):
        if not self.editing_gesture and not self._pan_origin:
            self._travel(1., QPointF(), True)

    def _rest(self):
        self.settle.stop()
        self.background.clear()
        self.group.clear()
        self.update()

    def _stop_motion(self):
        self.motion.stop()
        self._touch_delta = QPointF()
        self._flight = None
        self._rest()

    @property
    def animated(self):
        return client_animation_enabled() and getattr(studio(self), "theme", "") != "High Contrast"

    @property
    def _view_key(self):
        return self.scale, self._center() + self.pan

    def _begin_trail(self, keys):
        self.trail.clear()
        if self.effects.allowed:
            scale, center = self._view_key
            boxes = {k: self.scene.rect(k, scale, center) for k in keys}
            self.trail.begin([(box, self.scene.glow(k)) for k, box in boxes.items()], (scale, center))

    def _move_trail(self, offset):
        self.trail.move(offset)
        if self.trail.alive():
            self.trail_frame.start()

    def _fade_trail(self):
        """The next frame of a trail behind artboards that stand still."""
        area = self.trail.area().intersected(QRectF(self.rect())).toAlignedRect()
        if self.trail.alive():
            self.trail_frame.start()
        elif not self._board_press:
            self.trail.clear()
            if not self._panning and not self.settle.isActive():
                self._rest()
        self.update(area)

    def _travel(self, zoom, pan, animate, *, wheel=False):
        self.motion.stop()
        self._flight = None
        if not animate or not self.animated:
            self._view(zoom, pan)
            return
        # Give a stream of quick ticks immediate feedback, even between animation frames.
        if wheel:
            self._view(self.zoom + .22 * (zoom-self.zoom), self.pan + (pan-self.pan)*.22)
        self._flight = (self.zoom, self.pan, zoom, pan)
        self.motion.setDuration(86 if wheel else 145)
        self.motion.setStartValue(0.)
        self.motion.setEndValue(1.)
        self.motion.start()

    def _limit_zoom(self, value):
        # After an edit the view can be outside these already. It must not jump back then.
        low, high = (.01, 64.) if self.scene.multi else (.25, 8.)
        return max(min(low, self.zoom), min(value, max(high, self.zoom)))

    def smooth_zoom(self, factor, anchor=None):
        if self.cut_drag or self._drag or self._pan_origin or self._board_press:
            return
        base = self._flight[2] if self._flight and self.motion.state() == self.motion.State.Running else self.zoom
        zoom = self._limit_zoom(base * factor)
        self._travel(zoom, self._anchored(zoom, anchor), True, wheel=anchor is not None)

    def _zoom_frame(self, t):
        if self._flight:
            z, p, target, end = self._flight
            self._view(z + (target-z)*t, p + (end-p)*t)

    def zoom_by(self, factor, anchor=None):
        self.motion.stop()
        if self.cut_drag or self._drag or self._pan_origin or self._board_press:
            return
        target = self._limit_zoom(self.zoom * factor)
        self._view(target, self._anchored(target, anchor))

    def _anchored(self, target, anchor):
        delta = QPointF() if anchor is None else anchor - self._center()
        return delta + (self.pan - delta) * (target / self.zoom)

    def _view(self, target, pan):
        changed = target != self.zoom
        self.zoom, self.pan = target, pan
        self._bound_pan()
        self._hover = None
        self._set_hover(None)
        if changed:
            self.zoomChanged.emit(self.zoom)
        self.settle.start()
        self.update()

    def wheelEvent(self, event):
        event.accept()
        if self.editing_gesture or self._pan_origin:
            return
        pixels = event.pixelDelta()
        if event.phase() == Qt.ScrollPhase.ScrollEnd:
            if self.glide and not self._touch_delta.isNull():
                self._travel(self.zoom, self.pan + self._touch_delta*2., True)
            self._touch_delta = QPointF()
        elif not pixels.isNull() and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.motion.stop()
            self._touch_delta = (QPointF(pixels) if event.phase() == Qt.ScrollPhase.ScrollUpdate
                                 else QPointF())
            self._view(self.zoom, self.pan + QPointF(pixels))
        else:
            self._touch_delta = QPointF()
            ticks = (event.angleDelta().y() if pixels.isNull() else pixels.y()) / 120
            if ticks:
                zoom = self.smooth_zoom if pixels.isNull() else self.zoom_by
                zoom(1.12 ** max(-32, min(32, ticks)), event.position())

    def resizeEvent(self, event):
        self._stop_motion()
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
        self.map.dragging = False
        self.background.clear()
        self.group.clear()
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
        self._blank_click = None
        if self._board_press or self._pan_origin or self.cut_drag or self._drag:
            return
        self._stop_motion()
        self._set_hover(None)
        if self.map.frame(self).contains(event.position()) and event.button() == Qt.MouseButton.LeftButton:
            self.map.dragging = True
            self._pan_origin = (event.position(), self.pan, event.button())
            self._panning = True
            self.map.center_on(self, event.position())
            return
        if self.hand and event.button() == Qt.MouseButton.LeftButton:
            self._pan_origin = (event.position(), self.pan, event.button())
            self._panning = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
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
                self._board_press = BoardPress(target[0] if target else None, "select" if shift else "toggle", pos,
                                               add=bool(shift))
                self.setCursor(Qt.CursorShape.CrossCursor)
                return
            if self.scene.multi and target:
                key, part = target
                if (key != self.scene.active or part != "art" or self.image.isNull()
                        or not self.options or not self.inspector_open):
                    self.motion.stop()
                    self._board_press = BoardPress(key, part, pos)
                    return
            elif (self.scene.boards and not target and self.can_move
                    and (not self.options or self.image.isNull() or self.scene.multi and not self.inspector_open)):
                self._press_blank(pos)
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
        elif event.button() == Qt.MouseButton.LeftButton and self.can_move and not target:
            self._press_blank(pos)
        elif event.button() == Qt.MouseButton.LeftButton and self.can_move and self.scene.multi:
            self._board_press = BoardPress(target[0], "art", pos)
        elif event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            # A lone artboard has no place to move to, so its artwork moves the view.
            self._pan_origin = (pos, self.pan, event.button())
            self._panning = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def _press_blank(self, pos):
        """A drag from here selects with a box. A click clears the selection."""
        self.motion.stop()
        self._board_press = BoardPress(None, "select", pos)

    def _drag_board(self, pos, modifiers):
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
            previous = None
            if not press.origins:
                keys = self.selected_boards if press.key in self.selected_boards else (press.key,)
                press.origins = {k: rect.topLeft() for k, rect in self.scene.rects.items() if k in keys}
                press.alignment = Alignment(self.scene.rects, press.origins, *self.guide_lines())
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self._begin_trail(press.origins)
            elif len(press.origins) < 12:
                previous = self._drag_damage(press)
            snap = self.snap and not modifiers & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ControlModifier)
            offset = press.alignment.move(delta / self.scale, self.scale, snap)
            for key, original in press.origins.items():
                self.scene.rects[key].moveTopLeft(original + offset)
            self._move_trail(offset * self.scale)
            if previous is None:
                self.update()
            else:
                self.update(previous | self._drag_damage(press))

    def _drag_damage(self, press):
        trail = self.trail.area().intersected(QRectF(self.rect())).toAlignedRect()
        return press.alignment.damage(self, press) | trail

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self.map.dragging:
            self.map.center_on(self, pos)
        elif self._board_press:
            self._drag_board(pos, event.modifiers())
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
            shift = self.catch_seam(sum(widths[:i + 1]), (pos.x() - start) / scale, event.modifiers())
            changed = resize_adjacent_panel_widths(widths, i, shift,
                                                   min_width_mm=minimum)
            if changed != self.options.widths_mm:
                self.widthsChanged.emit(changed)
                self._drag_layout = self.options
        elif self.map.frame(self).contains(pos):
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self.hand:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.scene.multi and self._board_hover(pos):
            return
        elif self.options and self.options.cuts:
            hit = cut_canvas.hit_test(self, pos)
            self.setCursor(cut_canvas.cursor(hit) if hit else self._rest_cursor(pos))
        else:
            hit = self._hit(pos)
            if hit != self._hover:
                self._hover = hit
                self.setCursor(Qt.CursorShape.SplitHCursor if hit is not None else self._rest_cursor(pos))
                self.update()

    def guide_lines(self):
        """Boothworks: where its guides are, for artboards to catch on. Places along x, and along y."""
        return (), ()

    def guides_on_artwork(self):
        """The same guides, measured from the finished artwork."""
        zero = (self.page_rect().topLeft() - self._center() - self.pan) / self.scale
        bleed = self.options.bleed_mm
        across, down = self.guide_lines()
        return [x - zero.x() - bleed for x in across], [y - zero.y() - bleed for y in down]

    def catch_seam(self, place, shift, modifiers):
        """Boothworks: how far a seam goes so that it meets a guide. place is where it was in the finished artwork."""
        return shift

    def moving_zone(self):
        """Boothworks: a QRegion with what else looks different at another time of effects.clock."""
        return QRegion()

    def _set_hover(self, key):
        if self.hovered_board != key:
            for k in (self.hovered_board, key):
                if k in self.scene.rects:
                    rect = self.scene.rect(k, self.scale, self._center()+self.pan)
                    self.update(rect.adjusted(-REACH, -REACH, REACH, REACH).toAlignedRect())
            self.hovered_board = key

    def _board_hover(self, pos):
        hit = self.scene.hit(self, pos)
        self._set_hover(hit[0] if hit else None)
        if hit and (hit[0] != self.scene.active or hit[1] != "art" or not self.inspector_open):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._hover = None
            return True
        if self._hover is None:
            self.setCursor(self._rest_cursor(pos))
        return False

    def _rest_cursor(self, pos):
        """Away from seams and pieces: a hand where a drag moves the artboard."""
        movable = self.scene.multi and self.can_move and self.scene.hit(self, pos)
        return Qt.CursorShape.OpenHandCursor if movable else Qt.CursorShape.ArrowCursor

    def mouseDoubleClickEvent(self, event):
        if self.map.frame(self).contains(event.position()):
            self.mousePressEvent(event)
            return
        if event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            self.mousePressEvent(event)
            return
        if self.scene.boards and not self.hand and event.button() == Qt.MouseButton.LeftButton:
            hit = self.scene.hit(self, event.position())
            if not hit:
                if self._blank_click:
                    # The first release of a native double click is a normal
                    # blank click. Fitting the camera should preserve the print set.
                    revision, keys, inspector, proof = self._blank_click
                    self._blank_click = None
                    if revision == self.scene.revision:
                        self.restoreRequested.emit(keys, inspector, proof)
                self.fit_view()
                return
            if self.scene.multi:
                self.boardPicked.emit(hit[0])
                self.focus_artboard(animate=True)
                return
        super().mouseDoubleClickEvent(event)

    def _release_board(self, event):
        self._drag_board(event.position(), event.modifiers())
        press = self._board_press
        if press.part == "toggle":
            self._end_drag()
            if (event.position() - press.start).manhattanLength() < 4:
                self.boardsSelected.emit(self.selected_boards ^ {press.key})
            return
        if press.part == "select" and press.box is None and not press.add:
            self._end_drag()
            self._clear_selection(event.position())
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
            press.origins.clear()
            self._end_drag()
            self._moved()
            return
        self._end_drag()
        if ((event.position() - press.start).manhattanLength() >= 4
                or self.scene.hit(self, event.position()) != (press.key, press.part)):
            return
        if press.key == self.scene.active and press.part == "art" and self.inspector_open and not self.image.isNull():
            self._pick_artwork(event.position())
            return
        self.boardPicked.emit(press.key)

    def _clear_selection(self, pos):
        self._blank_click = (self.scene.revision, self.selected_boards, self.inspector_open, self.proof_index)
        self.selectionRequested.emit(False, pos)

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
                self._clear_selection(pos)
            if error:
                self.cutError.emit(error)

    def leaveEvent(self, event):
        self._set_hover(None)
        if not self.cut_drag and not self._drag and not self._pan_origin and not self._board_press:
            self._end_drag()
        super().leaveEvent(event)

    def _moved(self):
        scale = self.scale
        center = self.scene.recenter()
        self.zoom = self._limit_zoom(self.zoom * scale / self.scale)
        self.pan += center * scale
        self.trail.view = self._view_key  # nothing moved on screen
        self.zoomChanged.emit(self.zoom)
        self.boardsMoved.emit()
        self.update()

    def event(self, event):
        if (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Tab
                and not event.modifiers() and self.scene.boards and not self.editing_gesture
                and not self._pan_origin):
            if not event.isAutoRepeat():
                self.focusRequested.emit()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if self.editing_gesture or self._pan_origin or not self.scene.boards:
            return super().keyPressEvent(event)
        key = event.key()
        if not event.modifiers() and key == Qt.Key.Key_Space:
            self._stop_motion()
            self.hand = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if not event.modifiers() and key == Qt.Key.Key_F:
            self.focus_artboard(animate=True, selection=True)
            return
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                  Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if (key in arrows and self.scene.multi and self.can_move and self.selected_boards
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)):
            self._stop_motion()
            step = QPointF(*arrows[key]) * (10 if event.modifiers() else 1)
            if not self.trail.alive():
                self._begin_trail(self.selected_boards)
            for k in self.selected_boards:
                self.scene.rects[k].translate(step)
            self._move_trail(self.trail.offset + step * self.scale)
            self._moved()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.hand = False
            if not self._pan_origin:
                self.unsetCursor()
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        if self.hand:
            self.hand = False
            self.unsetCursor()
        super().focusOutEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            if self.effects.paint(p, event.region()):
                return
        self._dirty = event.region()
        try:
            self.paint_surface(self)
        finally:
            self._dirty = None

    def paint_rest(self, p, region):
        """All but the desk, the glows and what paint_names does."""
        self._dirty, self._everything = region, False
        try:
            self._paint_rest(p)
        finally:
            self._dirty, self._everything = None, True

    def paint_names(self, p, region):
        self.scene.draw_labels(self, p, self.scene.visible(self), region)
        self.map.paint(self, p)

    def paint_desk(self, p):
        if self.grid:
            p.drawTiledPixmap(self.rect(), self.tile)
        else:
            p.fillRect(self.rect(), QColor(self.colors["desk"]))

    def showEvent(self, event):
        super().showEvent(event)
        self.effects.wake()

    def paint_surface(self, surface):
        with QPainter(surface) as p:
            self.paint_desk(p)
            if not self.scene.multi and self.scene.active and self.options and not self.image.isNull():
                key = self.scene.active
                self.effects.draw(p, key, self.page_rect(), self.scene.glow(key), key in self.effects.chosen(), key in self.highlighted_boards)
            self._paint_rest(p)

    def _paint_rest(self, p):
        self._draw_artwork(p)
        if (not self.scene.multi and self.scene.active in self.highlighted_boards
                and self.options and not self.image.isNull()):
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#80cdff"), 2))
            p.drawRect(self.page_rect().adjusted(-2, -2, 2, 2))
        press = self._board_press
        if press and press.alignment:
            press.alignment.paint(self, p, press)
        if press and press.box is not None:
            p.setBrush(QColor(48, 156, 255, 48))
            p.setPen(QPen(QColor("#80cdff"), 1.5))
            p.drawRect(press.box)
        if self._everything:
            self.map.paint(self, p)

    def _draw_artwork(self, p):
        if self.scene.multi:
            press = self._board_press
            if self.trail.view == self._view_key:
                self.trail.paint(p, QRectF(self.rect()))
            else:
                self.trail.clear()  # the canvas was moved or zoomed
            if press and press.alignment:
                self._draw_group(p, press)
                return
            if (press and press.box is not None and len(self.scene.rects) >= 24
                    and self.background.paint(self, p, self._layer_key(), self._overview)):
                if not press.outlines:
                    press.outlines = {k: r.adjusted(-2, -2, 2, 2) for k, r in self.scene.visible(self).items()}
                added = [r for k, r in press.outlines.items() if k in press.hits and k not in self.kept_boards]
                if added:
                    p.setPen(QPen(QColor("#80cdff"), 2))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRects(added)
                return
            if ((self._panning or self.settle.isActive() or self.trail.alive()) and len(self.scene.rects) >= 24
                    and self.background.paint(self, p, self._layer_key(), self._overview)):
                return
            visible = self.scene.visible(self)
            self.cache.request(visible)
            self.scene.draw(self, p, visible, dirty=self._dirty, everything=self._everything)
            if self.image.isNull() or not self.options or self.scene.active not in visible:
                return
            if self._dirty is not None and not self._dirty.intersects(
                    visible[self.scene.active].adjusted(-REACH, -30, REACH, REACH).toAlignedRect()):
                return
        self._detail(p)

    def _layer_key(self):
        return (self.scene.revision, self.scene.active, self.kept_boards, self.guides,
                self.show_marks, self.inspector_open, self.proof_index)

    def _overview(self, painter, area, keys=None, include=True):
        visible = self.scene.visible(self, area)
        if keys is not None:
            visible = {k: r for k, r in visible.items() if (k in keys) == include}
        self.scene.draw(self, painter, visible, moving=True)
        if self.scene.active in visible and self.options and not self.image.isNull():
            self._detail(painter)

    def _draw_group(self, p, press):
        keys = press.origins
        key = self._layer_key()
        if len(self.scene.rects) > len(keys):
            def stationary(painter, area):
                self._overview(painter, area, keys, False)
            if not self.background.paint(self, p, key, stationary):
                stationary(p, QRectF(self.rect()))
        if len(keys) >= 12:
            def moved(painter, area):
                self._overview(painter, area, keys)
            if self.group.paint(self, p, key, moved, press.alignment.offset):
                return
        center, s = self._center()+self.pan, self.scale
        visible = {k: self.scene.rect(k, s, center) for k in keys}
        self.scene.draw(self, p, visible, moving=True)
        if self.scene.active in visible and self.options and not self.image.isNull():
            self._detail(p)

    def _detail(self, p):
        if self.image.isNull() or not self.options:
            p.setPen(QColor("#dcdcdc"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            return
        box = self.page_rect()
        p.fillRect(box, Qt.GlobalColor.white)
        moving = self.settle.isActive() or self._panning or bool(self._board_press and self._board_press.origins)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not moving)
        image = self.image
        if moving and self.cache and max(box.width(), box.height()) <= self.cache.edge:
            image = self.cache.thumbnail(self.scene.active) or image
        p.drawImage(box, image)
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
            if not self.scene.multi and self.own_rulers:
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
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self._drag[0] if self._drag else self._hover
        top = box.top()
        occupied = -math.inf
        if top >= 55 and not self.scene.multi:
            names = self.panel_names if len(self.panel_names) == len(self.panels) else ()
            for panel in self.panels:
                width = panel.width * s
                left = box.left() + panel.content_left * s
                if width < 27 or left + width < 0 or left > self.width():
                    continue
                name = names[panel.index - 1] if names else f"Panel {panel.index}"
                label = f"{name}   ·   {format_panel_label(panel.width)} mm"
                if p.fontMetrics().horizontalAdvance(label) > width - 22:
                    label = name if names and p.fontMetrics().horizontalAdvance(name) < width - 4 else str(panel.index)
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
