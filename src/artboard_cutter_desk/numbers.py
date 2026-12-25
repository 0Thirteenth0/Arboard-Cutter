"""Number boxes for every page. They work out sums and other units, as in Illustrator: 600/2, 2in, 5cm + 3, 50%.

Enter, Tab and a click anywhere else take what was typed. Esc puts the old value back. The Up and Down keys change it
by one, with Shift by ten.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QPen, QValidator
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QDoubleSpinBox, QLineEdit, QSpinBox

from . import look

UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, '"': 25.4, "ft": 304.8, "'": 304.8, "pt": 25.4 / 72}
AMOUNT = re.compile(r"""\s*(\d+\.?\d*|\.\d+)\s*(mm|cm|m|in|ft|pt|["'%])?\s*""", re.IGNORECASE)
SIGNS = str.maketrans({"×": "*", "x": "*", "X": "*", "÷": "/", "−": "-"})
DONE = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Backtab)


def work_out(text, unit="mm", now=0.0):
    """The value of a small sum such as 100/2, 2in or 5cm + 3, or None. A plain number is in the field's own unit, and % is a share of now."""
    text, at, sign = text.strip().translate(SIGNS), 0, 1.0
    total = part = None
    how = "+"
    while True:
        if found := re.match(r"\s*([+-])", text[at:]):  # a sign in front of a number
            sign, at = (-1.0 if found[1] == "-" else 1.0), at + found.end()
        found = AMOUNT.match(text, at)
        if not found:
            return None
        value, own = sign * float(found[1]), (found[2] or "").lower()
        if own == "%" and unit != "%":
            value *= now / 100
        elif own and own != unit:
            if own not in UNITS or unit not in UNITS:
                return None
            value *= UNITS[own] / UNITS[unit]
        if how in "+-":
            total, part = (total or 0.0) + (part or 0.0), value if how == "+" else -value
        elif how == "*":
            part *= value
        elif not value:
            return None
        else:
            part /= value
        at, sign = found.end(), 1.0
        if at == len(text):
            return total + part
        how, at = text[at], at + 1
        if how not in "+-*/":
            return None


class _Sums:
    """What the boxes for lengths and for counts share."""

    can_be_empty = False  # whether emptying the box takes its value away, instead of bringing the old one back

    def _begin(self, low, high, name, suffix, width):
        self.setRange(low, high)
        self.setSuffix(suffix)
        self.setKeyboardTracking(False)
        self.setAccessibleName(name)
        self.setMinimumWidth(width)
        self.setCorrectionMode(QAbstractSpinBox.CorrectionMode.CorrectToPreviousValue)

    def _round(self, value):
        return round(value)

    def _worked_out(self, text):
        text = text.removeprefix(self.prefix()).removesuffix(self.suffix())
        text = text.replace(",", ".") if self.locale().decimalPoint() == "," else text.replace(",", "")
        if self.specialValueText() and text == self.specialValueText() or self.can_be_empty and not text.strip():
            return self.minimum()
        return work_out(text, self.suffix().strip(), self.value())

    def validate(self, text, at):
        value = self._worked_out(text)
        good = value is not None and self.minimum() <= self._round(value) <= self.maximum()
        return (QValidator.State.Acceptable if good else QValidator.State.Intermediate), text, at

    def valueFromText(self, text):
        value = self._worked_out(text)
        return self.value() if value is None else self._round(value)

    def show_value(self, value):
        with QSignalBlocker(self):
            self.setValue(value)

    def wheelEvent(self, event):
        event.ignore()  # scrolling the panel must not change sizes

    def event(self, event):
        """Ctrl+Z and Ctrl+Y belong to the page, unless something is being typed."""
        if event.type() == QEvent.Type.ShortcutOverride and not self.lineEdit().isModified() and (event.matches(QKeySequence.StandardKey.Undo) or event.matches(QKeySequence.StandardKey.Redo)):
            event.ignore()
            return False
        return super().event(event)

    def keyPressEvent(self, event):
        key, up = event.key(), Qt.Key.Key_Up
        if key == Qt.Key.Key_Escape and self.lineEdit().isModified():
            self.show_value(self.value())
            self.lineEdit().setText(self.prefix() + self.textFromValue(self.value()) + self.suffix())
            self.selectAll()
        elif key in (up, Qt.Key.Key_Down) and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.stepBy(10 if key == up else -10)
        else:
            words = self.specialValueText()
            if words.strip() and self.lineEdit().text() == words and (event.text().isprintable() and event.text() or key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete)):
                self.selectAll()  # typing replaces words such as "Not set", wherever the cursor is in them
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QApplication.instance().installEventFilter(self)

    def focusOutEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        super().focusOutEvent(event)

    def eventFilter(self, watched, event):
        """A click on something that takes no focus, such as a tool button or an empty spot, counts as leaving the box too."""
        if event.type() == QEvent.Type.MouseButtonPress and watched.isWidgetType() and self.hasFocus():
            if not QRect(self.mapToGlobal(self.rect().topLeft()), self.size()).contains(event.globalPosition().toPoint()):
                self.interpretText()
        return False


