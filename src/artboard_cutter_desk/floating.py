"""The big canvas layout: a canvas that fills the page, with the buttons and tools floating over its edges.

    undo, files, menu      hints           save, main button
                          canvas
    lists                  tools                        view

A page with steps, such as CNC, has them at the top in the middle, with a row for the place and size below. Its hints stand above the tools then.
"""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRect, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from . import look, navigation
from .widgets import BottomLine

EDGE = 10  # between what floats and the edge of the canvas, and between two things that float
QUICK, SIGN = 36, 20  # the size of a button that is only an icon, and of the icon
WIDEN = 130  # milliseconds in which it shows its name
SOON, AWAY = 120, 350  # milliseconds until the tools behind a button open under the mouse, and until they leave with it
SAID = 8000  # milliseconds a result can be read


class Tool(NamedTuple):
    key: object  # what the page calls it
    name: str
    keys: str  # its shortcut, as text
    help: str
    icon: QIcon


def flat(text, tip, action, icon="", checkable=False):
    """A button for a pill: an icon with a name, or only one of them. Without a name the tip says what it is."""
    button = QToolButton()
    button.setObjectName("flat")
    button.setText(text)
    button.setToolTip(tip)
    button.setAccessibleName(text or tip.split(" (")[0])
    button.setCheckable(checkable)
    button.clicked.connect(lambda *_: action())
    if icon:
        button.setIcon(look.icon(icon))
        button.setIconSize(QSize(18, 18) if text else QSize(20, 20))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text else Qt.ToolButtonStyle.ToolButtonIconOnly)
    return button


def main(text, tip, action):
    """The page's main button, in its color."""
    button = QPushButton(text)
    button.setObjectName("primary")
    button.setToolTip(tip)
    button.clicked.connect(lambda *_: action())
    return button


def under(menu, button):
    """Open a menu below a button at the top."""
    menu.popup(button.mapToGlobal(QPoint(0, button.height() + 8)))


def over(menu, button):
    """Open a menu above a button at the bottom."""
    menu.popup(button.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 8)))


class Pill(QFrame):
    """A few buttons in a row that float over the canvas."""

    def __init__(self, *widgets, spare=()):
        super().__init__()
        self.setObjectName("float")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.spare = spare  # what a narrow canvas leaves out, the first one first. Each has to be in the menu too.
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 5, 5, 5)
        row.setSpacing(5)
        for widget in widgets:
            row.addWidget(widget)

    def need(self):
        self.layout().invalidate()
        return self.sizeHint()


def post():
    """A line between groups of buttons."""
    line = QFrame()
    line.setObjectName("post")
    return line


