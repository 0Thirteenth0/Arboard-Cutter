"""Compact controls for the measurement inspector."""
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRectF,
    QSignalBlocker,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from src.artboard_cutter_core.layout import PanelWidthText
from src.artboard_cutter_core.studio_window import client_animation_enabled


def line(vertical=False):
    rule = QFrame()
    rule.setObjectName("rule")
    (rule.setFixedWidth if vertical else rule.setFixedHeight)(1)
    return rule


def label(text, style="label"):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(style)
    return item


def box(kind="", vertical=False, margins=(0, 0, 0, 0), spacing=8):
    widget = QFrame()
    widget.setObjectName(kind)
    layout = (QVBoxLayout if vertical else QHBoxLayout)(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return widget


def row(*items, spacing=8):
    widget = box(spacing=spacing)
    for item in items:
        if item is None:
            widget.layout().addStretch()
        else:
            widget.layout().addWidget(item)
    return widget


def above(title, widget):
    column = box(vertical=True, spacing=3)
    column.layout().addWidget(label(title))
    column.layout().addWidget(widget)
    widget.setAccessibleName(title)
    return column


class Elided(QLabel):
    """Long local file paths should never force the window to grow."""
    def __init__(self, style):
        super().__init__()
        self.setObjectName(style)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def set_value(self, text, compact="", *, tooltip=""):
        self.full_text = text
        self.setToolTip(tooltip or text)
        self.setAccessibleName(text)
        self.compact = compact
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        metrics, width = self.fontMetrics(), max(0, self.width() - 2)
        text = getattr(self, "full_text", "")
        if metrics.horizontalAdvance(text) > width:
            text = getattr(self, "compact", "") or text
        self.setText(metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, width))


class FolderEdit(QLineEdit):
    """Edit the full destination in place, preserving the last folder when elided."""

    def __init__(self):
        super().__init__()
        self.setObjectName("destination")
        self.setAccessibleName("Output folder path")
        self.setPlaceholderText("Choose a destination on export")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(23)
        self.setAcceptDrops(False)

    def paintEvent(self, event):
        if self.hasFocus() or not self.text():
            return super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setPen(self.palette().text().color())
            rect = self.rect().adjusted(2, 0, -2, 0)
            value = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, rect.width())
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, value)


class Field(QLineEdit):
    def __init__(self, unit="mm"):
        super().__init__()
        self.setAcceptDrops(False)
        self.setMinimumWidth(38)
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        if unit:
            self.unit = label(unit, "unit")
            self.unit.setParent(self)
            self.unit.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.setTextMargins(0, 0, 23 if unit == "mm" else 15, 0)

    def event(self, event):
        # Once a numeric edit is committed, let the window undo that layout
        # change. While typing, retain the line edit's native text history.
        if event.type() == QEvent.Type.ShortcutOverride and (
            (event.matches(QKeySequence.StandardKey.Undo) and not self.isUndoAvailable())
            or (event.matches(QKeySequence.StandardKey.Redo) and not self.isRedoAvailable())
        ):
            event.ignore()
            return False
        return super().event(event)

    def settle(self):
        """What was typed is a layout change now, so from here on Ctrl+Z takes back the change."""
        if self.isUndoAvailable() or self.isRedoAvailable():
            cursor = self.cursorPosition()
            with QSignalBlocker(self):
                self.setText(self.text())
            self.setCursorPosition(cursor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "unit"):
            self.unit.adjustSize()
            self.unit.move(self.width() - self.unit.width() - 10, (self.height() - self.unit.height()) // 2)


class Choice(QComboBox):
    def __init__(self, options, title):
        super().__init__()
        self.setAccessibleName(title)
        self.addItems(options)
        self.setFixedHeight(35)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(self.palette().text().color(), 1.4))
            x, y = self.width() - 17, self.height() // 2
            p.drawLine(x - 4, y - 2, x, y + 2)
            p.drawLine(x, y + 2, x + 4, y - 2)


def studio(widget):
    """The Artboard Cutter window around a control, also when it is a page inside Boothworks."""
    owner = widget
    while owner is not None and not hasattr(owner, "theme"):
        owner = owner.parentWidget()
    return owner or widget.window()


