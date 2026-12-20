"""The artwork size is independent of the crops in the piece inspector."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from itertools import groupby

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QSizePolicy,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from src.artboard_cutter_core.cuts import Cuts, Piece, build_layout, panel_labels
from src.artboard_cutter_core.layout import format_panel_label as mm
from src.artboard_cutter_core.layout import parse_widths_list

from .controls import Choice, Elided, Field, above, box, label, line, row

_MODE_NAMES = ("Vertical", "LED screen", "Manual")
_ANCHORS = (
    "Top left",
    "Top center",
    "Top right",
    "Middle left",
    "Center",
    "Middle right",
    "Bottom left",
    "Bottom center",
    "Bottom right",
)


class PieceInspector(QFrame):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.index = 0
        self.key = None
        self.tabs = box("segment", spacing=0)
        self.modes = QButtonGroup(self)
        for i, name in enumerate(_MODE_NAMES):
            button = QToolButton()
            button.setText(name)
            button.setObjectName("cutMode")
            button.setAccessibleName(name + " layout")
            button.setToolTip(name + " layout")
            button.clicked.connect(partial(self.change_mode, i))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(26, 26))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setFixedHeight(62)
            studio._icons.append((button, ("panel", "screen", "manual")[i]))
            button.setCheckable(True)
            self.modes.addButton(button, i)
            self.tabs.layout().addWidget(button, 1)
        form = QVBoxLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(7)
        self.artwork = Elided("locked")
        self.artwork.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork.setFixedHeight(31)
        self.lock = studio.button("", "Artwork size is fixed. Set it in Vertical mode.",
                                  lambda: studio._status("Set the full size in Vertical mode.", temporary=True), "lock")
        self.lock.setFixedSize(24, 26)
        art = row(label("Artwork", "text"), self.lock, self.artwork, spacing=6)
        art.layout().setStretch(2, 1)
        form.addWidget(art)
        form.addWidget(line())
        self.manual = box(vertical=True, spacing=6)
        self.tree = QTreeWidget()
        self.tree.setObjectName("pieces")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setColumnWidth(0, 108)
        self.tree.setFixedHeight(119)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setAccessibleName("Panels and horizontal subpanels")
        self.tree.currentItemChanged.connect(self._selected)
        self.add = studio.button(
            "+ Panel", "Split this column vertically", lambda: self._split(False), kind="link"
        )
        self.remove = studio.button("Remove", "Omit this piece from the print", self._remove, kind="link")
        self.manual.layout().addWidget(row(label("Panels", "heading"), None, self.add, self.remove))
        self.manual.layout().addWidget(self.tree)
        self.rows = Choice([str(i) for i in range(2, 11)], "Number of horizontal pieces")
        self.rows.setEditable(True)
        self.rows.lineEdit().setAcceptDrops(False)
        self.rows.lineEdit().setAccessibleName("Number of horizontal pieces")
        self.tree.setAcceptDrops(False)
        self.tree.viewport().setAcceptDrops(False)
        self.rows.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.rows.setFixedWidth(80)
        self.split = studio.button(
            "Split into rows", "Divide selected piece horizontally", lambda: self._split(True), kind="outline"
        )
        self.split_row = row(self.split, self.rows)
        form.addWidget(self.manual)
        self.title = label("", "heading")
        self.center = studio.button("Center", "Center the LED opening", self._center, kind="link")
        self.heading = row(self.title, None, self.center)
        form.addWidget(self.heading)
        self.fields = {}
        for a, b in (("width", "height"), ("x", "y")):
            for name in (a, b):
                field = self.fields[name] = Field()
                field.editingFinished.connect(self.apply_fields)
            pair = row(above(a.title(), self.fields[a]), above(b.title(), self.fields[b]), spacing=10)
            if a == "width":
                self.sizing = pair
            form.addWidget(pair)
        grid_frame = QFrame()
        grid_frame.setFixedSize(52, 52)
        grid = QGridLayout(grid_frame)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(2)
        self.anchors = QButtonGroup(self)
        for i, name in enumerate(_ANCHORS):
            button = studio.button(
                "", "Keep " + name.lower() + " fixed when resizing", partial(self._anchor, i), kind="anchor"
            )
            button.setCheckable(True)
            button.setFixedSize(16, 16)
            self.anchors.addButton(button, i)
            grid.addWidget(button, i // 3, i % 3)
        self.anchor_name = label("", "sub")
        self.grid_frame = grid_frame
        self.reference = row(above("Reference point", self.anchor_name), grid_frame, None, spacing=24)
        form.addWidget(self.reference)
        form.addWidget(self.split_row)
        studio.canvas.pieceSelected.connect(self.select)
        studio.canvas.cutsChanged.connect(self._dragged)
        studio.canvas.cutError.connect(lambda msg: studio._status(msg, True, temporary=True))
        self.hide()

    @property
    def cuts(self):
        return self.studio.profile.cuts

    @property
    def piece(self):
        return self.cuts.screen or self.cuts.pieces[self.index]

    def size_mm(self):
        p = self.studio.profile
        return sum(parse_widths_list(p.panel_widths)), float(p.height_mm)

    def change_mode(self, mode):
        w = self.studio
        if w._syncing or w.busy or not w.profile:
            return
        current = self.cuts
        if mode == self._mode():
            return
        try:
            if mode and not w._valid:
                raise ValueError("Check the artwork size, bleed, overlap and output settings first.")
            if w.profile.pending_panel_count is not None or w.active in w.invalid_totals:
                raise ValueError("Apply the panel count and total width first.")
            cuts = None
            if mode:
                width, height = self.size_mm()
                if mode == 1:
                    cuts = Cuts(screen=Piece(width / 4, height / 4, width / 2, height / 2, anchor=4))
                elif current:
                    cuts = Cuts(pieces=current.leaves(width, height))
                else:
                    x = 0
                    pieces = []
                    for i, span in enumerate(parse_widths_list(w.profile.panel_widths), 1):
                        pieces.append(Piece(x, 0, span, height, i))
                        x += span
                    cuts = Cuts(pieces=tuple(pieces))
                self._validate(cuts)
            w.canvas._end_drag()
            w.profile.cuts = cuts
            self.index = 0
            w._sync(edited=True)
            w._commit()
        except (ValueError, OverflowError) as exc:
            self.modes.button(self._mode()).setChecked(True)
            w._status(str(exc), True, temporary=True)

    def _mode(self):
        return 0 if self.cuts is None else 1 if self.cuts.screen else 2

    def _validate(self, cuts):
        p = self.studio.profile
        bleed = float(p.bleed_mm)
        overlap = float(p.overlap_mm) if p.overlap_mm.strip() else 2 * bleed
        width, height = self.size_mm()
        build_layout([width], height, bleed, overlap, p.overlap_mode.strip(), cuts)

    def sync(self):
        w = self.studio
        if self.key != w.active:
            self.index = 0
            self.key = w.active
        mode = self._mode()
        self.modes.button(mode).setChecked(True)
        self.setVisible(bool(mode))
        w.vertical_controls.setVisible(not mode)
        for control in (w.total, w.height_edit):
            control.setReadOnly(bool(mode))
            control.setToolTip("Artwork size is fixed. Set it in Vertical mode." if mode else "")
        if not mode:
            self.index = 0
            w.canvas.selected = 0
            return
        try:
            width, height = self.size_mm()
            self.artwork.set_value(f"{mm(width)} × {mm(height)} mm")
        except (ValueError, OverflowError):
            self.artwork.set_value("Check artwork size")
        self.manual.setVisible(mode == 2)
        self.heading.setVisible(mode == 1)
        self.split_row.setVisible(mode == 2)
        self.reference.setVisible(mode == 1)
        if mode == 2 and self.grid_frame.parentWidget() is not self.sizing:
            self.sizing.layout().addWidget(self.grid_frame)
        elif mode == 1 and self.grid_frame.parentWidget() is not self.reference:
            self.reference.layout().insertWidget(1, self.grid_frame)
        self.grid_frame.show()
        self.tabs.setToolTip(
            "Drag or draw the screen on the artwork. Only the four surrounding pieces print."
            if mode == 1
            else "Drag a piece or its edges. Draw in a gap to add a panel. Hold Alt to bypass snapping."
        )
        if mode == 2:
            self._populate()
        self.select(min(self.index, self.cuts.count - 1) if mode == 2 else 0)

    def _populate(self):
        self.items = []
        self.names = panel_labels(self.cuts.pieces)
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for number, group in groupby(self.cuts.pieces, lambda p: p.group):
                leaves = list(group)
                parent = self.tree
                if len(leaves) > 1:
                    parent = QTreeWidgetItem(self.tree, [f"Panel {number}", f"{len(leaves)} pieces"])
                    parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                    parent.setExpanded(True)
                for p in leaves:
                    i = len(self.items)
                    item = QTreeWidgetItem(parent, [f"Panel {self.names[i]}", self._size_label(p)])
                    item.setData(0, Qt.ItemDataRole.UserRole, i)
                    self.items.append(item)
        self.remove.setEnabled(len(self.items) > 1)

    @staticmethod
    def _size_label(piece):
        return f"{mm(piece.width)} × {mm(piece.height)}"

    def _selected(self, item, previous):
        if item is not None:
            i = item.data(0, Qt.ItemDataRole.UserRole)
            if i is not None:
                self.select(i)
            elif previous is not None:
                with QSignalBlocker(self.tree):
                    self.tree.setCurrentItem(previous)

    def select(self, i):
        self.studio.canvas.selected = self.index = i
        self.studio.canvas.select_proof(-1 if self.cuts.screen else i)
        if self.cuts.screen:
            self.title.setText("LED opening")
        else:
            with QSignalBlocker(self.tree):
                self.tree.setCurrentItem(self.items[i])
                self.tree.scrollToItem(self.items[i])
            self.title.setText(f"Panel {self.names[i]}")
            self.add.setEnabled("-" not in self.names[i])
        self._fields()

    def _fields(self):
        p = self.piece
        for name, field in self.fields.items():
            field.setText(mm(getattr(p, name)))
        self.anchors.button(p.anchor).setChecked(True)
        self.anchor_name.setText(_ANCHORS[p.anchor])

    def apply_fields(self):
        w = self.studio
        if w._syncing or w.busy or not w.profile or not self.cuts:
            return True
        p = self.piece
        changed = {k: f.text() for k, f in self.fields.items() if f.text() != mm(getattr(p, k))}
        if not changed:
            return True
        try:
            values = {k: float(v) for k, v in changed.items()}
            resized = p.resize(values.pop("width", p.width), values.pop("height", p.height))
            self._apply(self.cuts.changed(self.index, replace(resized, **values)), self.index)
            return True
        except (ValueError, OverflowError) as exc:
            self._fields()
            w.warn("Crop unchanged", str(exc))
            return False

    def _apply(self, cuts, i):
        self._validate(cuts)
        self._dragged(cuts, i)
        self.studio._commit()

    def _dragged(self, cuts, i):
        w = self.studio
        if w.busy or not w.profile or not self.cuts:
            return
        previous = self.cuts
        w.profile.cuts = cuts
        if cuts.count != previous.count:
            self.index = i
            self.sync()
        else:
            if cuts.pieces:
                for j, piece in enumerate(cuts.pieces):
                    if piece != previous.pieces[j]:
                        self.items[j].setText(1, self._size_label(piece))
            if self.index != i:
                self.select(i)
            else:
                self._fields()
        w._refresh(edited=True)

    def _anchor(self, i):
        self._dragged(self.cuts.changed(self.index, replace(self.piece, anchor=i)), self.index)
        self.studio._commit()

    def _center(self):
        p = self.piece
        w, h = self.size_mm()
        self._dragged(Cuts(screen=replace(p, x=(w - p.width) / 2, y=(h - p.height) / 2)), 0)
        self.studio._commit()

    def _split(self, horizontal):
        try:
            count = int(self.rows.currentText()) if horizontal else 2
            self._apply(self.cuts.split(self.index, count, horizontal=horizontal), self.index)
        except (ValueError, OverflowError) as exc:
            self.studio._status(str(exc), True, temporary=True)

    def _remove(self):
        try:
            self._apply(self.cuts.remove(self.index), min(self.cuts.count - 2, self.index))
        except (ValueError, OverflowError) as exc:
            self.studio._status(str(exc), True, temporary=True)
