"""What the keys do: a line for the tool in use, and a window with all of them."""

from __future__ import annotations

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

SETTING = "keys/shown"  # for every page
ALL = "?"


class KeysBack(QObject):
    """Gives the keys back to the drawing after a click on a button or a choice of a page, as in Illustrator.

    Without it a key such as V for a tool does nothing after a click on a panel, and goes into its next box when the button went away.
    What is reached with Tab keeps the keys, and so does a box that something is typed in.
    """

    def __init__(self, page, view):
        super().__init__(page)
        self.page, self.view = page, view
        self.clicked = None  # the button or list that the mouse went to
        self.passed = None  # where Qt went by itself, because the button is gone or can't be used any more
        QApplication.instance().focusChanged.connect(self._moved)

    def _moved(self, old, now):
        ours, self.passed = old is not None and (old is self.clicked or old is self.passed), None
        if ours and now is not None and not (old.isVisible() and old.isEnabled()):
            self.passed = now
            QTimer.singleShot(0, self, self._back)
        elif isinstance(now, QAbstractButton) or isinstance(now, QComboBox) and not now.isEditable():
            if now is self.clicked:  # back from a window or a menu it opened
                QTimer.singleShot(0, self, self._back)
            elif QApplication.mouseButtons() and self.page.isAncestorOf(now):
                self.clicked = now
                (now.activated if isinstance(now, QComboBox) else now.released).connect(self._let_go, Qt.ConnectionType.SingleShotConnection)
        elif now is not None and self.page.isAncestorOf(now):
            self.clicked = None

    def _let_go(self, *_):
        QTimer.singleShot(0, self, self._back)

    def _back(self):
        now = QApplication.focusWidget()
        if now is not None and now in (self.clicked, self.passed) and not QApplication.mouseButtons():
            self.view.setFocus()


def cap(text):
    """A key, drawn as on a keyboard."""
    label = QLabel(text)
    label.setObjectName("cap")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


class Keys(QFrame):
    """What Ctrl, Alt, Shift and others do with the tool in use. It stands where results are said, while there are none."""

    asked = Signal()  # to see all of them
    changed = Signal()

    def __init__(self, settings):
        super().__init__()
        self.setObjectName("float")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to see all keys (?)")
        self.setAccessibleName("All keys")
        self.settings = settings
        self.on = settings.value(SETTING, True, bool)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(12, 5, 12, 5)
        self.row.setSpacing(6)
        self.now, self.pairs = None, []
        self.hide()

    def show_keys(self, rows):
        """rows: (key, what it does), the most useful first."""
        rows = [*rows, (ALL, "All keys")]
        if rows == self.now:
            return
        self.now = rows
        for pair in self.pairs:
            for label in pair:
                self.row.removeWidget(label)
                label.hide()
                label.deleteLater()
        self.pairs = []
        for n, (key, text) in enumerate(rows):
            pair = cap(key), QLabel(text)
            pair[1].setContentsMargins(0, 0, 0 if n == len(rows) - 1 else 10, 0)
            for label in pair:
                self.row.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
            self.pairs.append(pair)
        self.changed.emit()

    def turn(self, on):
        """Show this line or not, on every page from its next start."""
        self.on = on
        self.settings.setValue(SETTING, on)
        self.changed.emit()

    def fit(self, room):
        """Leave out the last ones until it fits in this width. Returns its size, or nothing when there is no room or it is off."""
        if not self.on or not self.pairs:
            return None
        self.ensurePolished()
        for pair in self.pairs:
            for label in pair:
                label.ensurePolished()
        wide = [sum(label.sizeHint().width() + self.row.spacing() for label in pair) for pair in self.pairs]
        margins = self.row.contentsMargins()
        total = sum(wide) + margins.left() + margins.right() - self.row.spacing() + 2
        shown = len(wide) - 1
        while total > room and shown:
            shown -= 1
            total -= wide[shown]
        if total > room:
            return None
        for n, pair in enumerate(self.pairs):
            for label in pair:
                label.setVisible(n < shown or n == len(self.pairs) - 1)
        return QSize(total, self.sizeHint().height())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.asked.emit()


def in_menu(menu):
    """The commands of a menu that have a key: [(key, name)], also those deeper in it."""
    rows = []
    for action in menu.actions():
        if action.menu():
            rows += in_menu(action.menu())
        elif action.shortcuts():
            rows.append((" or ".join(k.toString(QKeySequence.SequenceFormat.NativeText) for k in action.shortcuts()), action.text().replace("&", "").rstrip("…")))
    return rows


class AllKeys(QDialog):
    """Every key of a page, with a field to find one."""

    COLUMNS = 3

    def __init__(self, name, groups, parent=None):
        """groups: [(title, [(key, what it does)])]"""
        super().__init__(parent)
        self.setWindowTitle(f"Keys in {name}")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box = QVBoxLayout(self)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a key or a command")
        self.find.setAccessibleName("Find a key or a command")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self._find)
        box.addWidget(self.find)
        inside = QWidget()
        inside.setObjectName("clear")
        across = QHBoxLayout(inside)
        across.setSpacing(28)
        columns, tall = [], [0] * self.COLUMNS
        for _ in tall:
            column = QVBoxLayout()
            column.setSpacing(14)
            across.addLayout(column, 1)
            columns.append(column)
        self.groups = []
        for title, rows in groups:
            if not rows:
                continue
            n = tall.index(min(tall))
            tall[n] += len(rows) + 2
            block = QWidget()
            grid = QGridLayout(block)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setVerticalSpacing(5)
            grid.setHorizontalSpacing(10)
            grid.setColumnStretch(1, 1)
            head = QLabel(title)
            head.setObjectName("floatTitle")
            grid.addWidget(head, 0, 0, 1, 2)
            shown = []
            for at, (key, text) in enumerate(rows, 1):
                pair = cap(key), QLabel(text)
                pair[1].setWordWrap(True)
                grid.addWidget(pair[0], at, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                grid.addWidget(pair[1], at, 1)
                shown.append((f"{key} {text}".casefold(), pair))
            columns[n].addWidget(block)
            self.groups.append((title.casefold(), block, shown))
        for column in columns:
            column.addStretch()
        area = QScrollArea()
        area.setObjectName("clear")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(inside)
        box.addWidget(area, 1)
        self.resize(1040, 680)
        self.find.setFocus()

    def _find(self, text):
        words = text.casefold().split()
        for title, block, rows in self.groups:
            found = [all(word in f"{title} {line}" for word in words) for line, _pair in rows]
            for on, (_line, pair) in zip(found, rows):
                for label in pair:
                    label.setVisible(on)
            block.setVisible(any(found))
