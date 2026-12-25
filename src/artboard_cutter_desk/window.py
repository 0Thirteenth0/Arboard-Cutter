"""Artboard Cutter as it looks in Boothworks, in a window of its own."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSettings

from src.artboard_cutter_core.settings import default_app_data_dir
from src.artboard_cutter_core.source_state import source_stamp
from src.artboard_cutter_ui import style
from src.artboard_cutter_ui.controls import Count, Field
from src.artboard_cutter_ui.window import Studio

from . import look
from .bigcanvas import BigCanvas, Lists
from .canvas import DeskCanvas
from .numbers import LineSums
from .pictures import saved_size
from .widgets import Popup

COLORS = {
    "desk": look.CANVAS, "dot": look.BORDER, "panel": look.BAR, "field": look.FIELD, "border": look.EDGE, "text": look.TEXT,
    "sub": look.MUTED, "hover": look.HOVER, "accent": look.PAGES["artboard"], "selected": look.ON, "warning": look.WARNING,
    "ink": look.INK, "over": look.STRONG,
}
# What the first window's style sheet says without asking the theme: the font, and the bar above the canvas.
SAYS = {
    '"Segoe UI"': ", ".join(f'"{name}"' for name in look.FAMILIES), "#f6f8fd": look.TEXT, "#ced7e3": look.MUTED, "#303844": look.BUTTON,
    "#546171": look.EDGE, "#414d5d": look.HOVER, "#095fdc": look.ON, "#576271": look.EDGE, "#83caff": look.PAGES["artboard"],
}


class Desk(BigCanvas, Studio):
    # High Contrast stays as it was, for who needs it.
    palettes = {name: colors if name == "High Contrast" else COLORS for name, colors in style.PALETTES.items()}
    make_canvas = DeskCanvas
    make_drawer = Lists

    def __init__(self, settings=None):
        self.popup = None  # made for the first warning
        self._quiet = False
        self._job_verb = ""  # what is being done with a job, while job_busy
        super().__init__()
        self.furnish(settings or QSettings(str(default_app_data_dir() / "windows.ini"), QSettings.Format.IniFormat))
        LineSums(self, lambda field: field.unit.text() if hasattr(field, "unit") else "mm" if isinstance(field, (Field, Count)) else None)
        self.set_theme(self.theme)

    @staticmethod
    def make_sheet(colors):
        sheet = style.stylesheet(colors)
        for theirs, ours in SAYS.items():
            sheet = sheet.replace(theirs, ours)
        return sheet

    # Warnings

    def _status(self, text, warning=False, temporary=False):
        """What can't be done is also said in a popup."""
        super()._status(text, warning, temporary)
        self.show_message(text, warning)
        if warning and not self._quiet and not text.startswith("Cancelled"):
            self.popup = self.popup or Popup(self)
            self.popup.warn(text)
        elif self.popup and not self._quiet:
            self.popup.pass_by()

    def _quietly(self, action):
        self._quiet, before = True, self._quiet
        try:
            action()
        finally:
            self._quiet = before

    def _restore_status(self):
        self._quietly(super()._restore_status)  # how things are, not an answer to a click

    def warn(self, title, text):
        self._quietly(lambda: super(Desk, self).warn(title, text))  # it opens a window of its own

    # Artwork

    def _add_imports(self, results):
        """Pictures with very few dots per inch get the size they were saved with."""
        for path, _values, pages, error in results:
            size = None if error else saved_size(path)
            for p in pages or () if size else ():
                p.panel_widths, p.height_mm = (f"{v:.10g}" for v in size)
        super()._add_imports(results)

    def event(self, event):
        if event.type() == QEvent.Type.WindowActivate:
            self.look_again()
        return super().event(event)

    def look_again(self):
        """Show artwork as it is now when it was changed in another program."""
        if getattr(self, "stage", None) is None or self.busy or self._closing or self.profile is None:
            return
        shown, path = self.canvas.cache.lookup(self.active), Path(self.profile.file_path)
        try:
            if shown and path.is_file() and source_stamp(path) != shown[1].revision.partition("|")[0]:
                self.preview(self.active)
        except OSError:
            pass  # exporting says what is wrong with it

    # Guides belong to a job

    def _job_operation(self, fn, verb, path, **options):
        self._job_verb = verb
        super()._job_operation(fn, verb, path, **options)

    def _set_job_revision(self, revision, state=None):
        super()._set_job_revision(revision, state)
        if revision and self.stage and self.job_busy:
            (self.keep_guides if self._job_verb == "save" else self.find_guides)(revision.path)

    def replace_queue(self, profiles):
        if self.stage:
            self.guides.set_rows(())
        super().replace_queue(profiles)
