"""The floating settings while several artboards are selected. A change goes to every one of them."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QButtonGroup, QSizePolicy

from src.artboard_cutter_core.layout import format_panel_label
from src.artboard_cutter_core.overlap_marks import parse_mark_opacity
from src.artboard_cutter_core.sizing import Allowance, finished_size

from .controls import Field, Inspector, Opacity, Switch, above, box, label, line, row
from .floating import FloatingInspector
from .issues import IssueList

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
        percent = self.fields["overlap_mark_opacity"] = Field("%")
        for name, field in self.fields.items():
            field.editingFinished.connect(partial(self.apply, name))
        layout.addWidget(studio.size_row(self.fields["width"], self.fields["height"]))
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
        self.marks = Switch("Overlap marks of all selected artboards")
        self.marks.setToolTip("Turn overlap marks on or off for all selected artboards.")
        self.marks.toggled.connect(lambda on: self._change(allowance=Allowance(overlap_marks=on)))
        self.marks_note = label("", "hint")
        self.allowance.layout().addWidget(row(label("Overlap marks", "text"), self.marks_note, None, self.marks))
        self.opacity = Opacity(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setAccessibleName("Mark opacity of all selected artboards")
        self.opacity.valueChanged.connect(self._slide)
        self.opacity.sliderReleased.connect(partial(self.apply, "overlap_mark_opacity"))
        percent.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        percent.setFixedWidth(74)
        percent.setAccessibleName("Mark opacity of all selected artboards (%)")
        self.opacity_row = row(label("Opacity"), self.opacity, percent, spacing=12)
        self.allowance.layout().addWidget(self.opacity_row)
        layout.addWidget(self.allowance)
        self.warnings = box(vertical=True, spacing=8)
        self.warnings.layout().addWidget(line())
        self.warnings.layout().addWidget(label("Warnings", "heading"))
        self.issues = IssueList(studio, lambda: self.keys)
        self.warnings.layout().addWidget(self.issues)
        layout.addWidget(self.warnings)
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
        layout = self.form.layout()
        # Without a line that wraps, a layout has no height for a width and says -1.
        return 42 + (layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height())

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
            "overlap_mark_opacity": common(shown_number(p.overlap_mark_opacity) for p in profiles),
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
        self.switch.show_share(on, count)
        self.allowance.setVisible(on == count)
        self.bleed_note.setVisible(on != count)
        self.bleed_note.setText(f"{VARIES}. On for {on} of {count} artboards." if on else
                                "Panels print at their finished size. Each artboard remembers its values.")
        left = common(p.overlap_mode.strip().lower().startswith("left") for p in profiles)
        self.methods.setExclusive(False)
        for i, button in enumerate(self.methods.buttons()):
            button.setChecked(left is not None and i == left)
        self.methods.setExclusive(left is not None)
        marked = sum(p.overlap_marks for p in profiles)
        self.marks.show_share(marked, count)
        self.marks_note.setText(f"On for {marked} of {count}" if 0 < marked < count else "")
        self.opacity_row.setVisible(marked == count)
        if not self.opacity.isSliderDown():
            with QSignalBlocker(self.opacity):
                self.opacity.setValue(self._percent(values["overlap_mark_opacity"] or profiles[0].overlap_mark_opacity))
        self.issues.refresh()
        self.warnings.setVisible(not self.issues.empty)

    @staticmethod
    def _percent(text):
        try:
            return parse_mark_opacity(text)
        except ValueError:
            return 0

    def _slide(self, value):
        """A drag shows its value, and is given to the artboards when it ends."""
        self.fields["overlap_mark_opacity"].setText(str(value))
        if not self.opacity.isSliderDown():
            self.apply("overlap_mark_opacity")

    def apply(self, name):
        """Give all selected artboards what was typed. False if it can't be used."""
        field = self.fields[name]
        text, before = field.text().strip(), self.shown.get(name, "")
        if self.isHidden() or not self.wanted or text == before:
            return True
        if not text and name != "overlap_mm":
            field.setText(before)
            return True
        wrong = "Enter a size in mm, such as 1200."
        try:
            if name == "overlap_mark_opacity":
                wrong = "Enter an opacity from 0 to 100%, without decimals."
                text = str(parse_mark_opacity(text))
            value = float(text or 0)
            good = 0 <= value < float("inf") and (value > 0 or name not in ("width", "height"))
        except ValueError:
            good = False
        if not good:
            field.setText(before)
            self.studio._status(wrong, True, temporary=True)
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