class Inspector(QScrollArea):
    """Ease wheel notches, but keep touchpad scrolling and reduced motion direct."""
    def __init__(self):
        super().__init__()
        bar = self.verticalScrollBar()
        self.motion = QPropertyAnimation(bar, b"value", self)
        self.motion.setDuration(105)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        bar.sliderPressed.connect(self.motion.stop)

    def wheelEvent(self, event):
        bar = self.verticalScrollBar()
        delta = event.angleDelta().y()
        if (event.pixelDelta().y() or not delta or delta % 120 or not client_animation_enabled()
                or studio(self).theme == "High Contrast"):
            self.motion.stop()
            return super().wheelEvent(event)
        origin = self.motion.endValue() if self.motion.state() == self.motion.State.Running else bar.value()
        self.motion.stop()
        target = min(bar.maximum(), max(0, int(origin - delta * .65)))
        self.motion.setStartValue(bar.value())
        self.motion.setEndValue(target)
        self.motion.start()
        event.accept()


class Count(QLineEdit):
    """Keep an unapplied count intact when focus moves to another job."""
    applied = Signal(int)

    def __init__(self):
        super().__init__("1")
        self.setAcceptDrops(False)
        self.returnPressed.connect(lambda: self.applied.emit(self.value()))

    def value(self):
        try:
            value = int(self.text())
        except ValueError:
            return 0
        return value if 1 <= value <= 999 else 0

    def setValue(self, count):
        self.applied.emit(count)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.applied.emit(self.value() + (1 if event.key() == Qt.Key.Key_Up else -1))
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        event.ignore()


class Opacity(QSlider):
    def wheelEvent(self, event):
        event.ignore()


class Switch(QCheckBox):
    def __init__(self, name="Overlap marks"):
        super().__init__()
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 24)
        self.offset = 0.
        self.motion = QVariantAnimation(self)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.setDuration(105)
        self.motion.valueChanged.connect(self._offset)
        self.toggled.connect(self._move)

    def _offset(self, amount):
        self.offset = amount
        self.update()

    def _move(self, checked):
        self.motion.stop()
        end = float(checked)
        if (not self.isVisible() or getattr(studio(self), "_syncing", False)
                or studio(self).theme == "High Contrast" or not client_animation_enabled()):
            self._offset(end)
            return
        self.motion.setStartValue(self.offset)
        self.motion.setEndValue(end)
        self.motion.start()

    def show_share(self, on, count):
        """For several at once. In the middle, some are on and some are off, and the next click turns all on."""
        place = 1.0 if on == count else 0.5 if on else 0.0
        with QSignalBlocker(self):
            self.setChecked(place == 1)
        if self.motion.state() == QVariantAnimation.State.Running and self.motion.endValue() == place:
            return
        self.motion.stop()
        self._offset(place)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        c = studio(self).colors
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor(c["text"]), 1) if self.hasFocus() else Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["accent" if self.isChecked() else "border"]))
            p.drawRoundedRect(QRectF(1, 1, 38, 22), 11, 11)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["panel"] if self.isChecked() else c["sub"]))
            p.drawEllipse(QRectF(4 + 16 * self.offset, 4, 16, 16))


