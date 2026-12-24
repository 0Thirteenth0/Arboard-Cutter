"""The floating settings while several artboards are selected. A change goes to every one of them."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QSignalBlocker, Qt, QVariantAnimation
from PySide6.QtWidgets import QButtonGroup

from src.artboard_cutter_core.layout import format_panel_label
from src.artboard_cutter_core.sizing import Allowance, finished_size, plan_resize

from .controls import Field, Inspector, Switch, above, box, label, line, row
from .floating import FloatingInspector

VARIES = "Varies"


def common(values):
    """The one value that all of them have, or None."""
    values = set(values)
    return values.pop() if len(values) == 1 else None


def shown_number(text):
    try:
        return format_panel_label(float(text)) if text.strip() else ""
    except (ValueError, OverflowError):
        return text


class SelectionInspector(FloatingInspector):
    def __init__(self, studio):
        contents = Inspector()
        contents.setWidgetResizable(True)
        contents.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.form = box("inspector", vertical=True, margins=(8, 9, 8, 10), spacing=8)
        contents.setWidget(self.form)
        super().__init__(studio, contents)
        self.setAccessibleName("Settings of all selected artboards")
        self.focus_button.hide()
        self.closed = False  # by the user, until something else is selected
        self.shown = {}  # what each box says when nobody is typing
        layout = self.form.layout()
        self.fields = {name: Field() for name in ("width", "height", "bleed_mm", "overlap_mm")}
        for name, field in self.fields.items():
            field.editingFinished.connect(partial(self.apply, name))
        layout.addWidget(row(above("Total width", self.fields["width"]), above("Height", self.fields["height"]), spacing=12))
        self.stretch = label("", "warning")
        self.stretch.setWordWrap(True)
        layout.addWidget(self.stretch)
        layout.addWidget(line())
        self.switch = Switch("Bleed and overlap of all selected artboards")
        self.switch.setToolTip("Turn bleed and overlap on or off for all selected artboards. Each remembers its values.")
        self.switch.toggled.connect(lambda on: self._change(allowance=Allowance(on=on)))
        layout.addWidget(row(label("Bleed & overlap", "heading"), None, self.switch))
        self.bleed_note = label("", "sub")
        self.bleed_note.setWordWrap(True)
        layout.addWidget(self.bleed_note)
        self.allowance = box(vertical=True, spacing=8)
        self.allowance.layout().addWidget(
            row(above("Bleed", self.fields["bleed_mm"]), above("Overlap", self.fields["overlap_mm"]), spacing=12))
        segment = box("segment", margins=(3, 3, 3, 3), spacing=3)
        self.methods = QButtonGroup(self)
        for name, key in (("Shared", "shared"), ("Left", "left")):
            button = studio.button(" " + name, name + " overlap for all selected artboards",
                                   lambda name=name: self._change(allowance=Allowance(overlap_mode=name)), key)
            button.setCheckable(True)
            button.setFixedHeight(29)
            self.methods.addButton(button)
            segment.layout().addWidget(button, 1)
        self.allowance.layout().addWidget(segment)
        layout.addWidget(self.allowance)
        layout.addStretch()

    @property
    def keys(self):
        return [k for k in self.studio.profiles if k in self.studio.tree.checked]

    @property
    def wanted(self):
        studio = self.studio
        return len(studio.tree.checked) > 1 and studio.profile is not None and not studio.focus_mode

    def refresh(self):
        """Show, hide and fill in the window, whatever changed."""
        if len(self.studio.tree.checked) < 2:
            self.closed = False
        visible = self.wanted and not self.closed and not self.canvas.inspector_open
        self.studio.toggle_inspector.setChecked(visible or self.canvas.inspector_open)
        if not visible:
            self.hide()
            return
        self.setEnabled(not self.studio.busy and not self.studio.pending)
        opening = self.isHidden()
        self._fill(opening)
        if opening:
            self.reveal()
        elif self.height() != self._room():
            self.place(keep=True)

    def tall(self):
        width = min(298, max(1, self.canvas.width() - 12)) - 10
        return 42 + self.form.layout().totalHeightForWidth(width)

    def leave(self):
        self.closed = True
        self.refresh()

    def _fill(self, everything):
        profiles = [self.studio.profiles[k] for k in self.keys]
        count = len(profiles)
        self.set_title(f"{count} artboards selected")
        sizes = [finished_size(p) for p in profiles]
        values = {
            "width": common(format_panel_label(s[0]) if s else "" for s in sizes),
            "height": common(format_panel_label(s[1]) if s else "" for s in sizes),
            "bleed_mm": common(shown_number(p.bleed_mm) for p in profiles),
            "overlap_mm": common(shown_number(p.overlap_mm) for p in profiles),
        }
        for name, value in values.items():
            field = self.fields[name]
            if not everything and field.hasFocus() and field.text() != self.shown.get(name, ""):
                continue  # still typing
            self.shown[name] = value or ""
            field.setPlaceholderText(VARIES if value is None else "Auto" if name == "overlap_mm" else "")
            if field.text() != self.shown[name] or field.isUndoAvailable():  # from here on, Ctrl+Z takes back the change
                field.setText(self.shown[name])
        on = sum(p.bleed_on for p in profiles)
        self._show_switch(1.0 if on == count else 0.5 if on else 0.0)
        self.allowance.setVisible(on == count)
        self.bleed_note.setVisible(on != count)
        self.bleed_note.setText(f"{VARIES}. On for {on} of {count} artboards." if on else
                                "Panels print at their finished size. Each artboard remembers its values.")
        left = common(p.overlap_mode.strip().lower().startswith("left") for p in profiles)
        self.methods.setExclusive(False)
        for i, button in enumerate(self.methods.buttons()):
            button.setChecked(left is not None and i == left)
        self.methods.setExclusive(left is not None)
        stretched = [s for p in profiles if (s := plan_resize(p, None, None).stretch) > 0.01]
        self.stretch.setVisible(bool(stretched))
        if stretched:
            self.stretch.setText(f"Stretches {len(stretched)} of {count} artworks, by up to {max(stretched):.1%}.")

    def _show_switch(self, place):
        """In the middle, the switch means that some are on and some are off. The next click turns all on."""
        switch = self.switch
        with QSignalBlocker(switch):
            switch.setChecked(place == 1)
        if switch.motion.state() == QVariantAnimation.State.Running and switch.motion.endValue() == place:
            return
        switch.motion.stop()
        switch.offset = place
        switch.update()

    def apply(self, name):
        """Give all selected artboards what was typed. False if it can't be used."""
        field = self.fields[name]
        text, before = field.text().strip(), self.shown.get(name, "")
        if self.isHidden() or not self.wanted or text == before:
            return True
        if not text and name != "overlap_mm":
            field.setText(before)
            return True
        try:
            value = float(text or 0)
            good = 0 <= value < float("inf") and (value > 0 or name in ("bleed_mm", "overlap_mm"))
        except ValueError:
            good = False
        if not good:
            field.setText(before)
            self.studio._status("Enter a size in mm, such as 1200.", True, temporary=True)
            return False
        self.shown[name] = text
        if name in ("width", "height"):
            self._change({name: value})
        else:
            self._change(allowance=Allowance(**{name: text}))
        return True

    def apply_typed(self):
        return all([self.apply(name) for name, field in self.fields.items() if field.isVisibleTo(self)])

    def _change(self, sides=None, allowance=Allowance()):
        self.studio.change_selected(self.keys, allowance=allowance, **(sides or {}))
        self.refresh()
