"""A movable child of the canvas. Showing it never changes the artwork transform."""

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QFrame, QLayout, QVBoxLayout

from .controls import Elided, row
from .style import icon


class Handle(Elided):
    def __init__(self, panel):
        super().__init__("grip")
        self.panel = panel
        self.start = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleDescription("Drag or use arrow keys. Double-click or press Enter for automatic placement.")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.start = event.globalPosition().toPoint() - self.panel.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.panel.park(event.globalPosition().toPoint() - self.start)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.start = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, event):
        self.start = None
        self.panel.automatic()

    def keyPressEvent(self, event):
        steps = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                 Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if event.key() in steps:
            self.panel.park(self.panel.pos() + QPoint(*steps[event.key()]) * 10)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.panel.automatic()
        else:
            super().keyPressEvent(event)


class FloatingInspector(QFrame):
    def __init__(self, studio, contents):
        super().__init__(studio.canvas)
        self.setObjectName("floating")
        self.setAccessibleName("Artboard settings")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.canvas = studio.canvas
        self.contents = contents
        self.studio = studio
        self.handle = Handle(self)
        self.fold = studio.button("", "Collapse settings", self.toggle)
        self.focus_button = studio.button("", "Fit selected artwork",
                                          lambda: self.canvas.focus_artboard(animate=True), "fit")
        self.dismiss = studio.button("", "Hide inspector   Ctrl+I", self.leave, "close")
        for button in (self.focus_button, self.fold, self.dismiss):
            button.setFixedSize(26, 26)
            button.setIconSize(QSize(15, 15))
        title = row(self.handle, self.focus_button, self.fold, self.dismiss, spacing=2)
        title.setFixedHeight(32)
        title.layout().setContentsMargins(6, 0, 2, 0)
        title.layout().setStretch(0, 1)
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(5, 3, 5, 5)
        layout.setSpacing(0)
        layout.addWidget(title)
        layout.addWidget(contents, 1)
        self.canvas.installEventFilter(self)
        self.hide()

    @property
    def position(self):
        """Where the user put the settings. One place for one artboard and for several."""
        return self.studio.settings_position

    @position.setter
    def position(self, point):
        self.studio.settings_position = point

    def leave(self):
        self.studio.show_inspector(False)

    def tall(self):
        return 396

    def _room(self):
        room = self.canvas.room
        return min(max(1, self.canvas.height()-room.top()-room.bottom()-12), 40 if self.contents.isHidden() else self.tall())

    def set_title(self, name):
        self.handle.set_value("⠿  " + name, tooltip=f"{name}   ·   Drag to move, double-click to reset")

    def update_icon(self):
        collapsed = self.contents.isHidden()
        self.fold.setIcon(icon("down" if collapsed else "up", self.studio.colors["sub"]))
        tip = "Expand settings" if collapsed else "Collapse settings"
        self.fold.setAccessibleName(tip)
        self.fold.setToolTip(tip)

    def toggle(self):
        self.contents.setVisible(self.contents.isHidden())
        self.update_icon()
        self.place(keep=True)

    def automatic(self):
        self.position = None
        self.place()

    def clamp(self, point):
        room = self.canvas.room
        return QPoint(max(room.left()+6, min(self.canvas.width()-room.right()-self.width()-6, point.x())),
                      max(room.top()+6, min(self.canvas.height()-room.bottom()-self.height()-6, point.y())))

    def park(self, point):
        self.position = self.clamp(point)
        self.move(self.position)

    def place(self, keep=False):
        w, h = self.canvas.width(), self.canvas.height()
        self.setFixedSize(min(298, max(1, w-12)), self._room())
        if self.position is not None or keep:
            self.move(self.clamp(self.position if self.position is not None else self.pos()))
            return
        room = self.canvas.room
        left, top = room.left() + 13, room.top() + 12
        right, bottom = w - room.right() - self.width() - 13, h - room.bottom() - self.height() - 12
        corners = [QPoint(right, top), QPoint(left, top), QPoint(right, bottom), QPoint(left, bottom)]
        scene = self.canvas.scene
        boxes = scene.visible(self.canvas) if scene.multi else {scene.active: self.canvas.page_rect()}

        def overlap(point):
            area = QRect(self.clamp(point), self.size())
            score = 0
            for key, box in boxes.items():
                hit = area.intersected(box.toAlignedRect().adjusted(-6, -24, 6, 6))
                if not hit.isEmpty():
                    score += hit.width()*hit.height() * (50 if key == scene.active or key in self.canvas.selected_boards else 1)
            return score

        self.move(self.clamp(min(corners, key=overlap)))

    def reveal(self):
        self.contents.show()
        self.update_icon()
        self.place()
        self.show()
        self.raise_()

    def eventFilter(self, obj, event):
        if obj is self.canvas and event.type() == QEvent.Type.Resize and not self.isHidden():
            self.place(keep=True)
        return False

    def wheelEvent(self, event):
        event.accept()
