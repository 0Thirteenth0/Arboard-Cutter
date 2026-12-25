"""A grouped checkable print queue. Highlighting a row never changes the batch."""
from __future__ import annotations

from collections import defaultdict
from itertools import count
from pathlib import Path

from PySide6.QtCore import (
    QItemSelection,
    QItemSelectionModel,
    QSignalBlocker,
    Qt,
    Signal,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
)

from src.artboard_cutter_core.batch import RETRY_STATES
from src.artboard_cutter_core.profiles import ArtworkProfile, validate_output_name

KEY = Qt.ItemDataRole.UserRole
CHECKED, CLEAR = Qt.CheckState.Checked, Qt.CheckState.Unchecked


class ArtworkTree(QTreeWidget):
    activatedRow = Signal(str)
    edits = Signal()
    renameRequested = Signal(str)
    namesRequested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Artwork queue")
        self.setHeaderLabels(["Output name", "Original size", "Current size", "Status", ""])
        self.setColumnCount(5)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setMinimumSectionSize(32)
        self.header().setSectionsMovable(False)
        self.setColumnWidth(1, 171)
        self.setColumnWidth(2, 171)
        self.setColumnWidth(3, 132)
        self.setColumnWidth(4, 100)
        self.setIndentation(16)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setExpandsOnDoubleClick(False)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setMinimumSize(100, 55)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.profiles: dict[str, ArtworkProfile] = {}
        self.items: dict[str, QTreeWidgetItem] = {}
        self.groups: dict[Path, QTreeWidgetItem] = {}
        self.checked = set()
        self.retryable = set()
        self._next = count(1)
        self.locked = False
        self.currentItemChanged.connect(self._current)
        self.itemClicked.connect(self._click)
        self.itemDoubleClicked.connect(self._double)
        self.itemChanged.connect(self._toggled)

    def resizeEvent(self, event):
        # Preserve a keyboard target that was in view just before shrinking.
        # A manually scrolled-away selection must not pull the list back.
        current = self.currentItem()
        follow = False
        if current and 0 < event.size().height() < event.oldSize().height():
            rect = self.visualItemRect(current)
            follow = rect.isValid() and 0 <= rect.top() < event.oldSize().height()
        super().resizeEvent(event)
        width = event.size().width()
        for col, minimum in ((1, 850), (2, 660), (4, 495)):
            hidden = width < minimum
            if hidden != self.isColumnHidden(col):
                self.setColumnHidden(col, hidden)
        if follow and self.visualItemRect(current).bottom() >= self.viewport().height():
            self.scrollToItem(current)

    @staticmethod
    def children(item):
        if item.childCount():
            return [item.child(i).data(0, KEY) for i in range(item.childCount())]
        return [item.data(0, KEY)]

    def selected_keys(self):
        return list(dict.fromkeys(k for item in self.selectedItems() for k in self.children(item)))

    def highlight_keys(self, keys):
        """Reflect canvas selection in one update without changing the current row or checkboxes."""
        selection = QItemSelection()
        first = last = None
        # Coalesce adjacent rows so a large box does not create thousands of ranges.
        for key, item in self.items.items():
            if key not in keys:
                continue
            index = self.indexFromItem(item)
            if last is None:
                first = index
            elif index.row() != last.row() + 1 or index.parent() != last.parent():
                selection.select(first, last)
                first = index
            last = index
        if first is not None:
            selection.select(first, last)
        with QSignalBlocker(self):
            flags = QItemSelectionModel.SelectionFlag
            self.selectionModel().select(selection, flags.ClearAndSelect | flags.Rows)

    def siblings(self, key):
        return self.children(self.groups[Path(self.profiles[key].file_path)])

    def select_key(self, key):
        item = self.items[key]
        if item.parent():
            item.parent().setExpanded(True)
        self.setCurrentItem(item, 0, QItemSelectionModel.SelectionFlag.ClearAndSelect |
                            QItemSelectionModel.SelectionFlag.Rows)
        self.scrollToItem(item)

    def _current(self, item, previous):
        if item is not None:
            self.activatedRow.emit(self.children(item)[0])

    def _click(self, item, column):
        if not self.locked and column == 4 and item.text(4):
            self.namesRequested.emit(self.children(item)[0])

    def _double(self, item, column):
        if column != 0:
            return
        if item.childCount():
            item.setExpanded(not item.isExpanded())
        elif not self.locked:
            self.renameRequested.emit(item.data(0, KEY))

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item is not None and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_F2):
            if not self.locked:
                if event.key() == Qt.Key.Key_Space:
                    self.check(self.children(item), item.checkState(0) != CHECKED)
                elif not item.childCount():
                    self.renameRequested.emit(item.data(0, KEY))
            event.accept()
            return
        super().keyPressEvent(event)

    def _toggled(self, item, column):
        if column == 0:
            self.check(self.children(item), item.checkState(0) == CHECKED)

    def check(self, keys, checked):
        keys = set(keys)
        self._apply_checks(keys, self.checked | keys if checked else self.checked - keys)

    def replace_checked(self, keys):
        """Apply a canvas selection in one change, including any removed rows."""
        targets = self.profiles.keys() & keys
        self._apply_checks(self.checked ^ targets, targets)

    def _apply_checks(self, keys, targets):
        parents = {}
        changed = False
        with QSignalBlocker(self):
            for key in keys:
                item, p = self.items[key], self.profiles[key]
                checked = key in targets
                if not self.locked and p.selected != checked:
                    changed = True
                    p.selected = checked
                (self.checked.add if p.selected else self.checked.discard)(key)
                item.setCheckState(0, CHECKED if p.selected else CLEAR)
                if item.parent():
                    parents[p.file_path] = item.parent()
            for parent in parents.values():
                self._group_state(parent)
        if changed:
            self.edits.emit()

    def _group_state(self, group):
        keys = self.children(group)
        total = sum(k in self.checked for k in keys)
        group.setCheckState(0, CLEAR if not total else CHECKED if total == len(keys)
                            else Qt.CheckState.PartiallyChecked)
        group.setText(3, f"{total}/{len(keys)} selected")

    def refresh(self, key):
        p, item = self.profiles[key], self.items[key]
        if p.output_status in RETRY_STATES:
            self.retryable.add(key)
        else:
            self.retryable.discard(key)
        with QSignalBlocker(self):
            item.setText(0, p.file_name)
            item.setText(1, p.original_size_label())
            item.setText(2, p.current_size_label())
            status = "Source missing" if p.validation_state == "missing" else p.output_status
            item.setText(3, "Count pending" if p.pending_panel_count is not None else status)
            page = f"Page {p.source_page_index + 1} / {p.source_page_count}"
            cropped = "\nCropped" if p.crop else ""
            item.setToolTip(0, f"{p.file_path}\n{page}\n{item.text(1)} → {item.text(2)}{cropped}")
            for col in (1, 2, 3):
                item.setToolTip(col, item.text(col))

    def rename(self, key, name):
        if self.locked or key not in self.profiles:
            return
        value = validate_output_name(name)
        profile = self.profiles[key]
        if value != profile.file_name:
            profile.output_name = value
            profile.mark_edited()
            self.refresh(key)
            self.edits.emit()

    def append(self, profiles):
        groups = defaultdict(list)
        for profile in profiles:
            groups[Path(profile.file_path)].append(profile)
        added = []
        with QSignalBlocker(self):
            for path, pages in groups.items():
                if path in self.groups:
                    continue
                group = None
                if len(pages) > 1:
                    group = QTreeWidgetItem(self, [path.name])
                    group.setToolTip(0, str(path))
                    group.setExpanded(True)
                for p in pages:
                    key = str(next(self._next))
                    item = QTreeWidgetItem(group if group is not None else self)
                    item.setData(0, KEY, key)
                    self.items[key], self.profiles[key] = item, p
                    if p.selected:
                        self.checked.add(key)
                    item.setCheckState(0, CHECKED if p.selected else CLEAR)
                    self.refresh(key)
                    added.append(key)
                if group is not None:
                    self._group_state(group)
                self._add_root(path, group if group is not None else item)
        if added:
            self.edits.emit()
        return added

    def rebuild(self, rows):
        """Show these rows, [(key, or None for a new one, profile)], in this order. The current row and the ticks stay."""
        current, place = self.currentItem(), self.verticalScrollBar().value()
        current = self.children(current)[0] if current is not None else None
        closed = {path for path, root in self.groups.items() if root.childCount() and not root.isExpanded()}
        pages = defaultdict(int)
        for _key, p in rows:
            pages[Path(p.file_path)] += 1
        with QSignalBlocker(self):
            for known in (self.items, self.profiles, self.groups, self.checked, self.retryable):
                known.clear()
            self.clear()
            for key, p in rows:
                key, path = key or str(next(self._next)), Path(p.file_path)
                root = self.groups.get(path)
                if root is None and pages[path] > 1:
                    root = QTreeWidgetItem(self, [path.name])
                    root.setToolTip(0, str(path))
                    root.setExpanded(path not in closed)
                item = QTreeWidgetItem(self if root is None else root)
                item.setData(0, KEY, key)
                self.items[key], self.profiles[key] = item, p
                if p.selected:
                    self.checked.add(key)
                item.setCheckState(0, CHECKED if p.selected else CLEAR)
                self.refresh(key)
                if path not in self.groups:
                    self._add_root(path, root or item)
            for root in self.groups.values():
                if root.childCount():
                    self._group_state(root)
            if current in self.items:
                self.setCurrentItem(self.items[current])
            self.verticalScrollBar().setValue(place)
        self.edits.emit()

    def _add_root(self, path, root):
        if path.suffix.lower() == ".ai":
            root.setText(4, "Get names")
        self.groups[path] = root

    def take(self, keys):
        """Remove rows. Returns what restore() needs to put them back."""
        rows = [(k, self.profiles[k], self.items[k].parent() is not None) for k in self.profiles if k in keys]
        self.remove(keys)
        return rows

    def restore(self, rows, order):
        """Put removed rows back where they were. order holds every key as it was before the removal.

        A page whose file was added again in the meantime is left out. Returns the restored keys.
        """
        order = [*order, *(k for k in self.profiles if k not in set(order))]
        restored = []
        with QSignalBlocker(self):
            for key, p, grouped in rows:
                path = Path(p.file_path)
                root = self.groups.get(path)
                if root is not None and any(self.profiles[k].source_page_index == p.source_page_index
                                            for k in self.children(root)):
                    continue
                before = [k for k in order[:order.index(key)] if k in self.profiles]
                item = QTreeWidgetItem()
                item.setData(0, KEY, key)
                if root is None:
                    root = item
                    if grouped:
                        root = QTreeWidgetItem([path.name])
                        root.setToolTip(0, str(path))
                    self.insertTopLevelItem(len({self.profiles[k].file_path for k in before}), root)
                    self._add_root(path, root)
                if grouped:
                    root.insertChild(sum(self.profiles[k].file_path == p.file_path for k in before), item)
                    root.setExpanded(True)
                self.items[key], self.profiles[key] = item, p
                if p.selected:
                    self.checked.add(key)
                item.setCheckState(0, CHECKED if p.selected else CLEAR)
                self.refresh(key)
                if grouped:
                    self._group_state(root)
                restored.append(key)
            # The canvas, the export and saved jobs follow the order of these.
            for rows_by_key in (self.items, self.profiles):
                ordered = {k: rows_by_key[k] for k in order if k in rows_by_key}
                rows_by_key.clear()
                rows_by_key.update(ordered)
        if restored:
            self.edits.emit()
        return restored

    def remove(self, keys):
        if self.locked or not keys:
            return
        with QSignalBlocker(self):
            for key in set(keys):
                item = self.items.pop(key)
                p = self.profiles.pop(key)
                self.checked.discard(key)
                self.retryable.discard(key)
                group = item.parent()
                if group is not None:
                    group.removeChild(item)
                    if group.childCount():
                        self._group_state(group)
                        continue
                root = self.groups.pop(Path(p.file_path))
                self.takeTopLevelItem(self.indexOfTopLevelItem(root))
        self.edits.emit()

    def reset_queue(self):
        with QSignalBlocker(self):
            self.items.clear()
            self.profiles.clear()
            self.groups.clear()
            self.checked.clear()
            self.retryable.clear()
            self.clear()
        self.edits.emit()