class Number(_Sums, QDoubleSpinBox):
    """A length, in millimetres unless it says otherwise. It reports only what the person typed."""

    def __init__(self, low, high, name, suffix=" mm", decimals=2, width=84):
        super().__init__()
        self.setDecimals(decimals)
        self._begin(low, high, name, suffix, width)

    def _round(self, value):
        return round(value, self.decimals())

    def textFromValue(self, value):
        """Without zeros that say nothing: 600 and not 600.00."""
        text, point = super().textFromValue(value), self.locale().decimalPoint()
        return text.rstrip("0").rstrip(point) if point in text else text


class Count(_Sums, QSpinBox):
    """A whole number, such as a quantity."""

    def __init__(self, low=0, high=99, name="", suffix="", width=0):
        super().__init__()
        self._begin(low, high, name, suffix, width)


def is_sum(text):
    """Whether there is something to work out, and not only a number."""
    return bool(re.search(r"[\d.)a-z%\"']\s*[-+*/×÷−xX]\s*[\d.]", text)) or bool(re.search(r"\d\s*(mm|cm|m|in|ft|pt|[\"'%])\s*$", text, re.IGNORECASE))


class LineSums(QObject):
    """Lets the plain text fields of a page work out sums too, for Artboard Cutter and LIT, which have boxes of their own.

    unit(field) gives the unit of a QLineEdit that holds a number, or None for one that holds words.
    """

    def __init__(self, page, unit):
        super().__init__(page)
        self.page, self.unit = page, unit
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.key() in DONE or kind == QEvent.Type.FocusOut:
            field = watched
        elif kind == QEvent.Type.MouseButtonPress and watched.isWidgetType():
            field = QApplication.focusWidget()
            if field is watched:
                return False
        else:
            return False
        if isinstance(field, QLineEdit) and not field.isReadOnly() and is_sum(field.text()) and self.page.isAncestorOf(field):
            unit = self.unit(field)
            value = None if unit is None else work_out(field.text(), unit)
            if value is not None:
                field.selectAll()
                field.insert(f"{value:.4f}".rstrip("0").rstrip("."))  # as if it was typed
        return False


def paint_fields(p, mouse, room, rows):
    """Sizes beside the mouse while something is drawn. rows are (words, whether it was typed, whether the next number goes there)."""
    font = QFont(p.font())
    font.setPixelSize(12)
    font.setBold(True)
    p.setFont(font)
    wide = [p.fontMetrics().horizontalAdvance(words) + 16 for words, _typed, _active in rows]
    x = max(room.left() + 4, min(mouse.x() + 16, room.right() - sum(wide) - 4 * len(wide)))
    y = max(room.top() + 4, min(mouse.y() + 18, room.bottom() - 28))
    for (words, typed, active), w in zip(rows, wide):
        box = QRectF(x, y, w, 24)
        p.setPen(QPen(QColor("#ffd24a" if active else "#6aa8ff"), 2 if active else 1))
        p.setBrush(QColor("#1f6feb" if typed else look.FIELD))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor("#ffffff"))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), words)
        x += w + 4
