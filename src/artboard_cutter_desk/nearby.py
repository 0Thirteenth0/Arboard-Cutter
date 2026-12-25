"""The few buttons that float right under what is chosen on a canvas, for what is done with it most.

They are icons. The one under the mouse widens and shows its name.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer

from .floating import EDGE, QUICK, Icons

GAP = 14  # below the grips of what is chosen


class Nearby(Icons):
    """`box` gives where the chosen thing is on the canvas, as a QRect, or nothing when there is nothing to offer.
    `avoid` gives the windows it must not cover. The page hides the buttons that don't apply and calls `look`.

    It is away while the mouse button is down, so that nothing is in the way of a drag.
    """

    def __init__(self, stage, canvas, buttons, box, avoid=lambda: ()):
        super().__init__(*buttons)
        self.setParent(stage)
        self.stage, self.canvas, self.buttons, self.box, self.avoid = stage, canvas, buttons, box, avoid
        self.held = False
        self.above = GAP  # more where a name stands above what is chosen
        for button in buttons:
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the keys keep working on the canvas
        self.watch(buttons)
        self.later = QTimer(self, singleShot=True, interval=0)
        self.later.timeout.connect(self.place)
        canvas.installEventFilter(self)
        stage.resized.connect(self.look)
        if stage.saying:
            stage.saying.changed.connect(self.look)
        self.hide()

    def look(self, *_):
        """Something changed. Find a new place once everything else has its own."""
        self.later.start()

    def eventFilter(self, _canvas, event):
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) and event.button() == Qt.MouseButton.LeftButton:
            self.held = True
            self.hide()
        elif self.held and (kind == QEvent.Type.MouseButtonRelease or kind == QEvent.Type.MouseMove and not event.buttons()):
            self.held = False
            self.look()
        return False

    def place(self):
        shown = [button for button in self.buttons if not button.isHidden()]
        if self.isVisible() and any(button.busy for button in shown):
            return
        box = None if self.held or not shown else self.box()
        room = self.stage.free()
        if box is None or not box.intersects(room):
            self.hide()
            return
        size = self.need()
        # With room for the longest name, so that it needs no other place while it widens.
        size = QSize(size.width() - sum(button.width() - QUICK for button in shown) + max(button.room() for button in shown), size.height())
        away = [widget.geometry().adjusted(-EDGE, -EDGE, EDGE, EDGE) for widget in (*self.avoid(), *([self.stage.saying] if self.stage.saying else [])) if not widget.isHidden()]
        left, right = room.left(), room.right() + 1 - size.width()
        middle = max(left, min(box.center().x() - size.width() // 2, right))
        below, above, inside = box.bottom() + GAP, box.top() - self.above - size.height(), room.bottom() + 1 - size.height()
        rows = [y for y in (below, above) if room.top() <= y <= inside]
        for y in (*rows, inside):
            # Straight under it, or as near to that as the windows allow.
            for x in sorted((middle, *(x for one in away for x in (one.left() - size.width(), one.right() + 1))), key=lambda x: abs(x - middle)):
                spot = QRect(QPoint(x, y), size)
                if left <= x <= right and x < box.right() and x + size.width() > box.left() and not any(spot.intersects(one) for one in away):
                    self.middle, self.limits = spot.center().x(), (spot.left(), spot.right() + 1)
                    self.move(self.x(), y)
                    self.settle()
                    self.show()
                    self.raise_()
                    return
        self.hide()
