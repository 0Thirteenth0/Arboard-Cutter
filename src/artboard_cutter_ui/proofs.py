"""Horizontal sheet previews, painted from the current source only for visible cells."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QFrame

from src.artboard_cutter_core.cuts import panel_labels
from src.artboard_cutter_core.layout import format_panel_label as mm


class ProofStrip(QAbstractScrollArea):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.canvas = studio.canvas
        self.cell = 200
        self.names = []
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Print pieces")
        self.setToolTip("Sheet sizes include bleed and overlap. Click a piece to locate it on the artwork.")
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.canvas.proofChanged.connect(self.reveal)

    def refresh(self):
        previous = self.names
        c = self.canvas
        cuts = c.options and c.options.cuts
        if cuts:
            labels = panel_labels(cuts.leaves(sum(c.options.widths_mm), c.options.height_mm))
            if cuts.screen:
                sides = ("Left", "Top", "Bottom", "Right")
                self.names = [f"{key}   {name}" for key, name in zip(labels, sides, strict=True)]
            else:
                self.names = [f"Panel {key}" for key in labels]
        else:
            self.names = [f"Panel {p.index}" for p in c.panels]
        if previous != self.names:
            self._measure()
            self.reveal(c.proof_index)
        else:
            self.viewport().update()

    def _measure(self):
        count = len(self.names)
        width = self.viewport().width()
        self.cell = max(184, width // max(1, min(count, 4)))
        bar = self.horizontalScrollBar()
        bar.setRange(0, max(0, count * self.cell - width))
        bar.setSingleStep(self.cell)
        bar.setPageStep(width)
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._measure()
        self.reveal(self.canvas.proof_index)

    def reveal(self, i):
        bar = self.horizontalScrollBar()
        if 0 <= i < len(self.names):
            left = self.cell * i
            bar.setValue(max(left + self.cell - self.viewport().width(), min(left, bar.value())))
            self.setAccessibleDescription(f"{self.names[i]}, {self.dimensions(i)}")
        elif i < 0:
            self.setAccessibleDescription("")
        self.viewport().update()

    def dimensions(self, i):
        sheet = self.canvas.panels[i]
        height = getattr(sheet, "outer_height", self.canvas.page_h)
        return f"{mm(sheet.outer_width)} × {mm(height)} mm"

    def _pick(self, i):
        c = self.canvas
        if not 0 <= i < len(c.panels) or self.studio.busy or not c.editable:
            return
        if c.options.cuts and not c.options.cuts.screen:
            self.studio.piece_editor.select(i)
        else:
            c.select_proof(i)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pick(int(event.position().x() + self.horizontalScrollBar().value()) // self.cell)
            event.accept()

    def keyPressEvent(self, event):
        current = self.canvas.proof_index
        targets = {Qt.Key.Key_Left: max(0, current - 1), Qt.Key.Key_Right: current + 1,
                   Qt.Key.Key_Home: 0, Qt.Key.Key_End: len(self.names) - 1}
        if event.key() in targets:
            self._pick(targets[event.key()])
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        pixels = event.pixelDelta()
        angle = event.angleDelta()
        delta = pixels.x() or pixels.y() or round((angle.x() or angle.y()) * self.cell / 120)
        bar.setValue(bar.value() - delta)
        event.accept()

    def paintEvent(self, event):
        c = self.canvas
        colors = self.studio.colors
        offset = self.horizontalScrollBar().value()
        area = self.viewport().rect()
        with QPainter(self.viewport()) as painter:
            painter.fillRect(area, QColor(colors["panel"]))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            start = offset // self.cell
            end = min(len(self.names), (offset + area.width()) // self.cell + 1)
            for i in range(start, end):
                frame = QRectF(i * self.cell - offset, 0, self.cell, area.height())
                if i == c.proof_index:
                    painter.setBrush(QColor(colors["selected"]))
                    painter.setPen(QPen(QColor(colors["accent"]), 2 if self.hasFocus() else 1))
                    painter.drawRoundedRect(frame.adjusted(4, 6, -4, -6), 6, 6)
                elif i and i - 1 != c.proof_index:
                    painter.fillRect(QRectF(frame.left(), 13, 1, area.height() - 26), QColor(colors["border"]))
                self._draw_cell(painter, i, frame.adjusted(13, 12, -12, -12), colors)

    def _draw_cell(self, painter, i, frame, colors):
        c = self.canvas
        sheet = c.panels[i]
        w, h = sheet.outer_width, getattr(sheet, "outer_height", c.page_h)
        font = QFont("Segoe UI")
        font.setPixelSize(12)
        painter.setFont(font)
        size = self.dimensions(i)
        text_w = min(painter.fontMetrics().horizontalAdvance(size) + 6, frame.width() * .70)
        scale = min((frame.width() - text_w - 10) / w, frame.height() / h)
        art = QRectF(0, 0, w * scale, h * scale)
        art.moveCenter(frame.center())
        art.translate(-(text_w + 10) / 2, 0)
        if not c.image.isNull():
            sx, sy = c.image.width() / c.page_w, c.image.height() / c.page_h
            source = QRectF(sheet.outer_left * sx, getattr(sheet, "outer_top", 0) * sy, w * sx, h * sy)
            painter.fillRect(art, Qt.GlobalColor.white)
            painter.drawImage(art, c.image, source)
            for x, y, r, b in getattr(sheet, "blanks", ()):
                blank = QRectF(art.x() + x * scale, art.y() + y * scale, (r-x) * scale, (b-y) * scale)
                painter.fillRect(blank, Qt.GlobalColor.white)
        text = QRectF(art.right() + 10, frame.center().y(), frame.right() - art.right() - 10, 21)
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for value, bold in ((size, False), (self.names[i], True)):
            font.setBold(bold)
            font.setPixelSize(14 if bold else 12)
            painter.setFont(font)
            painter.setPen(QColor(colors["text" if bold else "sub"]))
            title = painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, int(text.width()))
            painter.drawText(text, align, title)
            text.translate(0, -22)