class Quick(QToolButton):
    """An icon that widens and shows its name while it is switched on or under the mouse.

    action is called on a click, or menu() makes the menu that opens. It stays wide while that is open.
    """

    widened = Signal()
    stays = True  # wide while it is switched on

    def __init__(self, name, tip, sign, action=None, menu=None, checkable=False):
        super().__init__()
        self.setObjectName("flat")
        self.setCheckable(checkable)
        self.setFixedHeight(QUICK)
        self.make = menu
        self.share = 0.0  # how far it is open
        self.over = self.busy = False
        self.motion = QVariantAnimation(self, duration=WIDEN, easingCurve=QEasingCurve(QEasingCurve.Type.OutCubic))
        self.motion.valueChanged.connect(self._to)
        self.toggled.connect(self.turn)
        if menu:
            self.clicked.connect(self._open)
        elif action:
            self.clicked.connect(lambda *_: action())
        self.call(name, tip, sign)

    def call(self, name, tip, sign):
        """Give it another name, tip and icon."""
        self.name, self.sign = name, look.icon(sign) if isinstance(sign, str) else sign
        self.setAccessibleName(name)
        self.setToolTip(tip)
        self._to(self.share)

    def room(self):
        """How much wider it gets."""
        return self.fontMetrics().horizontalAdvance(self.name) + 12

    def _to(self, share):
        self.share = share
        wide = QUICK + round(self.room() * share)
        if wide != self.width() or self.minimumWidth() != wide:
            self.setFixedWidth(wide)
            self.widened.emit()
        self.update()

    def turn(self, *_):
        """Widen or not, as it should be now."""
        end = 1.0 if self.over or self.busy or self.stays and self.isChecked() else 0.0
        self.motion.stop()
        if self.isVisible() and navigation.animated():
            self.motion.setStartValue(self.share)
            self.motion.setEndValue(end)
            self.motion.start()
        else:
            self._to(end)

    def _open(self):
        menu = self.make()
        if menu:
            self.busy = True
            menu.aboutToHide.connect(self._closed)
            top = self.mapToGlobal(QPoint(0, 0))
            above = top.y() - menu.sizeHint().height() - 8
            menu.popup(QPoint(top.x(), above if above >= self.screen().availableGeometry().top() else top.y() + self.height() + 8))

    def _closed(self):
        self.busy, self.over = False, self.underMouse()
        self.turn()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.over = self.isEnabled()
        self.turn()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.over = False
        self.turn()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.over = False
        self.turn()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "name"):
            self._to(self.share)

    def paintEvent(self, event):
        super().paintEvent(event)  # only the background, because Qt knows of no text or icon here
        painter = QPainter(self)
        edge = (QUICK - SIGN) // 2
        self.sign.paint(painter, QRect(edge, edge, SIGN, SIGN), mode=QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled)
        if self.share > 0:
            painter.setOpacity(self.share)
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.setClipRect(QRect(0, 0, self.width() - 3, self.height()))
            painter.drawText(QRect(QUICK - 1, 0, 600, self.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.name)


class Switch(Quick):
    """Something that is on or off. Its color says which, and only the mouse widens it."""

    stays = False

    def __init__(self, name, tip, sign, turned, on=False):
        super().__init__(name, tip, sign, checkable=True)
        self.setChecked(on)
        self.clicked.connect(turned)


class Icons(Pill):
    """A row with Quick buttons. While they widen it stays centered on `middle`, inside `limits`."""

    def __init__(self, *widgets):
        super().__init__(*widgets)
        self.layout().setSpacing(2)
        self.middle, self.limits = 0, (0, 0)

    def watch(self, buttons):
        for button in buttons:
            button.widened.connect(self.settle)

    def settle(self):
        if self.limits[1] > self.limits[0]:
            size = self.need()
            wide = min(size.width(), self.limits[1] - self.limits[0])
            self.setGeometry(max(self.limits[0], min(self.middle - wide // 2, self.limits[1] - wide)), self.y(), wide, size.height())
            self.layout().activate()


class Row(Icons):
    """What stands in the place of the tools where there is nothing to draw with."""

    TALL = 46

    def fit(self, room):
        return self.need().width() <= room

    def need(self):
        size = super().need()
        return QSize(size.width(), max(size.height(), self.TALL))

    def anything(self):
        row = self.layout()
        return any(not row.itemAt(n).widget().isHidden() for n in range(row.count()))


class ToolButton(Quick):
    """One tool."""

    def __init__(self, tool):
        super().__init__(tool.name, "", tool.icon, checkable=True)
        self.setObjectName("tool")
        self.show_tool(tool)

    def show_tool(self, tool):
        self.tool = tool
        self.call(tool.name, f"<b>{tool.name}</b> ({tool.keys})<br>{tool.help}", tool.icon)
        self.setAccessibleName(f"{tool.name} ({tool.keys})")


class Flyout(QFrame):
    """The tools that share a button, above it. It opens under the mouse and leaves with it."""

    def __init__(self, family, tools):
        super().__init__()
        self.setObjectName("float")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.family = family
        box = QVBoxLayout(self)
        box.setContentsMargins(5, 5, 5, 5)
        box.setSpacing(1)
        self.rows = {}
        for tool in tools:
            row = QToolButton()
            row.setObjectName("row")
            row.setText(tool.name)
            row.setIcon(tool.icon)
            row.setIconSize(QSize(SIGN, SIGN))
            row.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row.setToolTip(tool.help)
            row.setAccessibleName(f"{tool.name} ({tool.keys})")
            key = QLabel(tool.keys)
            key.setObjectName("cap")
            key.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            inside = QHBoxLayout(row)
            inside.setContentsMargins(0, 0, 8, 0)
            inside.addStretch()
            inside.addWidget(key, 0, Qt.AlignmentFlag.AlignVCenter)
            row.clicked.connect(lambda _=False, key=tool.key: family.pick(key))
            box.addWidget(row)
            self.rows[tool.key] = row

    def open(self):
        self.setParent(self.family.bar.parentWidget())
        self.ensurePolished()
        wide = 0
        for row in self.rows.values():
            row.ensurePolished()
            key = row.findChild(QLabel)
            key.ensurePolished()
            wide = max(wide, row.fontMetrics().horizontalAdvance(row.text()) + SIGN + 50 + key.sizeHint().width())
        for row in self.rows.values():
            row.setMinimumWidth(wide)
        self.adjustSize()
        home, at = self.parentWidget(), self.family.mapTo(self.parentWidget(), QPoint(0, 0))
        self.move(max(EDGE, min(at.x() - 5, home.width() - self.width() - EDGE)), at.y() - self.height() - 2 * EDGE + 4)
        self.show()
        self.raise_()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.family.away.start()

    def keyPressEvent(self, event):
        rows = list(self.rows.values())
        now = next((n for n, row in enumerate(rows) if row.hasFocus()), 0)
        if event.key() == Qt.Key.Key_Escape:
            self.family.shut()
            self.family.setFocus()
        elif event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            rows[(now + (1 if event.key() == Qt.Key.Key_Down else -1)) % len(rows)].setFocus()
        else:
            super().keyPressEvent(event)


class Family(ToolButton):
    """Related tools that share one button. Pointing at it shows them all, and a click takes the one that was used last."""

    chosen = Signal(object)

    def __init__(self, tools, bar):
        self.tools, self.bar = {tool.key: tool for tool in tools}, bar
        super().__init__(tools[0])
        self.flyout = Flyout(self, tools)
        self.flyout.hide()
        self.soon = QTimer(self, singleShot=True, interval=SOON)
        self.soon.timeout.connect(self.open)
        self.away = QTimer(self, singleShot=True, interval=AWAY)
        self.away.timeout.connect(self._left)
        self.clicked.connect(self._click)
        self.destroyed.connect(self.flyout.deleteLater)

    def show_tool(self, tool):
        super().show_tool(tool)
        self.setToolTip("")  # the others open here instead
        self.setAccessibleDescription("Shares its button with related tools. Press the Up key to see them.")

    def turn_to(self, key):
        """Show this tool as the one in use, if it is one of these."""
        if key in self.tools:
            self.show_tool(self.tools[key])
        self.setChecked(key in self.tools)

    def pick(self, key):
        self.shut()
        self.chosen.emit(key)

    def open(self):
        self.soon.stop()
        self.away.stop()
        self.busy = True
        for key, row in self.flyout.rows.items():
            row.setProperty("now", self.isChecked() and key == self.tool.key)
            row.style().polish(row)
        self.flyout.open()
        self.turn()

    def shut(self):
        self.soon.stop()
        self.away.stop()
        self.busy = False
        self.flyout.hide()
        self.turn()

    def _left(self):
        if not self.underMouse() and not self.flyout.underMouse():
            self.shut()

    def _click(self):
        """A press toggles it, but only a tool that was chosen may switch it on."""
        self.chosen.emit(self.tool.key)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.away.stop()
        self.soon.start()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.soon.stop()
        if self.busy:
            self.away.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.shut()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.open()
            self.flyout.rows[self.tool.key].setFocus()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(look.MUTED))
        right, low = self.width() - 4, self.height() - 4
        painter.drawPolygon(QPolygonF([QPointF(right, low), QPointF(right - 5, low), QPointF(right, low - 5)]))


class ToolBar(Icons):
    """All tools in one row, as icons. The one in use and the one under the mouse show their names."""

    chosen = Signal(object)

    def __init__(self, groups, families=(), last=(), always=()):
        """groups: rows of Tool with a line between them. always: keys that share a button.
        families: keys that share one when there is little room, the first ones first. last: widgets at the end."""
        super().__init__()
        row = self.layout()
        self.buttons, self.families, self.always = {}, [], len(always)
        families = (*always, *families)
        starts = {keys[0]: keys for keys in families}
        tools = {tool.key: tool for group in groups for tool in group}
        for n, group in enumerate(groups):
            if n:
                row.addWidget(post())
            for tool in group:
                if tool.key in starts:
                    shared = Family([tools[key] for key in starts[tool.key]], self)
                    shared.chosen.connect(self.chosen)
                    row.addWidget(shared)
                    self.families.append((starts[tool.key], shared))
                button = ToolButton(tool)
                button.clicked.connect(lambda _=False, key=tool.key: self.chosen.emit(key))
                row.addWidget(button)
                self.buttons[tool.key] = button
        self.families.sort(key=lambda family: families.index(family[0]))
        for n, widget in enumerate(last):
            if not n:
                row.addWidget(post())
            row.addWidget(widget)
        self.quick = [*self.buttons.values(), *(shared for _keys, shared in self.families), *(widget for widget in last if isinstance(widget, Quick))]
        self.steps = len(self.families) - self.always + 1
        self.step = -1
        self.widths = []  # of every step, with the longest names open
        self._take(0)
        self.watch(self.quick)

    def set_tool(self, key):
        for name, button in self.buttons.items():
            button.setChecked(name == key)
        for _keys, shared in self.families:
            shared.turn_to(key)

    def _take(self, step):
        """0 shows everything, and each step after it folds one more family."""
        if step == self.step:
            return
        self.step = step
        for n, (keys, shared) in enumerate(self.families):
            folded = n < step + self.always
            shared.setVisible(folded)
            for key in keys:
                self.buttons[key].setVisible(not folded)

    def _measure(self):
        for widget in (self, *self.findChildren(QWidget)):
            widget.ensurePolished()
        self.widths = []
        for step in range(self.steps):
            self._take(step)
            shown = [button for button in self.quick if not button.isHidden()]
            names = sorted((button.room() for button in shown), reverse=True)[:2]
            self.widths.append(self.need().width() - sum(button.width() - QUICK for button in shown) + sum(names))

    def fit(self, room):
        """Show as much as fits in this width, with room for the names. Returns whether it fits at all."""
        if not self.widths:
            self._measure()
        step = next((n for n, wide in enumerate(self.widths) if wide <= room), self.steps - 1)
        self._take(step)
        return self.widths[step] <= room

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self.widths = []


class Saying(QFrame):
    """The line of a page that says hints and results, floating at the top. It is away when there is nothing to say.

    A hint stays as long as its tool is in use, or makes way for its keys. A result stays long enough to read it.
    """

    changed = Signal()

    class Line(BottomLine):
        said = Signal(bool)

        def setText(self, text):
            super().setText(text)
            self.said.emit(True)

        def warn(self, text):
            super().warn(text)
            self.said.emit(False)  # the popup says it

    def __init__(self, page, quiet, hints, *beside):
        """quiet: the text that means nothing is said. hints: texts that stay."""
        super().__init__()
        self.setObjectName("float")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.quiet, self.hints = quiet, hints
        self.passing = False  # hints leave too, for the keys of the tool that stand here then
        self.line = Saying.Line(page, quiet)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 6, 14, 6)
        row.setSpacing(10)
        row.addWidget(self.line, 1)
        for widget in beside:
            row.addWidget(widget)
            widget.installEventFilter(self)
        self.beside = beside
        self.time = QTimer(self, singleShot=True, interval=SAID)
        self.time.timeout.connect(self._over)
        self.line.said.connect(self._say)
        self.hide()

    def _say(self, on):
        text = self.line.text()
        on = on and bool(text) and text != self.quiet
        self.setVisible(on)
        self.line.setToolTip(text)
        if on and (self.passing or text not in self.hints):
            self.time.start()
        else:
            self.time.stop()
        self.changed.emit()

    def _over(self):
        if any(not widget.isHidden() for widget in self.beside):
            self.time.start()  # still at work
        else:
            self.hide()
            self.changed.emit()

    def eventFilter(self, _widget, event):
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent):
            self.changed.emit()
        return False

    def need(self):
        self.ensurePolished()
        self.line.ensurePolished()
        across = self.line.fontMetrics().horizontalAdvance(self.line.text()) + 34
        return QSize(across + sum(widget.width() + 10 for widget in self.beside if not widget.isHidden()), self.sizeHint().height())


class Stage(QWidget):
    """The canvas, with room for windows that float over it.

    They are beside the canvas and not in it, so its one-letter shortcuts don't fire while typing.
    """

    resized = Signal()

    def __init__(self, canvas):
        super().__init__()
        self.canvas = canvas
        canvas.setParent(self)
        self.left = self.right = self.low_left = self.low_right = self.tools = self.saying = self.keys = self.steps = self.strip = None
        self.inset = lambda: 0  # what rulers take at the top and left
        self.above = self.below = 0  # the height that the buttons and the tools take

    def furnish(self, left, right, low_left, low_right, tools, saying, keys=None, steps=None, strip=None):
        """Put the buttons and tools over the canvas. keys is a Keys line for the tool in use.

        steps is a Pill for the middle of the top, and strip a row below it that `fit`s in a width, such as SizeStrip.
        """
        self.left, self.right, self.low_left, self.low_right, self.tools, self.saying = left, right, low_left, low_right, tools, saying
        for part in (left, right, low_left, low_right, tools, saying):
            part.setParent(self)
            part.setVisible(part is not saying)
        saying.changed.connect(self._place_saying)
        if keys:
            self.keys, saying.passing = keys, True
            keys.setParent(self)
            keys.changed.connect(self._place_saying)
        self.steps, self.strip = steps, strip
        for part in (steps, strip):
            if part:
                part.setParent(self)
                part.show()
        self.arrange()

    def free(self):
        """Where windows can float: below the buttons and above the tools."""
        inset = self.inset()
        return QRect(QPoint(inset + EDGE, inset + EDGE + self.above), QPoint(self.width() - EDGE - 1, self.height() - EDGE - self.below - 1))

    def covered(self):
        """The height at the top and bottom to leave free when the view is fitted."""
        return self.inset() + self.above, self.below + (self.left.height() + EDGE if self.steps and self.keys and self.keys.on else 0)

    def arrange(self):
        """Give everything that floats its place."""
        if self.tools is None:
            return
        inset = self.inset()
        x0, x1, y0, y1 = inset + EDGE, self.width() - EDGE, inset + EDGE, self.height() - EDGE
        for part in (self.left, self.right):
            for widget in part.spare:
                widget.show()
        size = {part: part.need() for part in (self.left, self.right, self.low_left, self.low_right)}
        between = self.steps.need().width() + EDGE if self.steps else 0
        for part in (self.left, self.right):
            for widget in part.spare:
                if size[self.left].width() + size[self.right].width() + EDGE + between <= x1 - x0:
                    break
                widget.hide()
                size[part] = part.need()
        tall = max(size[self.left].height(), size[self.right].height())
        self.left.setGeometry(QRect(QPoint(x0, y0), QSize(size[self.left].width(), tall)))
        self.right.setGeometry(QRect(QPoint(x1 - size[self.right].width(), y0), QSize(size[self.right].width(), tall)))
        self.above = tall + EDGE
        if self.steps:
            start, end, wide = self.left.geometry().right() + 1 + EDGE, self.right.x() - EDGE, self.steps.need().width()
            beside = wide <= end - start
            x = max(start, min((self.width() + inset - wide) // 2, end - wide)) if beside else max(x0, (self.width() + inset - wide) // 2)
            self.steps.setGeometry(x, y0 if beside else y0 + self.above, wide, tall)
            self.above += 0 if beside else tall + EDGE
        if self.strip:
            need = self.strip.fit(x1 - x0)
            self.strip.setGeometry(max(x0, (self.width() + inset - need.width()) // 2), y0 + self.above, need.width(), need.height())
            self.above += need.height() + EDGE

        low = max(size[self.low_left].height(), size[self.low_right].height())
        start, end = x0 + size[self.low_left].width() + EDGE, x1 - size[self.low_right].width() - EDGE
        beside = self.tools.fit(end - start)
        if not beside:  # the small ones go above it
            start, end = x0, x1
            self.tools.fit(end - start)
        need = self.tools.need()
        self.tools.move(self.tools.x(), y1 - need.height())
        self.tools.middle, self.tools.limits = (self.width() + inset) // 2, (start, end)
        self.tools.settle()
        floor = y1 if beside else y1 - need.height() - EDGE
        self.low_left.setGeometry(QRect(QPoint(x0, floor - low), QSize(size[self.low_left].width(), low)))
        self.low_right.setGeometry(QRect(QPoint(x1 - size[self.low_right].width(), floor - low), QSize(size[self.low_right].width(), low)))
        self.below = need.height() + EDGE + (0 if beside else low + EDGE)
        self._place_saying()

    def _place_saying(self):
        """Between the buttons at the top, or above the tools when there is no room or something else stands there."""
        start, end, y = self.left.geometry().right() + 1 + EDGE, self.right.x() - EDGE, self.left.y()
        if self.steps:
            start, end, y = self.inset() + EDGE, self.width() - EDGE, self.height() - EDGE - self.below - self.left.height()
        if self.saying.isHidden():
            size = self.keys.fit(end - start) if self.keys else None
            if size:
                x = max(start, min((self.width() - size.width()) // 2, end - size.width()))
                self.keys.setGeometry(x, y, size.width(), self.left.height())
                self.keys.lower()
                self.canvas.lower()
            if self.keys:
                self.keys.setVisible(size is not None)
            return
        if self.keys:
            self.keys.hide()
        need = self.saying.need()
        if need.width() <= end - start:
            x = max(start, min((self.width() - need.width()) // 2, end - need.width()))
            self.saying.setGeometry(x, y, need.width(), self.left.height())
        else:
            wide = min(need.width(), self.width() - 2 * EDGE)
            self.saying.setGeometry((self.width() - wide) // 2, self.height() - EDGE - self.below - need.height(), wide, need.height())
        self.saying.lower()  # under the windows, which may be there in a small one
        self.canvas.lower()

    def showEvent(self, event):
        super().showEvent(event)
        self.arrange()  # the style is known now
        self.resized.emit()

    def resizeEvent(self, _event):
        self.canvas.setGeometry(self.rect())
        self.arrange()
        self.resized.emit()
