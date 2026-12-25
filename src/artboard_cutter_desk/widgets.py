"""Small controls of the window."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout

from .theme import STYLE

READ = 5000  # milliseconds a warning stays at least, also when something else is said


def button(text, action, tip="", kind=""):
    made = QPushButton(text)
    made.setObjectName(kind)
    made.setToolTip(tip)
    made.clicked.connect(lambda *_: action())
    return made


class Popup(QFrame):
    """Floats over the upper part of a page and says why something can't be done.

    It stays until OK is clicked, or until the page has something else to say and there was time to read it.
    The page can be used meanwhile.
    """

    WIDTH = 460

    def __init__(self, page):
        super().__init__(page)
        self.setObjectName("warningPopup")
        self.setStyleSheet(STYLE)  # some pages have a look of their own
        line = QHBoxLayout(self)
        line.setContentsMargins(18, 16, 14, 14)
        line.setSpacing(14)
        sign = QLabel("!")
        sign.setObjectName("warningSign")
        sign.setFixedSize(30, 30)
        sign.setAlignment(Qt.AlignmentFlag.AlignCenter)
        line.addWidget(sign, 0, Qt.AlignmentFlag.AlignTop)
        box = QVBoxLayout()
        box.setSpacing(6)
        self.title, self.words = QLabel(), QLabel()
        self.title.setObjectName("warningTitle")
        for label in (self.title, self.words):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            box.addWidget(label)
        self.ok = button("OK", self.hide, kind="primary")
        self.ok.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the keyboard stays with the work
        box.addWidget(self.ok, 0, Qt.AlignmentFlag.AlignRight)
        line.addLayout(box, 1)
        self.over = False  # the page has said something else since
        self.time = QTimer(self, singleShot=True, interval=READ)
        self.time.timeout.connect(lambda: self.over and self.hide())
        page.installEventFilter(self)
        self.hide()

    def warn(self, text):
        # What is wrong comes first, and what to do about it below.
        title, stop, words = text.strip().partition(". ")
        self.title.setText(title + stop.strip())
        self.words.setText(words)
        self.words.setVisible(bool(words))
        self.over = False
        self.time.start()
        self.show()  # before it is measured: while it is hidden, its layout still counts with the words it had before
        self._place()
        self.raise_()

    def pass_by(self):
        """Something else is said, so this is over once it could be read."""
        self.over = True
        if not self.time.isActive():
            self.hide()

    def _place(self):
        room = self.parentWidget().rect()  # a page may have fields named width or height
        width = min(self.WIDTH, room.width() - 20)
        self.resize(width, self.layout().totalHeightForWidth(width))
        self.move((room.width() - width) // 2, max(10, min((room.height() - self.height()) // 4, room.height() - self.height() - 10)))

    def eventFilter(self, page, event):
        if event.type() == QEvent.Type.Resize and not self.isHidden():
            self._place()
        elif event.type() == QEvent.Type.Show and not self.isHidden():
            QTimer.singleShot(0, self, self._place)  # what was said while another page was open could not be measured
        return super().eventFilter(page, event)


class BottomLine(QLabel):
    """The line at the bottom of a page: hints and results. What the person can't do is also said in a popup."""

    def __init__(self, page, text=""):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # a long text must not make the window wider
        self.popup = Popup(page)

    def setText(self, text):
        super().setText(text)
        if text:
            self.popup.pass_by()

    def warn(self, text):
        super().setText(text)
        self.popup.warn(text)
