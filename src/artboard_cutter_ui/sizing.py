"""Set one finished size, bleed and overlap for many artboards at once."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QDialog, QHeaderView, QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from src.artboard_cutter_core.layout import format_panel_label
from src.artboard_cutter_core.sizing import (
    Allowance,
    finished_size,
    in_proportion,
    plan_resize,
    same_size,
    usual_size,
)

from .boards import overlapping
from .controls import Field, Switch, above, label, line, row
from .editor import History, measurements
from .printing import count_text
from .selection import VARIES, common

CHECKED, CLEAR = Qt.CheckState.Checked, Qt.CheckState.Unchecked
KEY = Qt.ItemDataRole.UserRole


def size_text(size):
    return " × ".join(format_panel_label(side) for side in size) + " mm" if size else "Check size"


def bleed_text(profile):
    """Bleed / overlap as they print, such as 20 / 40 mm."""
    if not profile.bleed_on:
        return "Off"
    try:
        sizes = profile.active_bleed_mm, profile.active_overlap_mm
    except ValueError:
        return "Check"
    return " / ".join(map(format_panel_label, sizes)) + " mm"


class SizeDialog(QDialog):
    """chosen() gives {key: Resize} for the ticked artboards that change."""

    def __init__(self, studio, keys):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle("Batch size")
        profiles = [studio.profiles[k] for k in keys]
        self.sizes = {k: finished_size(studio.profiles[k]) for k in keys}
        self.usual = usual_size(self.sizes.values())
        self.plans = {}
        self.setMinimumSize(860, 420)
        self.resize(980, min(690, 370 + 32 * len(keys)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Set every ticked artboard at once", "heading"))
        self.fields = self.width_edit, self.height_edit = Field(), Field()
        self.bleed_edit, self.overlap_edit = Field(), Field()
        for edit in (*self.fields, self.bleed_edit, self.overlap_edit):
            edit.setFixedWidth(116)
        for edit in self.fields:
            edit.setPlaceholderText("Auto")
        self.bleed_on = common(p.bleed_on for p in profiles)
        # Artboards that differ keep their own values while the box is empty.
        self.mixed = set()
        for edit, name in ((self.bleed_edit, "bleed_mm"), (self.overlap_edit, "overlap_mm")):
            value = common(getattr(p, name).strip() for p in profiles)
            if value is None:
                self.mixed.add(edit)
                edit.setPlaceholderText(VARIES)
            else:
                edit.setText(value)
                edit.setPlaceholderText("Auto" if edit is self.overlap_edit else "")
        self.switch = Switch()
        self.switch.setToolTip("Turn bleed and overlap on or off. Each artboard remembers its values.")
        self.switch.setChecked(self.bleed_on is True)
        if self.bleed_on is None:
            self.switch.offset = 0.5  # some on, some off: the knob waits in the middle
        self.switch.toggled.connect(self._switch)
        holder = row(self.switch, None)
        holder.setFixedHeight(32)
        switch = above("Bleed & overlap", holder)
        switch.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.allowance = row(above("Bleed", self.bleed_edit), above("Overlap", self.overlap_edit), spacing=12)
        settings = row(above("Width", self.width_edit), above("Height", self.height_edit), line(True),
                       switch, self.allowance, None, spacing=12)
        self.switch.setAccessibleName("Bleed and overlap")
        layout.addWidget(settings)
        layout.addWidget(label(
            "Finished size, without bleed. Empty one side to keep the shape of each artwork, or both to keep every size.", "sub"))
        self.hint = label("", "sub")
        layout.addWidget(self.hint)
        self.odd = label("", "warning")
        self.odd.setWordWrap(True)
        layout.addWidget(self.odd)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Artboards to change")
        self.tree.setHeaderLabels(["Artboard", "Size now", "Size after", "Bleed / overlap", "Note"])
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(62, 28))
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 162), (2, 162), (3, 178), (4, 216)):
            self.tree.setColumnWidth(column, width)
        layout.addWidget(self.tree, 1)
        self.items = {}
        for key in keys:
            item = self.items[key] = QTreeWidgetItem(self.tree, [studio.profiles[key].file_name, size_text(self.sizes[key])])
            item.setData(0, KEY, key)
            item.setToolTip(0, studio.profiles[key].file_path)
            item.setCheckState(0, CHECKED)
            thumb = studio.canvas.cache.thumbnail(key)
            if thumb is not None:
                item.setIcon(0, QIcon(QPixmap.fromImage(thumb)))
        odd = [k for k, size in self.sizes.items() if self.usual and not same_size(size, self.usual)]
        for key in odd:
            self.items[key].setForeground(1, QColor(studio.colors["warning"]))
        self.odd.setVisible(bool(odd))
        if odd:
            names = ", ".join(self.items[k].text(0) for k in odd[:3]) + (f" and {len(odd) - 3} more" if len(odd) > 3 else "")
            self.odd.setText(f"Most are {size_text(self.usual)}. {names} {'is' if len(odd) == 1 else 'are'} not.")
        self.cancel = studio.button("Cancel", "Leave everything as it is", self.reject, kind="outline")
        self.apply = studio.button(" Apply", "Change the ticked artboards", self.accept, kind="action")
        for button in (self.cancel, self.apply):
            button.setFixedHeight(36)
        self.apply.setDefault(True)
        self.cancel.setAutoDefault(False)
        layout.addWidget(row(None, self.cancel, self.apply))
        if self.usual:
            for edit, side in zip(self.fields, self.usual, strict=True):
                edit.setText(format_panel_label(side))
        for edit in self.fields:
            edit.textChanged.connect(self._plan)
        for edit in (self.bleed_edit, self.overlap_edit):
            edit.textChanged.connect(self._plan)
        self.tree.itemChanged.connect(self._count)
        self._plan()
        self.width_edit.setFocus()
        self.width_edit.selectAll()

    def _switch(self, on):
        self.bleed_on = on
        self._plan()

    def _wanted(self):
        """Width, height and allowance as typed, or None while they can't be used."""
        try:
            sides = [float(f.text()) if f.text().strip() else None for f in self.fields]
            if not all(s is None or 0 < s < float("inf") for s in sides):
                return None
            bleed, overlap = (None if edit in self.mixed and not edit.text().strip() else edit.text().strip()
                              for edit in (self.bleed_edit, self.overlap_edit))
            if not self.bleed_on:
                bleed = overlap = None  # out of sight, so each artboard keeps its values
            if not all(value is None or 0 <= float(value) < float("inf") for value in (bleed, overlap or None)):
                return None
        except ValueError:
            return None
        return *sides, Allowance(self.bleed_on, bleed, overlap)

    def _plan(self):
        self.allowance.setVisible(self.bleed_on is True)
        self.hint.setText({
            None: "Some artboards have bleed and overlap on and some off. They stay so until you use the switch.",
            False: "Bleed and overlap are off. Each artboard remembers its values.",
            True: "An empty overlap is twice the bleed.",
        }[self.bleed_on] + (" Values that vary stay as they are until you type one." if self.mixed and self.bleed_on else ""))
        wanted = self._wanted()
        colors = self.studio.colors
        with QSignalBlocker(self.tree):
            for key, item in self.items.items():
                profile = self.studio.profiles[key]
                plan = self.plans[key] = plan_resize(profile, *wanted) if wanted else None
                item.setDisabled(bool(plan and plan.problem))
                size, size_color, bleed, bleed_color, note, note_color = "", "sub", bleed_text(profile), "sub", "", "sub"
                if plan and plan.problem:
                    note = plan.problem
                elif plan:
                    size = size_text(plan.size) if plan.changed else "Same"
                    size_color = "text" if plan.changed else "sub"
                    if plan.bleed and (after := bleed_text(replace(profile, **plan.bleed))) != bleed:
                        bleed, bleed_color = f"{bleed} → {after}", "text"
                    if plan.stretch >= 0.0005:
                        note, note_color = f"Stretches {plan.stretch:.1%}", "sub"
                    if plan.note:
                        note = "   ·   ".join(filter(None, (plan.note, note)))
                for column, text, color in ((2, size, size_color), (3, bleed, bleed_color), (4, note, note_color)):
                    item.setText(column, text)
                    item.setToolTip(column, text)
                    item.setForeground(column, QColor(colors[color]))
        self._count()

    def _count(self, *_):
        count = len(self.chosen())
        self.apply.setText(f" Change {count_text(count)}" if count else " Nothing to change")
        self.apply.setEnabled(bool(count))

    def chosen(self):
        return {k: plan for k, plan in self.plans.items()
                if plan and (plan.changed or plan.bleed) and not plan.problem and self.items[k].checkState(0) == CHECKED}


