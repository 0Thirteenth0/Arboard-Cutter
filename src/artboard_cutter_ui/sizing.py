"""Set one finished size, bleed, overlap and overlap marks for many artboards at once."""

from __future__ import annotations

from dataclasses import replace
from functools import partial

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QDialog, QHeaderView, QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from src.artboard_cutter_core.layout import format_panel_label
from src.artboard_cutter_core.overlap_marks import parse_mark_opacity
from src.artboard_cutter_core.sizing import (
    Allowance,
    finished_size,
    plan_change,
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


def marks_text(profile):
    return f"{profile.overlap_mark_opacity}%" if profile.bleed_on and profile.overlap_marks else "Off"


class SizeDialog(QDialog):
    """A box shows what all artboards have, or Varies. Only what is set here changes them, the rest stays as it is.

    chosen() gives {key: Resize} for the ticked artboards that change."""

    def __init__(self, studio, keys):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle("Batch size")
        profiles = [studio.profiles[k] for k in keys]
        self.sizes = {k: finished_size(studio.profiles[k]) for k in keys}
        self.usual = usual_size(self.sizes.values())
        self.plans = {}
        self.setMinimumSize(940, 420)
        self.resize(1080, min(690, 370 + 32 * len(keys)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Set every ticked artboard at once", "heading"))
        self.fields = self.width_edit, self.height_edit = Field(), Field()
        self.bleed_edit, self.overlap_edit = Field(), Field()
        for edit in (*self.fields, self.bleed_edit, self.overlap_edit):
            edit.setFixedWidth(116)
        self.shown = {}  # the width and height that all of them have, or None
        for i, edit in enumerate(self.fields):
            self.shown[edit] = common(format_panel_label(size[i]) if size else "" for size in self.sizes.values())
        self.typed = set()  # which of the two are to be set
        self.opacity_edit = Field("%")
        self.opacity_edit.setFixedWidth(92)
        self.mixed = set()
        for edit, name in ((self.bleed_edit, "bleed_mm"), (self.overlap_edit, "overlap_mm"),
                           (self.opacity_edit, "overlap_mark_opacity")):
            value = common(getattr(p, name).strip() for p in profiles)
            if value is None:
                self.mixed.add(edit)
                edit.setPlaceholderText(VARIES)
            else:
                edit.setText(value)
                edit.setPlaceholderText("Auto" if edit is self.overlap_edit else "")
        self.bleed_on = common(p.bleed_on for p in profiles)
        self.marks_on = common(p.overlap_marks for p in profiles)
        self.switch, self.marks = Switch(), Switch()
        self.switch.setToolTip("Turn bleed and overlap on or off. Each artboard remembers its values.")
        self.marks.setToolTip("Turn overlap marks on or off.")
        self.switch.show_share(sum(p.bleed_on for p in profiles), len(profiles))
        self.marks.show_share(sum(p.overlap_marks for p in profiles), len(profiles))
        self.switch.toggled.connect(self._switch)
        self.marks.toggled.connect(self._switch_marks)

        def switch_column(title, switch):
            holder = row(switch, None)
            holder.setFixedHeight(32)
            column = above(title, holder)
            column.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            switch.setAccessibleName(title.replace("&", "and"))
            return column

        self.opacity = above("Opacity", self.opacity_edit)
        self.allowance = row(above("Bleed", self.bleed_edit), above("Overlap", self.overlap_edit),
                             switch_column("Overlap marks", self.marks), self.opacity, spacing=12)
        sides = studio.size_row(*self.fields)
        self.chain = studio.chains[-1]
        self.chain.setAutoDefault(False)
        self.chain.clicked.connect(self._plan)
        studio.show_shape()
        settings = row(sides, line(True),
                       switch_column("Bleed & overlap", self.switch), self.allowance, None, spacing=12)
        layout.addWidget(settings)
        layout.addWidget(label(
            f"Finished size, without bleed. {VARIES} means that they differ. Each artboard keeps its own value until you set one here.", "sub"))
        self.hint = label("", "sub")
        layout.addWidget(self.hint)
        self.odd = label("", "warning")
        self.odd.setWordWrap(True)
        self.odd.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.use_usual = studio.button(f"Use {size_text(self.usual)}", "Set the size that most of them have", self._use_usual, kind="outline")
        self.use_usual.setAutoDefault(False)
        layout.addWidget(row(self.use_usual, self.odd, spacing=12))
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Artboards to change")
        self.tree.setHeaderLabels(["Artboard", "Size now", "Size after", "Bleed / overlap", "Marks", "Note"])
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(62, 28))
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 162), (2, 150), (3, 178), (4, 104), (5, 216)):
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
        self.use_usual.setVisible(bool(odd))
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
        for edit in self.fields:
            edit.textChanged.connect(partial(self._type_side, edit))
        for edit in (self.bleed_edit, self.overlap_edit, self.opacity_edit):
            edit.textChanged.connect(self._plan)
        self.tree.itemChanged.connect(self._count)
        self._plan()
        self.width_edit.setFocus()
        self.width_edit.selectAll()

    def _type_side(self, edit, text):
        """With the chain on, the side that was typed last leads and the other follows."""
        self.typed.discard(edit)
        if text.strip():
            self.typed.add(edit)
            if self.studio.keep_shape:
                self.typed &= {edit}
        self._plan()

    def _use_usual(self):
        self.typed = set(self.fields)
        for edit, side in zip(self.fields, self.usual, strict=True):
            with QSignalBlocker(edit):
                edit.setText(format_panel_label(side))
        self._plan()

    def _show_sides(self):
        """What a side says while it is not being set."""
        for edit in self.fields:
            if edit in self.typed:
                continue
            follows = self.studio.keep_shape and bool(self.typed)
            shown = self.shown[edit]
            edit.setPlaceholderText("Auto" if follows else VARIES if shown is None else shown)
            text = "" if follows else shown or ""
            if edit.text() != text and not edit.hasFocus():
                with QSignalBlocker(edit):
                    edit.setText(text)

    def _switch(self, on):
        self.bleed_on = on
        self._plan()

    def _switch_marks(self, on):
        self.marks_on = on
        self._plan()

    def _wanted(self):
        """Width, height and allowance as typed, or None while they can't be used."""
        try:
            sides = [float(edit.text()) if edit in self.typed else None for edit in self.fields]
            if not all(s is None or 0 < s < float("inf") for s in sides):
                return None
            if not self.bleed_on:  # the rest is out of sight, so each artboard keeps its values
                return *sides, Allowance(self.bleed_on)
            bleed, overlap, opacity = (None if edit in self.mixed and not edit.text().strip() else edit.text().strip()
                                       for edit in (self.bleed_edit, self.overlap_edit, self.opacity_edit))
            if not all(value is None or 0 <= float(value) < float("inf") for value in (bleed, overlap or None)):
                return None
            if not self.marks_on:
                opacity = None
            elif opacity is not None:
                opacity = str(parse_mark_opacity(opacity))
        except ValueError:
            return None
        return *sides, Allowance(True, bleed, overlap, overlap_marks=self.marks_on, overlap_mark_opacity=opacity)

    def _plan(self, *_):
        self._show_sides()
        self.allowance.setVisible(self.bleed_on is True)
        self.opacity.setVisible(self.marks_on is True)
        self.hint.setText({
            None: "Some artboards have bleed and overlap on and some off. They stay so until you use the switch.",
            False: "Bleed and overlap are off. Each artboard remembers its values.",
            True: "An empty overlap is twice the bleed." if self.overlap_edit not in self.mixed else "",
        }[self.bleed_on])
        self.hint.setVisible(bool(self.hint.text()))
        wanted = self._wanted()
        colors = self.studio.colors
        with QSignalBlocker(self.tree):
            for key, item in self.items.items():
                profile = self.studio.profiles[key]
                plan = self.plans[key] = plan_change(profile, *wanted, keep_shape=self.studio.keep_shape) if wanted else None
                item.setDisabled(bool(plan and plan.problem))
                marks, marks_color = marks_text(profile), "sub"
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
                    if (after := marks_text(replace(profile, **plan.bleed))) != marks:
                        marks, marks_color = f"{marks} → {after}", "text"
                    if plan.note:
                        note = "   ·   ".join(filter(None, (plan.note, note)))
                for column, text, color in ((2, size, size_color), (3, bleed, bleed_color), (4, marks, marks_color),
                                            (5, note, note_color)):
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
        self.chains.remove(dialog.chain)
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
            plan = plan_change(self.profiles[key], width, height, allowance, keep_shape=self.keep_shape)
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