class WidthEdit(Field):
    """Undo and clipboard history keep exact measurements, even for equal labels."""
    measurementChanged = Signal()

    def __init__(self):
        super().__init__("")
        self.value = PanelWidthText()
        self.start = None
        self.history = []
        self.future = []
        self.textChanged.connect(self._capture)
        self.editingFinished.connect(self._compact)

    def display(self, value):
        self.history.clear()
        self.future.clear()
        if not (self.hasFocus() and value == self.value.exact):  # someone may be typing it
            self._show(PanelWidthText.from_saved(value), 0)

    def _show(self, value, cursor):
        self.value = value
        with QSignalBlocker(self):
            if self.text() != value.display:
                self.setText(value.display)
            self.setCursorPosition(min(cursor, len(value.display)))

    def _compact(self):
        if self.value.exact:
            self._show(PanelWidthText.from_saved(self.value.exact), 0)

    def _record(self, value, cursor):
        if value == self.value:
            return
        self.history.append((self.value, cursor))
        self.history = self.history[-60:]
        self.future.clear()
        self.value = value
        self.measurementChanged.emit()

    def _capture(self, text):
        if self.start is not None:
            first, end = self.start
            old = self.value
            if first == end and len(text) < len(old.display):
                # Native Ctrl+Backspace/Delete can remove a whole word.
                first = self.cursorPosition()
                end = first + len(old.display) - len(text)
            reduced = old.edited(old.display[:first] + old.display[end:], index=first)
            updated = reduced.edited(text, index=first)
        else:
            first = self.cursorPosition()
            updated = self.value.edited(text)
        self._record(updated, first)

    def _restore(self, source, target):
        if source:
            value, cursor = source.pop()
            target.append((self.value, self.cursorPosition()))
            self._show(value, cursor)
            self.measurementChanged.emit()

    def undo(self):
        self._restore(self.history, self.future)

    def redo(self):
        self._restore(self.future, self.history)

    def copy(self):
        start = self.selectionStart()
        if start >= 0:
            QApplication.clipboard().setText(self.value.selection(start, self.selectionEnd()))

    def cut(self):
        if self.hasSelectedText():
            self.copy()
            self.replace_selection("")

    def paste(self):
        data = QApplication.clipboard().text()
        if data:
            self.replace_selection(data.replace("\n", " ").replace("\r", " "))

    def _range(self, backspace=False):
        if self.hasSelectedText():
            return self.selectionStart(), self.selectionEnd()
        first = max(0, self.cursorPosition() - int(backspace))
        return first, first

    def replace_selection(self, text):
        # Native QLineEdit emits no textChanged when a paste looks identical.
        # Explicitly splice first so the selected unrounded values still change.
        first, end = self._range()
        old = self.value
        reduced = old.edited(old.display[:first] + old.display[end:], index=first)
        inserted = reduced.display[:first] + text + reduced.display[first:]
        if len(inserted) > self.maxLength():
            studio(self)._status("The pasted width list is too long.", True)
            return
        edited = reduced.edited(inserted, index=first)
        updated = PanelWidthText.from_saved(edited.exact)
        self._record(updated, first)
        self._show(updated, len(updated.display) - (len(old.display) - end))

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride:
            undo, redo = map(event.matches, (QKeySequence.StandardKey.Undo, QKeySequence.StandardKey.Redo))
            if undo or redo:
                own = bool(self.history if undo else self.future)
                event.setAccepted(own)  # otherwise the window undoes the layout change
                return own
        return super().event(event)

    def settle(self):
        self.history.clear()
        self.future.clear()

    def keyPressEvent(self, event):
        standard = QKeySequence.StandardKey
        for key, fn in ((standard.Copy, self.copy), (standard.Cut, self.cut), (standard.Paste, self.paste),
                        (standard.Undo, self.undo), (standard.Redo, self.redo)):
            if event.matches(key):
                fn()
                return
        self.start = self._range(event.key() == Qt.Key.Key_Backspace)
        try:
            super().keyPressEvent(event)
        finally:
            self.start = None

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        for title, method in (("Undo", self.undo), ("Redo", self.redo), ("Cut", self.cut),
                              ("Copy", self.copy), ("Paste", self.paste), ("Select all", self.selectAll)):
            menu.addAction(title, method)
        menu.exec(event.globalPos())
        menu.deleteLater()


class Widths(QWidget):
    """Short lists use individual fields. Longer lists keep full precision per token."""
    def __init__(self, changed, finished):
        super().__init__()
        self.fields = []
        self.changed = changed
        self.finished = finished
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self.setFixedHeight(35)

    def display(self, values, separate):
        if len(values) != len(self.fields):
            for field in self.fields:
                self.layout().removeWidget(field)
                field.hide()
                field.deleteLater()
            self.fields.clear()
            for i in range(len(values)):
                edit = WidthEdit()
                edit.measurementChanged.connect(self.changed)
                edit.editingFinished.connect(self.finished)
                self.layout().addWidget(edit, 1)
                self.fields.append(edit)
        for i, (field, value) in enumerate(zip(self.fields, values, strict=True)):
            field.setAccessibleName(f"Panel {i+1} width (mm)" if separate else "Panel widths in mm")
            field.setToolTip(field.accessibleName() if separate else "Separate widths with spaces or commas.")
            field.display(value)
