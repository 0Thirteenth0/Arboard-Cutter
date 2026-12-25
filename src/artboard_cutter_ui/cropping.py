"""Choose which part of the artwork prints. The source file stays whole, and so do its vectors."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QDialog, QMenu, QVBoxLayout, QWidget

from src.artboard_cutter_core.batch import validate_profile
from src.artboard_cutter_core.crop import WHOLE, check_crop, span
from src.artboard_cutter_core.errors import error_message
from src.artboard_cutter_core.layout import format_panel_label
from src.artboard_cutter_core.sizing import cropped_size
from src.artboard_cutter_core.white_edges import find_white_edges

from .backend import load_document
from .canvas import preview_image
from .controls import Field, above, label, row
from .render_process import large_source

HANDLES = ("lt", "t", "rt", "r", "rb", "b", "lb", "l")
REACH = 9  # pixels around a side or corner that still take hold of it
LEAST = 0.002  # the smallest share of a side that the mouse can leave


def part_of(image, crop):
    """The kept part of a picture of the whole page."""
    w, h = image.width(), image.height()
    left, top = round(crop[0] * w), round(crop[1] * h)
    return image.copy(left, top, max(1, round(crop[2] * w) - left), max(1, round(crop[3] * h) - top))


class CropView(QWidget):
    """The whole artwork with a frame around what stays. Scroll, zoom and pan work as on the canvas."""

    changed = Signal()
    settled = Signal()

    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.image = self.closer = None
        self.closer_at = None  # the shares of the page that the closer picture shows
        self.size_mm = (1.0, 1.0)
        self.crop = WHOLE
        self.zoom, self.pan = 1.0, QPointF()
        self.hand = False
        self.message = "Loading the artwork…"
        self._drag = self._pan = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(420, 260)
        self.setAccessibleName("Crop frame")
        self.setAccessibleDescription("Drag a side or corner of the frame. Drag inside to move it. Arrow keys move "
                                      "it by 1 mm, with Shift by 10 mm.")
        self._still = QTimer(self, singleShot=True, interval=220)
        self._still.timeout.connect(self.settled)

    # Places

    @property
    def scale(self):
        w, h = self.size_mm
        return self.zoom * min(max(1, self.width() - 56) / w, max(1, self.height() - 56) / h)

    def page(self):
        w, h = self.size_mm
        box = QRectF(0, 0, w * self.scale, h * self.scale)
        box.moveCenter(QPointF(self.width() / 2, self.height() / 2) + self.pan)
        return box

    def place(self, crop):
        box = self.page()
        return QRectF(QPointF(box.x() + crop[0] * box.width(), box.y() + crop[1] * box.height()),
                      QPointF(box.x() + crop[2] * box.width(), box.y() + crop[3] * box.height()))

    def shares(self, pos):
        box = self.page()
        return (pos.x() - box.x()) / box.width(), (pos.y() - box.y()) / box.height()

    def on_show(self):
        """The shares of the page inside the window, or None when it is out of sight."""
        box = self.page()
        seen = box.intersected(QRectF(self.rect()))
        if seen.isEmpty():
            return None
        x0, y0 = self.shares(seen.topLeft())
        x1, y1 = self.shares(seen.bottomRight())
        return max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)

    def hit(self, pos):
        frame = self.place(self.crop)
        if not frame.adjusted(-REACH, -REACH, REACH, REACH).contains(pos):
            return "new"
        # A small frame still needs room inside to move it.
        dx, dy = min(REACH, frame.width() / 4), min(REACH, frame.height() / 4)
        name = "l" if pos.x() < frame.left() + dx else "r" if pos.x() > frame.right() - dx else ""
        name += "t" if pos.y() < frame.top() + dy else "b" if pos.y() > frame.bottom() - dy else ""
        return name or "move"

    # Changes

    def set_crop(self, crop):
        crop = tuple(crop)
        if crop != self.crop:
            self.crop = crop
            self.changed.emit()
            self.update()

    def fit(self):
        self.zoom, self.pan = 1.0, QPointF()
        self._moved()

    def zoom_at(self, factor, pos):
        zoom = max(1.0, min(64.0, self.zoom * factor))
        offset = pos - QPointF(self.width() / 2, self.height() / 2)
        self.pan = offset + (self.pan - offset) * (zoom / self.zoom)
        self.zoom = zoom
        self._moved()

    def _moved(self):
        """Keep some of the artwork in sight, and look closer once the view rests."""
        w, h = (side * self.scale for side in self.size_mm)
        across, down = (max(0.0, (span_ + own) / 2 - 60) for span_, own in ((w, self.width()), (h, self.height())))
        self.pan = QPointF(max(-across, min(across, self.pan.x())), max(-down, min(down, self.pan.y())))
        self._still.start()
        self.update()

    def _dragged(self, pos):
        name, start, before = self._drag
        x, y = (max(0.0, min(1.0, v)) for v in self.shares(pos))
        left, top, right, bottom = before
        if name == "new":
            (left, right), (top, bottom) = sorted((start[0], x)), sorted((start[1], y))
            if min(right - left, bottom - top) < LEAST:
                return
        elif name == "move":
            dx, dy = (a - b for a, b in zip(self.shares(pos), start, strict=True))
            dx, dy = max(-left, min(1 - right, dx)), max(-top, min(1 - bottom, dy))
            left, right, top, bottom = left + dx, right + dx, top + dy, bottom + dy
        else:
            # Keep the distance to the side from where it was taken.
            dx, dy = (a - b for a, b in zip(self.shares(pos), start, strict=True))
            if "l" in name:
                left = max(0.0, min(right - LEAST, left + dx))
            if "r" in name:
                right = min(1.0, max(left + LEAST, right + dx))
            if "t" in name:
                top = max(0.0, min(bottom - LEAST, top + dy))
            if "b" in name:
                bottom = min(1.0, max(top + LEAST, bottom + dy))
        self.set_crop((left, top, right, bottom))

    # Mouse and keys

    def _point(self, name):
        shapes = Qt.CursorShape
        self.setCursor(shapes.CrossCursor if name == "new" else shapes.SizeAllCursor if name == "move"
                       else shapes.SizeHorCursor if name in ("l", "r") else shapes.SizeVerCursor if name in ("t", "b")
                       else shapes.SizeFDiagCursor if name in ("lt", "rb") else shapes.SizeBDiagCursor)

    def mousePressEvent(self, event):
        pos, button = event.position(), event.button()
        if self._drag or self._pan or self.image is None:
            return
        if button == Qt.MouseButton.MiddleButton or self.hand and button == Qt.MouseButton.LeftButton:
            self._pan = pos, self.pan, button
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif button == Qt.MouseButton.LeftButton:
            name = self.hit(pos)
            start = self.shares(pos)
            if name == "new":
                start = tuple(max(0.0, min(1.0, v)) for v in start)
            self._drag = name, start, self.crop

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._pan:
            self.pan = self._pan[1] + pos - self._pan[0]
            self._moved()
        elif self._drag:
            self._dragged(pos)
        elif self.hand:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.image is not None:
            self._point(self.hit(pos))

    def mouseReleaseEvent(self, event):
        if self._pan and event.button() == self._pan[2]:
            self._pan = None
            self.unsetCursor()
        elif self._drag and event.button() == Qt.MouseButton.LeftButton:
            self._drag = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.hand and self.hit(event.position()) == "new":
            self.fit()
        else:
            self.mousePressEvent(event)

    def wheelEvent(self, event):
        event.accept()
        if self._drag or self._pan or self.image is None:
            return
        pixels = event.pixelDelta()
        if not pixels.isNull() and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.pan += QPointF(pixels)
            self._moved()
            return
        ticks = (event.angleDelta().y() if pixels.isNull() else pixels.y()) / 120
        if ticks:
            self.zoom_at(1.12 ** max(-32, min(32, ticks)), event.position())

    def keyPressEvent(self, event):
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if event.key() == Qt.Key.Key_Space:
            self.hand = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif event.key() in arrows and not self._drag:
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx, dy = (n * step / side for n, side in zip(arrows[event.key()], self.size_mm, strict=True))
            left, top, right, bottom = self.crop
            dx, dy = max(-left, min(1 - right, dx)), max(-top, min(1 - bottom, dy))
            self.set_crop((left + dx, top + dy, right + dx, bottom + dy))
        else:
            super().keyPressEvent(event)

    def _drop_hand(self):
        self.hand = False
        if not self._pan:
            self.unsetCursor()

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._drop_hand()
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._drop_hand()
        super().focusOutEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._moved()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor(self.colors["desk"]))
            if self.image is None:
                p.setPen(QColor("#dcdcdc"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
                return
            box = self.page()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.fillRect(box, Qt.GlobalColor.white)
            p.drawImage(box, self.image)
            if self.closer is not None:
                p.drawImage(self.place(self.closer_at), self.closer)
            frame = self.place(self.crop)
            outside, kept = QPainterPath(), QPainterPath()
            outside.addRect(box)
            kept.addRect(frame)
            p.fillPath(outside.subtracted(kept), QColor(9, 16, 26, 176))
            p.setPen(QPen(QColor("#102c48"), 3))
            p.drawRect(frame)
            p.setPen(QPen(QColor("#77dcff"), 1.5))
            p.drawRect(frame)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(QColor("#c9f5ff"))
            p.setPen(QPen(QColor("#102c48"), 1))
            middle = frame.center()
            for name in HANDLES:
                x = frame.left() if "l" in name else frame.right() if "r" in name else middle.x()
                y = frame.top() if "t" in name else frame.bottom() if "b" in name else middle.y()
                p.drawRoundedRect(QRectF(x - 5, y - 5, 10, 10), 2, 2)


class CropDialog(QDialog):
    """chosen() gives the crop, or None for the whole artwork."""

    def __init__(self, studio, key):
        super().__init__(studio)
        self.studio = studio
        self.profile = p = studio.profiles[key]
        self.setWindowTitle("Crop artwork")
        self.setMinimumSize(660, 560)
        self.resize(900, 720)
        now = validate_profile(p, preview=True)
        self.bleed = now.bleed_mm
        across, down = span(p.crop)
        # The whole artwork at the size it prints, which stays the same while the frame moves.
        self.whole_mm = ((sum(now.widths_mm) + 2 * now.bleed_mm) / across, (now.height_mm + 2 * now.bleed_mm) / down)
        self.view = CropView(studio.colors)
        self.view.size_mm = self.whole_mm
        self.view.crop = p.crop or WHOLE
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        self.white = studio.button("Cut white edges", "Set the frame to where the artwork starts", self.find_edges,
                                   kind="outline")
        self.whole = studio.button("Whole artwork", "Set the frame around the whole artwork",
                                   lambda: self.view.set_crop(WHOLE), "reset", "outline")
        for button in (self.white, self.whole):
            button.setAutoDefault(False)
        layout.addWidget(row(label("Drag the frame around what should print", "heading"), None, self.white, self.whole))
        layout.addWidget(self.view, 1)
        self.fields = {}
        for name in ("Width", "Height", "Left", "Top", "Right", "Bottom"):
            field = self.fields[name] = Field()
            field.setFixedWidth(118)
            field.setAccessibleName(f"Keep {name.lower()}" if name in ("Width", "Height") else f"Cut off {name.lower()}")
            field.textEdited.connect(partial(self._typed, name))
            field.editingFinished.connect(self._show_numbers)
        layout.addWidget(row(*(above(f"Keep {n.lower()}" if n in ("Width", "Height") else f"Cut off {n.lower()}", f)
                               for n, f in self.fields.items()), None, spacing=12))
        self.result_text = label("", "sub")
        self.result_text.setWordWrap(True)
        layout.addWidget(self.result_text)
        self.cancel = studio.button("Cancel", "Keep the artwork as it is", self.reject, kind="outline")
        self.apply = studio.button(" Crop", "Print only what is inside the frame", self.accept, kind="action")
        for button in (self.cancel, self.apply):
            button.setFixedHeight(36)
        self.apply.setDefault(True)
        self.cancel.setAutoDefault(False)
        layout.addWidget(row(label("The original file stays whole. Vectors stay vectors.", "sub"), None,
                             self.cancel, self.apply))
        self._gone = Event()
        self._closer = None
        self._note = ""
        self.view.changed.connect(self._changed)
        self.view.settled.connect(self._look_closer)
        self.finished.connect(lambda _result: self._stop())
        self._changed()
        self.view.setFocus()
        shown = None if p.crop else studio.canvas.cache.lookup(key)
        if shown:
            self._loaded(shown[0], None)
        else:
            self.white.setEnabled(False)
            studio.workers.start(partial(self._read, None, self._gone.is_set), self._loaded)

    # Pictures, read beside the window

    def _read(self, crop, cancelled):
        path, page = Path(self.profile.file_path), self.profile.source_page_index
        if large_source(path):
            doc = self.studio.workers.renderer.call("preview", path, page, crop, cancelled=cancelled)
        else:
            doc = load_document(path, page, preview_only=True, cancelled=cancelled, crop=crop)
        return preview_image(doc.image)

    def _loaded(self, image, error):
        if self._gone.is_set():
            return
        if error:
            self.view.message = "Preview unavailable. The numbers below still work."
            self.studio.log(f"[WARN] Cannot render {self.profile.file_path}: {error_message(error)}")
        else:
            self.view.image = image
        self.white.setEnabled(not error)
        self.view.update()

    def _look_closer(self):
        """A sharper picture of what is on show when the usual one is enlarged."""
        view = self.view
        if self._closer:
            self._closer.set()
            self._closer = None
        if view.image is None or view.page().width() * view.devicePixelRatioF() <= view.image.width() * 1.2:
            view.closer = None
            view.update()
            return
        place = view.on_show()
        if place is None or place == view.closer_at and view.closer is not None:
            return
        stop = self._closer = Event()

        def done(image, error):
            if not stop.is_set() and not self._gone.is_set() and not error:
                view.closer, view.closer_at = image, place
                view.update()

        self.studio.workers.start(partial(self._read, place, stop.is_set), done)

    def _stop(self):
        self._gone.set()
        if self._closer:
            self._closer.set()

    def find_edges(self):
        self.white.setEnabled(False)
        self.white.setText("Looking…")
        path, page = Path(self.profile.file_path), self.profile.source_page_index

        def look():
            if large_source(path):
                return self.studio.workers.renderer.call("edges", path, page, cancelled=self._gone.is_set)
            return find_white_edges(path, page, cancelled=self._gone.is_set)

        def done(crop, error):
            if self._gone.is_set():
                return
            self.white.setText("Cut white edges")
            self.white.setEnabled(True)
            if crop:
                self.view.set_crop(crop)
            self._note = error_message(error) if error else "" if crop else "No white edges found."
            self._show_result()

        self.studio.workers.start(look, done)

    # Numbers

    def _numbers(self):
        w, h = self.whole_mm
        left, top, right, bottom = self.view.crop
        return {"Width": (right - left) * w, "Height": (bottom - top) * h, "Left": left * w, "Top": top * h,
                "Right": (1 - right) * w, "Bottom": (1 - bottom) * h}

    def _changed(self):
        self._note = ""
        self._show_numbers()
        self._show_result()

    def _show_numbers(self):
        for name, value in self._numbers().items():
            field = self.fields[name]
            if not (field.hasFocus() and field.isModified()):
                with QSignalBlocker(field):
                    field.setText(format_panel_label(round(value, 3) + 0.0))

    def _typed(self, name, text):
        try:
            value = float(text)
        except ValueError:
            return
        w, h = self.whole_mm
        left, top, right, bottom = self.view.crop
        if name == "Width" and 0 < value <= w * (1 + 1e-9):
            share = min(1.0, value / w)
            left = min(left, 1 - share)
            right = left + share
        elif name == "Height" and 0 < value <= h * (1 + 1e-9):
            share = min(1.0, value / h)
            top = min(top, 1 - share)
            bottom = top + share
        elif name == "Left" and 0 <= value < right * w:
            left = value / w
        elif name == "Top" and 0 <= value < bottom * h:
            top = value / h
        elif name == "Right" and 0 <= value < (1 - left) * w:
            right = 1 - value / w
        elif name == "Bottom" and 0 <= value < (1 - top) * h:
            bottom = 1 - value / h
        else:
            return
        self.view.set_crop((left, top, right, bottom))

    def chosen(self):
        return check_crop(self.view.crop)

    def _show_result(self):
        text, good = "", True
        try:
            widths, height = cropped_size(self.profile, self.chosen())
            width = sum(map(float, widths.split()))
            text = f"Finished size {format_panel_label(width)} × {format_panel_label(float(height))} mm."
            if self.bleed:
                text += f" The {format_panel_label(self.bleed)} mm bleed on each side comes out of what you keep."
        except (ValueError, OverflowError) as exc:
            text, good = str(exc), False
        self.apply.setEnabled(good)
        self.result_text.setText(f"{text}   {self._note}".strip())


class CropActions:
    """Cropping from the canvas, the file list and the bar above the canvas."""

    def crop_artboard(self, key=None):
        key = key or self.active
        if self.busy or key not in self.profiles or not self.piece_editor.apply_fields():
            return
        self._open_board(key)
        p = self.profile
        try:
            if key in self.invalid_totals:
                raise ValueError("Enter valid dimensions before cropping.")
            cropped_size(p, p.crop)
            dialog = CropDialog(self, key)
        except (ValueError, OverflowError) as exc:
            text = str(exc)
            self._status("Enter valid dimensions before cropping." if "could not convert" in text else text,
                         warning=True, temporary=True)
            return
        accepted, crop, whole = dialog.exec(), dialog.chosen(), dialog.view.image
        dialog.deleteLater()
        if accepted and not self.busy and self.active == key:
            self.set_crop(crop, whole)

    def remove_crop(self, key):
        if not self.busy and key in self.profiles and self.piece_editor.apply_fields():
            self._open_board(key)
            self.set_crop(None)

    def _open_board(self, key):
        """Work on this artboard, without changing what is chosen for export when it is part of that."""
        if key not in self.tree.checked:
            self.pick_boards({key})
        if self.active != key:
            self.tree.select_key(key)

    def set_crop(self, crop, whole=None):
        """Crop the active artboard. whole is a picture of the whole page, to show the result at once."""
        p = self.profile
        if crop == p.crop:
            return
        self._commit()
        try:
            p.panel_widths, p.height_mm = cropped_size(p, crop)
        except (ValueError, OverflowError) as exc:
            self._status(str(exc), warning=True, temporary=True)
            return
        p.crop = crop
        self.show_crop(None if whole is None else part_of(whole, crop or WHOLE))
        self._sync(edited=True)
        self._commit()
        self._status("Cropped. The original file stays whole. Ctrl+Z takes it back." if crop else
                     "Showing the whole artwork again. Ctrl+Z takes it back.", temporary=True)

    def show_crop(self, image=None):
        """Draw the active artboard again after its crop changed. image is shown until that is ready."""
        key = self.active
        self.canvas.cache.invalidate(key)
        self.preview(key)
        if image is not None:
            self.canvas.set_image(image)

    # Right-click

    def add_crop_actions(self, menu, key):
        p = self.profiles.get(key)
        if p is None:
            return
        menu.addAction("Change crop…" if p.crop else "Crop…", lambda: self.crop_artboard(key)).setEnabled(
            not self.busy and not p.cuts)
        if p.crop:
            menu.addAction("Remove crop", lambda: self.remove_crop(key)).setEnabled(not self.busy and not p.cuts)

    def _show_menu(self, widget, pos, key):
        if key in self.profiles:
            menu = QMenu(self)
            self.add_crop_actions(menu, key)
            menu.exec(widget.mapToGlobal(pos))
            menu.deleteLater()

    def setup_cropping(self):
        custom = Qt.ContextMenuPolicy.CustomContextMenu
        canvas, rows = self.canvas, self.tree
        canvas.setContextMenuPolicy(custom)
        canvas.customContextMenuRequested.connect(lambda pos: self._show_menu(canvas, pos, self._board_at(pos)))
        rows.setContextMenuPolicy(custom)
        rows.customContextMenuRequested.connect(lambda pos: self._show_menu(rows.viewport(), pos, self._row_at(pos)))

    def _board_at(self, pos):
        found = self.canvas.scene.hit(self.canvas, QPointF(pos))
        return found[0] if found else None

    def _row_at(self, pos):
        item = self.tree.itemAt(pos)
        return None if item is None or item.childCount() else self.tree.children(item)[0]