class SizeActions:
    def setup_sizing(self):
        self.batches = []  # {key: (layout before, layout after)} of every batch that undo may still reach

    def batch_size(self):
        """Several selected artboards, or else all of them."""
        if self.busy or self.pending or not self.profiles or not self.piece_editor.apply_fields():
            return
        self._commit()
        checked = self.tree.checked
        dialog = SizeDialog(self, [k for k in self.profiles if len(checked) < 2 or k in checked])
        accepted, plans = dialog.exec(), dialog.chosen()
        dialog.deleteLater()
        if accepted and plans and not self.busy:
            self.resize_artboards({k: plan for k, plan in plans.items() if k in self.profiles})

    def change_selected(self, keys, *, width=None, height=None, allowance=Allowance()):
        """Set what is given on all of these artboards. A side that is not given stays as it is."""
        if self.busy or self.pending or not self.piece_editor.apply_fields():
            return
        self._commit()
        plans, refused = {}, []
        for key in keys:
            now, sides = finished_size(self.profiles[key]), (width, height)
            if now and self.keep_shape and (width is None) != (height is None):
                try:
                    sides = in_proportion(now, self.profiles[key].active_bleed_mm, width=width, height=height)
                except ValueError as exc:
                    refused.append(str(exc))
                    continue
            elif now and sides != (None, None):
                sides = [new if new is not None else old for new, old in zip(sides, now, strict=True)]
            plan = plan_resize(self.profiles[key], *sides, allowance)
            if plan.problem:
                refused.append(plan.problem)
            elif plan.changed or plan.bleed:
                plans[key] = plan
        if plans:
            self.resize_artboards(plans)
        if refused:
            changed = f"Changed {count_text(len(plans))}, but not" if plans else "Could not change"
            self._status(f"{changed} {count_text(len(refused))}. {'. '.join(dict.fromkeys(refused))}.", True, temporary=True)

    def resize_artboards(self, plans):
        # The open artboard joins in even if nothing changes there, so that Ctrl+Z works right after this.
        batch = {}
        for key in dict.fromkeys([*plans, self.active]):
            if key is None:
                continue
            p = self.profiles[key]
            state = self.history.setdefault(key, History(measurements(p)))
            if plan := plans.get(key):
                self.invalid_totals.pop(key, None)
                p.panel_widths, p.height_mm = plan.panel_widths, plan.height_mm
                for name, value in plan.bleed.items():
                    setattr(p, name, value)
                p.mark_edited()
            before, state.committed = state.committed, measurements(p)
            state.undo = [*state.undo, before][-60:]
            state.redo.clear()
            batch[key] = before, state.committed
        self.batches = [*self.batches, batch][-60:]
        self.restored.clear()
        moved = self._show_sizes(plans)
        self._status(f"Changed {count_text(len(plans))}. Ctrl+Z takes it back."
                     + (" Arranged them again so they don't overlap." if moved else ""), temporary=True)

    def _show_sizes(self, keys):
        """Bring the list, the canvas and the settings up to date. Says if artboards had to move."""
        scene = self.canvas.scene
        apart = not overlapping(scene.rects)
        for key in keys:
            self.tree.refresh(key)
        with self.canvas.still():
            scene.update_boards(keys)
        if self.active in keys:
            self._sync(edited=True)
        else:
            self.schedule_recovery()
            self._enable()
        self.canvas.update()
        if apart and overlapping(scene.rects):
            self.canvas.arrange(stay=True)
            return True
        return False

    def _batch_step(self, direction, layout):
        """Undo or redo the rest of a batch, except for artboards that were changed since."""
        batch = next((b for b in self.batches if self.active in b
                      and b[self.active][direction > 0] is layout), None)
        keys = []
        for key, layouts in (batch or {}).items():
            state = self.history.get(key)
            if key == self.active or key not in self.profiles or state is None:
                continue
            source, target = (state.undo, state.redo) if direction < 0 else (state.redo, state.undo)
            if source and source[-1] is layouts[direction > 0]:
                target.append(state.committed)
                state.committed = source.pop()
                self.invalid_totals.pop(key, None)
                for name, value in state.committed.items():
                    setattr(self.profiles[key], name, value)
                self.profiles[key].mark_edited()
                keys.append(key)
        if keys:
            self._show_sizes(keys)
            later = len(batch) - 1 - len(keys)
            self._status(f"{'Took back' if direction < 0 else 'Made again'} the batch change of {count_text(len(keys) + 1)}."
                         + (f" {count_text(later)} changed since then stay as they are." if later else ""), temporary=True)
