"""Panel, print and color controls for the active artwork."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QListWidget,
    QSizePolicy,
    QStackedWidget,
)

from src.artboard_cutter_core.batch import export_options, validate_profile
from src.artboard_cutter_core.color_management import ICC_MODES, RENDERING_INTENTS
from src.artboard_cutter_core.layout import (
    artwork_scale,
    format_panel_label,
    format_panel_widths,
    panel_width_tokens,
    parse_widths_list,
    redistribute_panel_widths,
)
from src.artboard_cutter_core.modes import is_pdf_preserve_mode
from src.artboard_cutter_core.overlap_marks import (
    cut_ticks,
    mark_length_mm,
    raster_mark_ranges,
)
from src.artboard_cutter_core.picture_quality import LOW_DPI, lowest_picture
from src.artboard_cutter_core.raster_export import (
    choose_safe_raster_dpi,
    render_dimensions,
)
from src.artboard_cutter_core.settings import EXPORT_PRESET_FIELDS
from src.artboard_cutter_core.sizing import finished_size, in_proportion
from src.artboard_cutter_core.units import mm_to_pt
from src.artboard_cutter_core.workflow import PendingExportJob

from .controls import (
    Choice,
    Count,
    Field,
    Inspector,
    Opacity,
    Switch,
    Widths,
    above,
    box,
    label,
    line,
    row,
)
from .issues import IssueList
from .pieces import PieceInspector
from .style import icon

EDIT_FIELDS = ("crop", "cuts", "panel_widths", "height_mm", "pending_panel_count", "raster_export_format",
               "preserve_vectors", "vector_fit_mode", *EXPORT_PRESET_FIELDS)


@dataclass
class History:
    committed: dict
    undo: list = field(default_factory=list)
    redo: list = field(default_factory=list)


def measurements(profile):
    return {name: getattr(profile, name) for name in EDIT_FIELDS}


def format_index(profile):
    if is_pdf_preserve_mode(profile.export_mode):
        return 0
    return {"PDF": 1, "TIFF": 2, "TIF": 2, "JPG": 3, "JPEG": 3}[profile.export_format.upper()]


def mark_feedback(options, canvas):
    """Do not show registration strokes that would cross the raster trim boundary."""
    if not options.overlap_marks:
        return ""
    if not options.overlap_mark_opacity:
        return "Marks are invisible at 0% opacity."
    if len(canvas.panels) < 2 or not options.bleed_mm or not options.overlap_mm:
        return "Marks need two panels, positive bleed and overlap."
    if options.cuts:
        if not any(next(cut_ticks(p, options.bleed_mm), None) for p in canvas.panels):
            return "No joins reach the outside bleed."
        if options.export_fmt != "pdf":
            dpi = options.dpi
            jpeg = options.export_fmt == "jpg"
            if jpeg:
                sizes = [(mm_to_pt(p.outer_width), mm_to_pt(p.outer_height)) for p in canvas.panels]
                dpi, _ = choose_safe_raster_dpi(sizes, dpi, options.color_mode, "jpg", layout=canvas.panels)
            drawn, skipped = canvas.prepare_raster_ticks(dpi, jpeg)
            if skipped:
                return f"Marks skipped ({skipped} of {drawn + skipped}). Increase bleed or DPI."
        return ""
    if options.export_fmt != "pdf":
        size = mm_to_pt(max(p.outer_width for p in canvas.panels)), mm_to_pt(canvas.page_h)
        dpi = options.dpi
        jpeg = options.export_fmt == "jpg"
        if jpeg:
            dpi, _ = choose_safe_raster_dpi([size], dpi, options.color_mode, "jpg", layout=canvas.panels)
        _, height = render_dimensions(*size, dpi)
        if not raster_mark_ranges(options.bleed_mm, canvas.page_h, height, jpeg=jpeg):
            return "Marks skipped. Increase bleed or DPI."
    return ""


class Editor:
    def _section(self, form, title, switch=None):
        body = box(vertical=True, spacing=6)
        display = title.replace("&", "&&")

        def toggle():
            body.setVisible(body.isHidden())
            heading.setText(("▸   " if body.isHidden() else "▾   ") + display)
            heading.setToolTip(("Expand " if body.isHidden() else "Collapse ") + title)

        heading = self.button("▾   " + display, "Collapse " + title, toggle, kind="section")
        heading.setAccessibleName(title)
        heading.setFixedHeight(26)
        if switch:
            line_up = row(heading, switch)
            line_up.layout().setStretch(0, 1)
            form.addWidget(line_up)
            # Switching it on has to show what was switched on.
            switch.toggled.connect(lambda checked: checked and not self._syncing and body.isHidden() and toggle())
        else:
            form.addWidget(heading)
        form.addWidget(body)
        return body.layout()

    def _inspector_page(self):
        scroll = Inspector()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        controls = box("inspector", vertical=True, margins=(8, 9, 8, 10), spacing=6)
        scroll.setWidget(controls)
        self.pages.addWidget(scroll)
        return controls.layout()

    def _inspector(self):
        panel = box("inspector", vertical=True, spacing=0)
        self.pages = QStackedWidget()
        self.page_tabs = QButtonGroup(self)
        tabs = box(margins=(4, 0, 4, 0), spacing=3)
        for i, name in enumerate(("Layout", "Output", "Pieces", "Warnings")):
            tab = self.button(name, f"Show {name.lower()} settings", partial(self.pages.setCurrentIndex, i),
                              kind="tab")
            tab.setCheckable(True)
            tab.setFixedHeight(34)
            self.page_tabs.addButton(tab, i)
            tabs.layout().addWidget(tab, 1)
        panel.layout().addWidget(tabs)
        self.separator = line()
        panel.layout().addWidget(self.separator)
        self.artwork_color = label("", "text")
        self.artwork_color.setAccessibleName("Color mode of the artwork")
        color_row = row(label("Artwork color"), None, self.artwork_color)
        color_row.layout().setContentsMargins(8, 7, 17, 6)
        panel.layout().addWidget(color_row)
        self.picture_quality = label("", "text")
        self.picture_quality.setAccessibleName("Picture quality at the printed size")
        self.picture_row = row(label("Picture quality"), None, self.picture_quality)
        self.picture_row.layout().setContentsMargins(8, 0, 17, 6)
        self.picture_row.hide()
        panel.layout().addWidget(self.picture_row)
        panel.layout().addWidget(self.pages, 1)
        self.pages.currentChanged.connect(lambda i: self.page_tabs.button(i).setChecked(True))
        form = self._inspector_page()
        self.piece_editor = PieceInspector(self)
        form.addWidget(self.piece_editor.tabs)
        self.vertical_controls = box(vertical=True, spacing=6)
        form.addWidget(self.vertical_controls)
        reset = self.button("", "Reset dimensions to original size", self.reset, "reset")
        vertical = self.vertical_controls.layout()
        vertical.addWidget(row(label("Panel layout", "heading"), None, reset))
        self.total = Field()
        self.total.textChanged.connect(self._scale_width)
        self.total.editingFinished.connect(self._commit)
        self.height_edit = self._field("height_mm")
        vertical.addWidget(self.size_row(self.total, self.height_edit))
        self.count = Count()
        self.count.setAccessibleName("Number of equal panels")
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count.setStyleSheet("QLineEdit {background: transparent; padding: 0; border: none;}")
        self.count.setFixedSize(50, 30)
        self.count.applied.connect(self._divide)
        self.count.textChanged.connect(self._count_changed)
        stepper = box("stepper", spacing=0)
        for w in (self.button("", "One fewer panel", lambda: self._step(-1), "minus"), self.count,
                  self.button("", "One more panel", lambda: self._step(1), "plus")):
            stepper.layout().addWidget(w)
        self.apply_count = self.button("Set", "Redistribute widths evenly", lambda: self._divide(self.count.value()),
                                       kind="outline")
        self.vertical_controls.layout().addWidget(row(label("Panels"), None, stepper, self.apply_count))
        self.widths = Widths(self._edit_width, self._commit)
        self.list_view = self.button("Edit list", "Switch between individual widths and a single list",
                                     self._toggle_list, "panel", "link")
        self.list_view.setFixedHeight(23)
        width_group = box(vertical=True, spacing=5)
        width_group.layout().addWidget(row(label("Panel widths (mm)"), None, self.list_view))
        width_group.layout().addWidget(self.widths)
        vertical.addWidget(width_group)
        form.addWidget(self.piece_editor)
        form.addWidget(line())
        self.bleed_switch = Switch("Bleed and overlap")
        self.bleed_switch.setToolTip("Turn bleed and overlap on or off. The values are kept.")
        self.bleed_switch.toggled.connect(lambda checked: self._change("bleed_on", checked))
        section = self._section(form, "Bleed & overlap", self.bleed_switch)
        self.bleed_off = label("", "sub")
        self.bleed_off.setWordWrap(True)
        section.addWidget(self.bleed_off)
        self.bleed_controls = box(vertical=True, spacing=6)
        section.addWidget(self.bleed_controls)
        bleed = self.bleed_controls.layout()
        self.bleed = self._field("bleed_mm")
        self.overlap = self._field("overlap_mm")
        self.overlap.setPlaceholderText("Auto")
        bleed.addWidget(row(above("Bleed", self.bleed), above("Overlap", self.overlap), spacing=12))
        segment = box("segment", margins=(3, 3, 3, 3), spacing=3)
        self.methods = QButtonGroup(self)
        for name, key in (("Shared", "shared"), ("Left", "left")):
            button = self.button(" " + name, name + " overlap", partial(self._change, "overlap_mode", name), key)
            if key == "left":
                button.setToolTip("The right piece extends left. At horizontal joins the lower piece extends up.")
            button.setCheckable(True)
            button.setFixedHeight(29)
            self.methods.addButton(button)
            segment.layout().addWidget(button, 1)
        bleed.addWidget(segment)
        self.mark_toggle = Switch()
        self.mark_toggle.toggled.connect(lambda checked: self._change("overlap_marks", checked))
        self.mark_rule = label("Outer bleed only", "hint")
        self.mark_rule.setToolTip("Marks are skipped around openings, in gaps and at interior joins.")
        bleed.addWidget(row(label("Overlap marks", "text"), self.mark_rule, None, self.mark_toggle))
        self.opacity = Opacity(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setAccessibleName("Mark opacity")
        self.opacity.valueChanged.connect(self._slide)
        self.opacity.sliderReleased.connect(self._commit)
        self.percent = self._field("overlap_mark_opacity", "%")
        self.percent.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.percent.setFixedWidth(68)
        self.percent.setAccessibleName("Mark opacity (%)")
        self.opacity_row = row(label("Opacity"), self.opacity, self.percent, spacing=12)
        bleed.addWidget(self.opacity_row)
        form.addStretch()
        form = self._inspector_page()
        output_page = form
        form = self._section(output_page, "Export format")
        formats = ["Lossless PDF", "Raster PDF", "TIFF", "JPG"]
        self.mode = Choice(formats, "Export format")
        self.mode.setPlaceholderText("Mixed formats")
        self.mode.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.output_format = Choice(formats, "Output format")
        self.output_format.currentIndexChanged.connect(partial(self._mode, inspector=True))
        self.mode.currentIndexChanged.connect(self._mode)
        form.addWidget(self.output_format)
        self.dpi = self._field("dpi", "")
        self.color = Choice(["RGB", "CMYK"], "Color mode")
        self.color.currentTextChanged.connect(lambda value: self._change("color_mode", value))
        self.raster = row(above("DPI", self.dpi), above("Color", self.color), spacing=12)
        form.addWidget(self.raster)
        self.icc = Choice(ICC_MODES, "ICC handling")
        self.icc.currentTextChanged.connect(lambda text: self._change("icc_mode", text))
        self.icc_mode_row = above("ICC handling", self.icc)
        form.addWidget(self.icc_mode_row)
        self.icc_path = self._field("icc_profile_path", "")
        self.icc_path.setAccessibleName("Output profile")
        self.icc_path.setPlaceholderText("Choose an ICC or ICM file")
        self.profile_row = row(self.icc_path, self.button("", "Browse profiles", self.choose_icc, "open"))
        form.addWidget(self.profile_row)
        self.intent = Choice(RENDERING_INTENTS, "Rendering intent")
        self.intent.currentTextChanged.connect(lambda text: self._change("rendering_intent", text))
        self.intent_row = above("Rendering intent", self.intent)
        form.addWidget(self.intent_row)
        self.mode_note = label("Preserves vectors and original image samples.", "sub")
        self.mode_note.setWordWrap(True)
        form.addWidget(self.mode_note)
        form = output_page
        form.addWidget(line())
        self.presets = Choice([], "Export preset")
        self.apply_button = self.button("Apply", "Use selected preset", self.apply_preset, kind="outline")
        self.apply_button.setFixedWidth(64)
        self.presets.setPlaceholderText("No saved presets")
        self.delete_preset_button = self.button("Delete", "Delete selected preset", self.delete_preset, kind="link")
        save = self.button("Save", "Save current export settings as a preset", self.save_preset, kind="link")
        form.addWidget(row(label("Export preset", "heading"), None, save, self.delete_preset_button))
        form.addWidget(row(self.presets, self.apply_button))
        self.refresh_presets()
        form.addStretch()
        self._show_mode()
        self.piece_list = QListWidget()
        self.piece_list.setAccessibleName("Print pieces including bleed and overlap")
        self.piece_list.setUniformItemSizes(True)
        self.pages.addWidget(self.piece_list)
        form = self._inspector_page()
        self.no_issues = label("Nothing to warn about.", "sub")
        form.addWidget(self.no_issues)
        self.issue_list = IssueList(self, lambda: [self.active])
        form.addWidget(self.issue_list)
        form.addStretch()
        self.piece_list.currentRowChanged.connect(self.drawer.proofs._pick)
        self.canvas.previewChanged.connect(self._refresh_pieces)
        self.canvas.proofChanged.connect(self._select_piece)
        self.pages.currentChanged.connect(self._refresh_pieces)
        return panel

    def size_row(self, width, height):
        """The two sides with the chain between them, as in Illustrator."""
        chain = self.button("", "", self._toggle_shape)
        chain.setAccessibleName("Keep proportions")
        chain.setCheckable(True)
        chain.setFixedSize(26, 32)
        chain.setIconSize(QSize(16, 16))
        self.chains.append(chain)
        sides = row(above("Total width", width), chain, above("Height", height), spacing=4)
        sides.layout().setAlignment(chain, Qt.AlignmentFlag.AlignBottom)
        return sides

    def _toggle_shape(self):
        self.keep_shape = not self.keep_shape
        self.show_shape()

    def show_shape(self):
        for chain in self.chains:
            chain.setChecked(self.keep_shape)
            chain.setIcon(icon("link" if self.keep_shape else "unlink", self.colors["accent" if self.keep_shape else "sub"]))
            chain.setToolTip("Proportions are kept. Type one side and the other follows.\nClick to size each side on its own."
                             if self.keep_shape else
                             "Each side has its own size.\nClick to keep the proportions when you type one side.")

    def _kept_size(self):
        """(size, bleed) from before the side that is being typed, or None when the other side doesn't follow it."""
        if not self.keep_shape or self.profile.cuts:
            return None
        try:
            before = replace(self.profile, **self.history[self.active].committed)
            size = finished_size(before)
            return (size, before.active_bleed_mm) if size else None
        except ValueError:
            return None

    def show_colors(self, colors):
        self.artwork_color.setText(colors.label if colors else "Unknown")
        self.artwork_color.setToolTip(colors.details if colors else "The color mode of this file could not be read.")
        self._mark(self.artwork_color, bool(colors and colors.mixed))

    def show_pictures(self, sx, sy):
        """How sharp the artwork's weakest picture is at this size."""
        low = lowest_picture(self.canvas.cache.pictures.get(self.active, ()), sx, sy, self.profile.crop)
        self.picture_row.setVisible(bool(low))
        if not low:
            return
        self.picture_quality.setText(f"{low.label}, blurry" if low.blurry else low.label)
        self.picture_quality.setToolTip(
            f"The picture with the fewest pixels prints {low.width_mm:.0f} × {low.height_mm:.0f} mm at {low.label}.\n"
            f"Below {LOW_DPI} dpi a picture looks blurry on a wall. Text and shapes stay sharp at any size.")
        self._mark(self.picture_quality, any("blurry" in issue.code for issue in self.live_issues()))

    @staticmethod
    def _mark(widget, warning):
        style = "warning" if warning else "text"
        if widget.objectName() != style:
            widget.setObjectName(style)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def _select_piece(self, index):
        if self.pages.currentIndex() == 2:
            with QSignalBlocker(self.piece_list):
                self.piece_list.setCurrentRow(index)

    def _refresh_pieces(self):
        if self.pages.currentIndex() != 2:
            return
        strip = self.drawer.proofs
        with QSignalBlocker(self.piece_list):
            self.piece_list.clear()
            self.piece_list.addItems([f"{name}    {strip.dimensions(i)}" for i, name in enumerate(strip.names)])
        self._select_piece(self.canvas.proof_index)

    def choose_icc(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Select output profile", self.icc_path.text(),
                                                  "Color profiles (*.icc *.icm);;All files (*.*)")
        if filename:
            self.icc_path.setText(filename)
            self._commit()

    def _field(self, name, unit="mm"):
        widget = Field(unit)
        widget.textChanged.connect(lambda value: self._change(name, value, commit=False))
        widget.editingFinished.connect(self._commit)
        return widget

    def _count_changed(self, text):
        if self._syncing or not self.profile or self.busy:
            return
        try:
            current = len(panel_width_tokens(self.profile.panel_widths))
        except ValueError:
            current = 0
        self.profile.pending_panel_count = None if current and self.count.value() == current else text
        self._refresh(edited=True)

    def _step(self, step):
        try:
            n = len(panel_width_tokens(self.profile.panel_widths))
        except ValueError:
            n = 0
        self._divide(max(1, n + step))

    def _divide(self, count):
        if self._syncing or not self.profile or self.busy:
            return
        try:
            widths = parse_widths_list(self.profile.panel_widths)
            if not widths or not all(v > 0 for v in widths) or self.active in self.invalid_totals:
                raise ValueError("Enter a positive width for each panel first.")
            if not 1 <= count <= 999:
                raise ValueError("Enter a panel count between 1 and 999.")
            self._drag_widths(redistribute_panel_widths(sum(widths), count))
            self._commit()
        except (ValueError, OverflowError) as exc:
            self._status(str(exc), True)

    def _toggle_list(self):
        self.list_mode = not self.list_mode
        self._show_widths()

    def _render_widths(self, *, update_total=True, update_fields=True):
        p = self.profile
        try:
            widths = parse_widths_list(p.panel_widths)
            total = sum(widths)
            valid = bool(widths and math.isfinite(total) and all(w > 0 for w in widths))
        except (ValueError, OverflowError):
            valid, widths = False, []
        current = p.pending_panel_count
        self.count.setText(current if current is not None else str(len(widths) or 1))
        if update_total:
            text = format_panel_label(total) if valid else ""
            self.total.setText(self.invalid_totals.get(self.active, text))
        if update_fields:
            short = valid and len(widths) <= 4
            self._separate = short and not self.list_mode
            self.list_view.setVisible(bool(short))
            self.list_view.setText(" Edit list" if self._separate else " Split fields")
            fields = panel_width_tokens(p.panel_widths) if self._separate else [p.panel_widths]
            self.widths.display(fields, self._separate)

    def _show_widths(self, **kwargs):
        was_syncing = self._syncing
        self._syncing = True
        try:
            self._render_widths(**kwargs)
        finally:
            self._syncing = was_syncing

    def _edit_width(self):
        if self._syncing or not self.profile or self.busy:
            return
        tokens = [edit.value.exact for edit in self.widths.fields]
        # Keep an incomplete measurement invalid even across a row change or recovery.
        if self._separate:
            tokens = [v.strip() or "?" for v in tokens]
        self.profile.panel_widths = " ".join(tokens)
        if self._separate and any(len(t.split()) > 1 or "," in t for t in tokens):
            # A pasted width list is visible in its entirety in the list editor.
            self.list_mode = True
            self._show_widths()
        self.invalid_totals.pop(self.active, None)
        self.profile.pending_panel_count = None
        self._show_widths(update_fields=False)
        self._refresh(edited=True)

    def _scale_width(self, text):
        if self._syncing or not self.profile or self.busy:
            return
        try:
            total = float(text)
            previous = parse_widths_list(self.profile.panel_widths)
            if not previous or any(v <= 0 for v in previous):
                raise ValueError
            original = sum(previous)
            scaled = [v / original * total for v in previous]
            scaled[-1] = total - sum(scaled[:-1])
            if not all(0 < v < float("inf") for v in scaled):
                raise ValueError
            kept = self._kept_size()
            height = in_proportion(*kept, width=total)[1] if kept else None
        except (ValueError, OverflowError):
            self.invalid_totals[self.active] = text
            self._refresh()
            return
        self.invalid_totals.pop(self.active, None)
        self.profile.panel_widths = format_panel_widths(scaled)
        if height is not None:
            self.profile.height_mm = str(height).removesuffix(".0")
            with QSignalBlocker(self.height_edit):
                self._show_number(self.height_edit, "height_mm")
        self._show_widths(update_total=False)
        self._refresh(edited=True)

    def _scale_height(self):
        """The height was typed, so the panels follow it when the proportions are kept."""
        kept = self._kept_size()
        if not kept:
            return
        try:
            height = float(self.profile.height_mm)
            if not 0 < height < float("inf"):
                raise ValueError
        except ValueError:
            return  # the height itself is reported
        try:
            total = in_proportion(*kept, height=height)[0]
        except ValueError:
            self.invalid_totals[self.active] = self.total.text()
            return
        widths = parse_widths_list(self.history[self.active].committed["panel_widths"])
        scaled = [w / kept[0][0] * total for w in widths]
        scaled[-1] = total - sum(scaled[:-1])
        self.invalid_totals.pop(self.active, None)
        self.profile.panel_widths = format_panel_widths(scaled)
        self._show_widths()

    def _remember_layout(self):
        p = self.profile
        self._before_drag = (self.active, p.panel_widths, p.cuts, self.piece_editor.index,
                             p.output_status, p.validation_state)

    def _restore_layout(self):
        key, widths, cuts, index, status, validation = self._before_drag
        if key == self.active and not self.busy:
            p = self.profile
            p.panel_widths, p.cuts = widths, cuts
            p.output_status, p.validation_state = status, validation
            self.piece_editor.index = index
            self.tree.refresh(key)
            self._sync()
            self.schedule_recovery()

    def _drag_widths(self, widths):
        if not self.profile or self.busy:
            return
        self.profile.panel_widths = format_panel_widths(widths)
        self.profile.pending_panel_count = None
        self.invalid_totals.pop(self.active, None)
        self._show_widths()
        self._refresh(edited=True)

    def _selection_format(self):
        indices = {format_index(self.profiles[k]) for k in self.tree.checked}
        if not indices:
            indices.add(format_index(self.profile) if self.profile else 0)
        with QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(next(iter(indices)) if len(indices) == 1 else -1)
        self.mode.setToolTip("Change format for all selected artboards" if self.tree.checked
                             else "Change format for the active artwork")

    def _mode(self, index, *, inspector=False):
        if self._syncing or not self.profile or self.busy or index < 0:
            return
        # The inspector edits its named artwork. The footer follows the print
        # selection even when a different file-list row has keyboard focus.
        keys = {self.active} if inspector or not self.tree.checked else self.tree.checked
        if index and self.active in keys:
            self.pages.setCurrentIndex(1)
        fmt = ("PDF", "PDF", "TIFF", "JPG")[index]
        for key in keys:
            p = self.profiles[key]
            if format_index(p) == index:
                continue
            if key not in self.history:
                self.history[key] = History(measurements(p))
            p.export_mode = "PDF Preserve" if index == 0 else "Raster"
            p.export_format = fmt
            if index:
                p.raster_export_format = fmt
            p.apply_export_mode_rules()
            p.mark_edited()
            self.tree.refresh(key)
            if key != self.active:
                self._commit_profile(key)
        self._selection_format()
        if self.active in keys:
            with QSignalBlocker(self.output_format):
                self.output_format.setCurrentIndex(index)
            self._show_mode()
            self._refresh()
            self._commit()
        self.schedule_recovery()

    def _slide(self, value):
        if not self._syncing:
            self.percent.setText(str(value))
            if not self.opacity.isSliderDown():
                self._commit()

    def _change(self, name, value, commit=True):
        if self._syncing or not self.profile or self.busy:
            return
        if name in self._original_numbers:
            shown, exact = self._original_numbers[name]
            if value == shown:
                value = exact
        setattr(self.profile, name, value)
        if name == "height_mm":
            self._scale_height()
        if name == "icc_mode":
            self._show_mode()
        self._refresh(edited=True)
        if commit:
            self._commit()

    def _show_number(self, control, name):
        value = getattr(self.profile, name)
        try:
            shown = format_panel_label(float(value)) if value.strip() else ""
        except (ValueError, OverflowError):
            shown = value
        control.setText(shown)
        self._original_numbers[name] = shown, value

    def _sync(self, edited=False):
        self._syncing = True
        try:
            p = self.profile
            self._render_widths()
            self.piece_editor.sync()
            self._original_numbers = {}
            for control, name in ((self.height_edit, "height_mm"), (self.overlap, "overlap_mm"),
                                  (self.bleed, "bleed_mm")):
                self._show_number(control, name)
            self.methods.buttons()[int(p.overlap_mode.strip().lower().startswith("left"))].setChecked(True)
            self.bleed_switch.setChecked(p.bleed_on)
            self.mark_toggle.setChecked(p.overlap_marks)
            self.percent.setText(p.overlap_mark_opacity)
            self.dpi.setText(p.dpi)
            self.color.setCurrentText(p.color_mode)
            self.icc.setCurrentText(p.icc_mode)
            self.icc_path.setText(p.icc_profile_path)
            self.intent.setCurrentText(p.rendering_intent)
            self.output_format.setCurrentIndex(format_index(p))
            self._selection_format()
            self._show_mode()
        finally:
            self._syncing = False
        self._refresh(edited=edited)

    def _show_mode(self):
        lossless = self.output_format.currentIndex() == 0
        self.raster.setVisible(not lossless)
        self.mode_note.setVisible(lossless)
        self.icc_mode_row.setVisible(not lossless)
        self.profile_row.setVisible(not lossless and self.icc.currentText() != "Off")
        self.intent_row.setVisible(not lossless and self.icc.currentText() == "Convert")

    def _refresh(self, edited=False, keep_message=False):
        p = self.profile
        if edited:
            p.mark_edited()
            self.tree.refresh(self.active)
            self.schedule_recovery()
        self.opacity_row.setVisible(p.overlap_marks)
        self.bleed_controls.setVisible(p.bleed_on)
        self.bleed_off.setVisible(not p.bleed_on)
        if not p.bleed_on:
            kept = f"{self.bleed.text() or 0} mm bleed and {self.overlap.text() or 'automatic'}"
            kept += " mm overlap" if self.overlap.text() else " overlap"
            self.bleed_off.setText(f"Panels print at their finished size. Turn it on to use {kept} again.")
        self.show_legend(p.bleed_on)
        self.mark_rule.setVisible(bool(p.cuts))
        self._valid = False
        self._feedback_warns = False
        self.check_issues()
        self._syncing = True
        try:
            if self.active in self.invalid_totals:
                raise ValueError("Enter a positive total width.")
            values = validate_profile(p, preview=True)
            options = export_options(PendingExportJob(self.active, Path(p.file_path), p.file_name,
                                                      p.source_page_index, values), Path("."))
            if options.overlap_marks:
                self.opacity.setValue(options.overlap_mark_opacity)
            self.canvas.set_layout(options)
            marks = mark_feedback(options, self.canvas)
            self.canvas.show_marks = not marks or bool(self.canvas._ticks)
            detail = f"{format_panel_label(self.canvas.page_w)} × {format_panel_label(self.canvas.page_h)} mm"
            extra = "   ·   Including bleed" if options.bleed_mm else ""
            if p.original_width_mm and p.original_height_mm:
                sx, sy, stretch = artwork_scale(options.widths_mm, options.height_mm, options.bleed_mm,
                                                *p.artwork_size_mm)
                extra += f"   ·   X {sx:.1%}   Y {sy:.1%}" if stretch else f"   ·   Scale {sx:.1%}"
                self.show_pictures(sx, sy)
            finished = f"{format_panel_label(sum(options.widths_mm))} × {format_panel_label(options.height_mm)} mm"
            cropped = "   ·   Cropped" if p.crop else ""
            self.dimensions.set_value(f"{finished} finished{cropped}", finished, tooltip=detail + extra)
            self._valid = True
            issues = self.live_issues()
            self._feedback = marks
            self._feedback_warns = any(issue.code == "marks" for issue in issues)
            if p.pending_panel_count is not None:
                self._feedback = "Apply the new panel count with Set or Enter."
                self._feedback_warns = True
            elif issues and not self._feedback_warns:
                self._feedback = f"{issues[0].title}   ·   See Warnings in the artboard settings"
                self._feedback_warns = True
            elif marks:
                pass
            elif options.overlap_marks:
                length = format_panel_label(mark_length_mm(options.bleed_mm))
                self._feedback = f"Overlap marks   ·   {length} mm at {options.overlap_mark_opacity}%"
            elif not p.bleed_on:
                self._feedback = "Bleed and overlap are off for this artwork."
                self._feedback_warns = True
        except (ValueError, OverflowError) as exc:
            self._feedback = str(exc)
            if "could not convert" in self._feedback:
                self._feedback = "Enter valid millimetre values for widths, height, bleed and overlap."
            self.dimensions.set_value("Showing last valid layout" if self.canvas.options else "Check dimensions")
        finally:
            self._syncing = False
        if not (keep_message and self._message_token.isActive()):
            self._restore_status()
        self._enable()

    def drafts_ready(self, keys=None, *, counts=False):
        if counts and not self.selection_settings.apply_typed():
            return False
        if (keys is None or self.active in keys) and not self.piece_editor.apply_fields():
            return False
        for key in self.profiles if keys is None else keys:
            p = self.profiles[key]
            if counts and p.pending_panel_count is not None:
                self.tree.select_key(key)
                self.pages.setCurrentIndex(0)
                self.count.setFocus()
                self.warn("Check panel count", f"{p.file_name} has an unapplied panel count. Use Set or Enter.")
                return False
            if key in self.invalid_totals:
                self.tree.select_key(key)
                self.pages.setCurrentIndex(0)
                self.total.setFocus()
                self.warn("Check dimensions", f"Enter a valid total width for {p.file_name}.")
                return False
        return True

    def _commit(self):
        if self._syncing or not self._valid or self.busy or not self.profile:
            return
        self._commit_profile(self.active)

    def _commit_profile(self, key):
        state = self.history[key]
        current = measurements(self.profiles[key])
        if current != state.committed:
            state.undo.append(state.committed)
            state.undo = state.undo[-60:]
            state.redo.clear()
            self.restored.clear()
            state.committed = current
            if key == self.active:
                for field in self.findChildren(Field):
                    field.settle()
                self._enable()

    def _history(self, direction):
        if self.busy:
            return
        if self._removal_next(direction):
            self._step_removal(direction)
            return
        if not self.profile:
            return
        state = self.history[self.active]
        source, target = (state.undo, state.redo) if direction < 0 else (state.redo, state.undo)
        if source:
            target.append(state.committed)
            state.committed = source.pop()
            self.invalid_totals.pop(self.active, None)
            crop = self.profile.crop
            for name, value in state.committed.items():
                setattr(self.profile, name, value)
            if crop != self.profile.crop:
                self.show_crop()
            self._sync(edited=True)
            self._batch_step(direction, state.committed)

    def reset(self):
        if not self.busy and self.profile and self.profile.reset_size_to_original():
            self.invalid_totals.pop(self.active, None)
            self._sync(edited=True)
            self._commit()

