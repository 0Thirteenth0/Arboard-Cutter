"""Artboard Cutter's window on the big canvas. Its artwork fills the page, and everything else that it has floats over it.

Artboard Cutter makes its own window first. Its lists, fields and buttons then move from there to their places over the
canvas, or stay behind and are pressed from here, so that they keep doing what they do in Artboard Cutter.
"""

from __future__ import annotations

import json

from PySide6.QtCore import QMargins, QPointF, QRectF, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMenu, QVBoxLayout, QWidget

from src.artboard_cutter_core.version import UPDATE_MANIFEST_URL
from src.artboard_cutter_ui import cut_canvas
from src.artboard_cutter_ui.drawer import Drawer
from src.artboard_cutter_ui.workspace import bounds

from . import look, theme
from .floating import Pill, Quick, Row, Saying, Stage, Switch, flat, post, under
from .guides import ACROSS, UPRIGHT, Guides
from .keys import AllKeys, Keys
from .nearby import Nearby
from .windows import BOTTOM, LEFT, RIGHT, Floats

SECTION = "artboard"
GUIDES, JOBS = "artboard/guides", 100  # where guides are kept, and for how many jobs
LISTS = {"queue": "files", "proofs": "pieces", "log": "log"}  # what Artboard Cutter calls each list, and its window here
NAME = 240  # the widest that the name of the artwork gets, in pixels
KEYS = (("Click", "Choose"), ("Shift + click", "Choose more"), ("Drag", "Move"), ("Ctrl", "Without snapping"), ("F", "Look closer"), ("Tab", "Only the canvas"))
ALONE = (("Click", "Choose"), ("Drag", "Move around"), ("Scroll", "Zoom"), ("F", "Look closer"), ("Tab", "Only the canvas"))
BOARD_KEYS = (
    ("Ctrl + click", "Add one or take it out"), ("Ctrl+A", "Choose all"), ("Esc", "Choose nothing"), ("Arrows", "Move 1 mm, with Shift 10 mm"),
    ("Shift+C", "Crop"), ("Del", "Remove. The file stays"), ("F2", "Rename, in the file list"), ("Ctrl+Shift+A", "Arrange all artboards"),
)
VIEW_KEYS = (
    ("Scroll", "Zoom around the pointer"), ("Space + drag", "Move around, also with the wheel pressed"), ("Ctrl+0", "Show everything"), ("Ctrl+1", "Show this artwork"),
    ("F", "Show what is chosen"), ("Tab", "Only the canvas"), ("Drag from a ruler", "Make a guide. Drag it back to remove it"), ("Ctrl+R", "Rulers"), ("Ctrl+;", "Guides"),
    ("Ctrl+U", "Snapping"), ("Ctrl+G", "Panel and bleed lines"), ("Ctrl+I", "Settings"), ("Ctrl+J", "File list"),
)
FILE_KEYS = (
    ("Ctrl+O", "Add files"), ("Ctrl+L", "Open a job"), ("Ctrl+S", "Save the job"), ("Ctrl+Shift+S", "Save it as another one"), ("Ctrl+Enter", "Export what is chosen"),
    ("Alt+D", "Output folder"), ("Ctrl+Z", "Undo"), ("Ctrl+Y", "Redo"), ("F1", "Help"),
)
# What floats has a style of its own, also where it holds something of the first window.
STYLE = """
QFrame#rule { background: $EDGE; }
QPushButton { padding: 5px 10px; }
QPushButton#icon { background: transparent; border: 1px solid transparent; padding: 0; }
QPushButton#icon:hover { background: $HOVER; }
QPushButton#action { background: $PAGE; border-color: $PAGE; color: $INK; font-weight: 600; padding: 0 14px; }
QPushButton#action:hover { background: $PAGE_HOVER; border-color: $PAGE_HOVER; }
QPushButton#action:disabled { background: $BUTTON; border-color: $BORDER; color: $DIM; }
QLabel#summary, QLabel#sub { color: $MUTED; }
QTreeWidget, QFrame#float QPlainTextEdit { background: transparent; border: none; border-radius: 0; }
QTreeWidget::item { height: 28px; }
QComboBox::down-arrow, QComboBox::down-arrow:disabled { image: none; }
QProgressBar { max-height: 4px; background: $FIELD; border: none; border-radius: 2px; }
QProgressBar::chunk { background: $PAGE; border-radius: 2px; }
"""


def styled(*widgets):
    """Inside the page they would take Artboard Cutter's own style."""
    sheet = theme.style(SECTION) + theme.colored(STYLE, look.PAGES[SECTION])
    for widget in widgets:
        widget.setStyleSheet(sheet)


class Lists(Drawer):
    """Artboard Cutter's drawer below the canvas. Here each of its lists has a window of its own."""

    def _fit(self):
        if getattr(self.studio, "stage", None):
            self.studio.name_lists()

    def show_panel(self, panel, auto=False):
        if auto or getattr(self.studio, "stage", None) is None:
            return  # a list opens only when the person asks for it
        for key, name in LISTS.items():
            if key == panel:
                self.studio.windows.show(name)
            elif panel != "queue" and key != "queue" and self.studio.windows.shown(name):
                self.studio.windows.show(name, False)  # both are at the bottom

    def toggle(self, panel):
        name = LISTS[panel]
        if self.studio.windows.shown(name):
            self.studio.windows.show(name, False)
        else:
            self.show_panel(panel)

    def _commands(self):
        menu = QMenu(self.studio)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction("Put the highlighted rows in the export", lambda: self.tree.check(self.tree.selected_keys(), True))
        menu.addAction("Leave the highlighted rows out", lambda: self.tree.check(self.tree.selected_keys(), False))
        menu.addSeparator()
        self.studio.add_list_commands(menu)
        under(menu, self.more)


class BigCanvas:
    """Comes before Artboard Cutter's window in the page. Call `furnish` once that is made."""

    stage = None

    def furnish(self, settings):
        self.page_settings = settings
        # What stays behind in Artboard Cutter's own layout is still told what to show, so keep it, but out of sight.
        self._behind = self.takeCentralWidget()
        self._behind.setParent(self)
        self._behind.hide()
        stage = Stage(self.canvas)
        stage.setObjectName("canvas")
        self.setCentralWidget(stage)
        self.canvas.show()
        self.guides = Guides(self.canvas, self._on_screen, self._place_at, self._zero, up=False, free=self._guide_free)
        self.guides.lower()  # below the settings
        self.guides.rulers = self.page_settings.value("artboard/rulers", True, bool)
        self.canvas.lines = self.guides
        stage.inset = self.guides.inset
        self.windows = Floats(stage, self.page_settings, SECTION)
        self.windows.add("files", "Files", self._files(), LEFT, (400, 420), on=False)
        self.windows.add("pieces", "Print pieces", self.drawer.proofs, BOTTOM, (700, 190), on=False)
        self.windows.add("log", "Activity log", self._log(), BOTTOM, (700, 220), on=False)
        self.windows.add("output", "Output folder", self._output(), RIGHT, (380, 0), on=False)
        self._bars(stage)
        styled(*self.windows.windows.values(), stage.left, stage.right, stage.low_left, stage.low_right, stage.tools, stage.saying, stage.keys, self.nearby)
        self.stage = stage

        self.canvas.moved.connect(self.nearby.look)
        self.canvas.cutsChanged.connect(self._piece_met)
        self.guides.said.connect(self.line.setText)
        self.guides.changed.connect(self._guides_changed)
        self.guides.turned.connect(self._rulers_turned)
        stage.resized.connect(self._make_room)
        for signal in (self.windows.changed, self.windows.moved):
            signal.connect(self._make_room)
        self.windows.changed.connect(self._windows_moved)
        for keys, action in (
            ("?", self.all_keys), ("Ctrl+R", lambda: self.guides.turn(rulers=not self.guides.rulers)), ("Ctrl+;", lambda: self.guides.turn(shown=not self.guides.shown)),
            ("Ctrl+U", self.snap_button.click),
        ):
            QShortcut(QKeySequence(keys), self, activated=action)
        self._windows_moved()
        self._enable()

    # Windows

    def _files(self):
        lists = self.drawer
        body = QWidget()
        body.setObjectName("clear")
        box = QVBoxLayout(body)
        box.setContentsMargins(8, 2, 8, 8)
        row = QHBoxLayout()
        row.setSpacing(5)
        for button in (lists.all_button, lists.none_button, lists.remove, lists.more):
            button.setFixedHeight(30)
            row.addWidget(button)
            button.show()
        lists.all_button.setText("All")
        row.addStretch()
        box.addLayout(row)
        box.addWidget(self.tree, 1)
        self.tree.show()
        return body

    def _log(self):
        body = QWidget()
        body.setObjectName("clear")
        box = QVBoxLayout(body)
        box.setContentsMargins(8, 0, 8, 8)
        box.addWidget(self.drawer.log, 1)
        self.drawer.log.show()
        box.addWidget(self.drawer.open_logs, 0, Qt.AlignmentFlag.AlignLeft)
        self.drawer.open_logs.show()
        return body

    def _output(self):
        body = QWidget()
        body.setObjectName("clear")
        box = QVBoxLayout(body)
        box.setContentsMargins(14, 2, 14, 12)
        self.folder.setObjectName("field")
        self.folder.setFixedHeight(32)
        box.addWidget(self.folder)
        row = QHBoxLayout()
        self.browse.setObjectName("outline")
        self.browse.setText(" Choose…")
        self.view_folder.setObjectName("outline")
        self.view_folder.setText(" Show files")
        for button in (self.browse, self.view_folder):
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.setFixedHeight(32)
            row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        box.addWidget(self.summary)
        return body

    # Bars

    def _bars(self, stage):
        self.undo_button = flat("", "Undo (Ctrl+Z)", self.undo.click, "arrow-u-up-left")
        self.redo_button = flat("", "Redo (Ctrl+Y)", self.redo.click, "arrow-u-up-right")
        self.add_button = flat("Add files", "Add artwork, or open a job (Ctrl+O)", self.open_file, "plus")
        self.more_button = flat("Menu", "Everything Artboard Cutter can do", self._menu, "list-bullets")
        self.save_flat = flat("Save job", "Save the job (Ctrl+S)", self.save_job_dialog, "floppy-disk")
        self.output_button = flat("", "Output folder (Alt+D)", lambda: self.windows.show("output", self.output_button.isChecked()), "folder-simple", True)
        self.mode.setFixedHeight(34)
        self.run.setFixedHeight(34)
        self.run.setMinimumWidth(0)

        self.files_button = flat("Files", "", lambda: self.drawer.toggle("queue"), "files", True)
        self.pieces_button = flat("Pieces", "The sheets as they are printed, with bleed and overlap", lambda: self.drawer.toggle("proofs"), "columns", True)
        self.settings_button = flat("Settings", "Settings of what is chosen (Ctrl+I)", self.toggle_inspector.click, "sliders-horizontal", True)
        self.toggle_inspector.toggled.connect(self.settings_button.setChecked)
        self.fit_all_button = flat("Fit all", "Show everything (Ctrl+0)", self.canvas.fit_view)

        self.crop_quick = Quick("Crop", "Print only a part of this artwork (Shift+C)", "crop", self.crop_artboard)
        self.size_quick = Quick("Batch size", "One size, bleed, overlap and marks for the chosen artboards, or for all of them", "resize", self.batch_size)
        self.switches = [
            Switch(name, tip, sign, old.click, old.isChecked()) for name, tip, sign, old in (
                ("Snapping", "Artboards catch on each other and on guides (Ctrl+U). Hold Ctrl to leave it out once", "magnet-straight", self.snap_button),
                ("Panel lines", "Where the panels are cut, with the overlap in blue and the bleed inside the dashed line (Ctrl+G)", "square-split-horizontal", self.show_guides),
                ("Dots", "A grid of dots behind the artboards", "dots-nine", self.grid_button),
                ("Map", "A small map of all artboards. Click in it to go there", "map-trifold", self.map_button),
            )
        ]
        for switch, old in zip(self.switches, (self.snap_button, self.show_guides, self.grid_button, self.map_button)):
            old.toggled.connect(switch.setChecked)
        row = Row(self.crop_quick, self.size_quick, post(), *self.switches)
        row.watch([self.crop_quick, self.size_quick, *self.switches])

        self.progress.setFixedWidth(140)
        saying = Saying(self, "", set(), self.progress)
        self.line = saying.line  # `message` opens a window in Artboard Cutter
        self.keys = Keys(self.page_settings)
        self.keys.asked.connect(self.all_keys)
        self.keys.show_keys(ALONE)
        stage.furnish(
            Pill(self.undo_button, self.redo_button, self.add_button, self.more_button),
            Pill(self.retry_button, self.save_flat, self.output_button, self.mode, self.run, spare=(self.save_flat,)),
            Pill(self.files_button, self.navigation, self.pieces_button), Pill(self.settings_button, self.fit_all_button), row, saying, self.keys,
        )
        self.quick = {
            "closer": Quick("Look closer", "Show what is chosen as large as it fits (F)", "corners-out", lambda: self.canvas.focus_artboard(animate=True, selection=True)),
            "remove": Quick("Remove", "Take it out of this job. The file stays (Del)", "trash", lambda: self.remove_artboards(self.canvas.selected_boards)),
        }
        self.nearby = Nearby(stage, self.canvas, list(self.quick.values()), self._chosen_box, self._windows_there)

    def _windows_there(self):
        return [*self.windows.windows.values(), self.inspector, self.selection_settings]

    def chosen(self):
        return [key for key in self.profiles if key in self.canvas.selected_boards]

    def _chosen_box(self):
        canvas = self.canvas
        if not self.chosen() or self.busy or self.focus_mode or canvas.editing_gesture:
            return None
        if canvas.scene.multi:
            keys = [key for key in self.chosen() if key in canvas.scene.rects]
            box = canvas.scene.on_screen(canvas, bounds(canvas.scene.rects[key] for key in keys)) if keys else QRectF()
        else:
            box = canvas.page_rect()
        return None if box.isEmpty() else box.toAlignedRect()

    def _make_room(self):
        """Tell the canvas what the bars and the windows cover."""
        if self.stage is None:
            return
        left, right, low = self.windows.covered()
        top, bottom = self.stage.covered()
        inset = self.stage.inset()
        if self.focus_mode:
            left = right = low = bottom = 0
            top = inset
        if self.stage.width() - left - right < self.stage.width() * 0.35:
            left = right = 0
        if self.stage.height() - top - bottom - low < self.stage.height() * 0.35:
            low = 0
        self.canvas.set_covered(QMargins(inset + left, top, right, bottom + low))
        for settings in (self.inspector, self.selection_settings):
            if not settings.isHidden():
                settings.place(keep=True)
        self.nearby.look()

    def _windows_moved(self):
        for name, button in (("files", self.files_button), ("pieces", self.pieces_button), ("output", self.output_button)):
            button.setChecked(self.windows.shown(name))

    def _arrange(self):
        self.stage.arrange()
        self.windows.place()
        self._make_room()

    # What is on show

    def _enable(self):
        super()._enable()
        if self.stage is None:
            return
        multi, loaded = self.canvas.scene.multi, self.profile is not None
        for new, old in ((self.undo_button, self.undo), (self.redo_button, self.redo), (self.add_button, self.open_button), (self.save_flat, self.save_button),
                         (self.settings_button, self.toggle_inspector), (self.crop_quick, self.crop_button), (self.size_quick, self.size_button)):
            new.setEnabled(old.isEnabled())
        self.size_quick.setVisible(len(self.profiles) > 1)
        for switch in self.switches:
            switch.setEnabled(loaded or multi)
        self.fit_all_button.setText("Fit all" if multi else "Fit")
        self.fit_all_button.setEnabled(loaded or multi)
        self.quick["remove"].setEnabled(not self.busy)
        self.guides.set_on(bool(self.canvas.scene.boards) or multi)
        self.keys.show_keys(KEYS if multi else ALONE)
        self.name_lists()
        self.nearby.look()

    def _title(self):
        super()._title()
        if self.stage:
            self.name_lists()

    def _sync(self, *args, **options):
        super()._sync(*args, **options)
        if self.stage:
            self.name_lists()

    def name_lists(self):
        """Say on the buttons at the bottom which artwork is open, and how much there is."""
        count, p = len(self.profiles), self.profile
        if p is None:
            text = "No artwork yet"
        else:
            text = self.files_button.fontMetrics().elidedText(p.file_name, Qt.TextElideMode.ElideMiddle, NAME)
            text += f"  ({list(self.profiles).index(self.active) + 1} of {count})" if count > 1 and self.active in self.profiles else ""
        size = getattr(self.dimensions, "full_text", "")
        self.files_button.setText(text)
        self.files_button.setToolTip("\n".join(filter(None, (p.file_name if p else "", size, "Show the list of all files (Ctrl+J)"))))
        self.windows.windows["files"].title.setText(f"Files, {len(self.tree.checked)} of {count} in the export" if count else "Files")
        sheets = len(self.drawer.proofs.names)
        self.pieces_button.setText(f"Pieces  {sheets}" if sheets else "Pieces")
        self.pieces_button.setEnabled(bool(sheets) or self.windows.shown("pieces"))
        # Something may have been shown, hidden or renamed in any of the bars.
        self.stage.arrange()

    def show_message(self, text, warning):
        """Say what Artboard Cutter says, but not how things are all the time."""
        if self.stage:
            self.line.setText("" if self._quiet and (not warning or self._valid or self.profile is None) else text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.stage:
            self.stage.arrange()

    def _focus_mode(self):
        before = self.focus_mode
        super()._focus_mode()
        if self.stage and self.focus_mode != before:
            stage, alone = self.stage, self.focus_mode
            for part in (stage.left, stage.right, stage.low_left, stage.low_right, stage.tools):
                part.setVisible(not alone)
            self.line.setText("")
            self.keys.setMaximumWidth(0 if alone else 16777215)
            for name in self.windows.windows:
                self.windows.want(name, not alone)
            self._arrange()

    def edit_folder(self):
        if not self.busy:
            if self.focus_mode:
                self._focus_mode()
            self.windows.show("output")
            super().edit_folder()

    # Rulers and guides. A guide is kept where it is among the artboards, and theirs is counted from the middle of all.

    def _on_screen(self, x, y):
        canvas = self.canvas
        return canvas._center() + canvas.pan + (QPointF(x, y) - canvas.scene.shift) * canvas.scale

    def _place_at(self, point):
        canvas = self.canvas
        place = (QPointF(point) - canvas._center() - canvas.pan) / canvas.scale + canvas.scene.shift
        return place.x(), place.y()

    def _zero(self):
        """The rulers count from the top left corner of the artwork that is open, without its bleed."""
        scene = self.canvas.scene
        if self.active in scene.boards and self.active in scene.corners:
            bleed = scene.boards[self.active].bleed
            corner = scene.rects[self.active].topLeft() if self.active in scene.rects else scene.corners[self.active]
            corner = corner + scene.shift + QPointF(bleed, bleed)
        else:
            corner = scene.shift
        return corner.x(), corner.y()

    def _guide_free(self, point):
        """Not where the canvas has something of its own to drag."""
        canvas = self.canvas
        if canvas.hand or canvas._pan_origin or canvas.editing_gesture or canvas.map.frame(canvas).contains(point) or canvas._hit(point) is not None:
            return False
        hit = cut_canvas.hit_test(canvas, point) if canvas.options and canvas.options.cuts else None
        return hit is None or hit[1] in ("draw", "move")

    def _piece_met(self, cuts, index):
        """Show the guides that a side of a dragged piece lies on."""
        canvas = self.canvas
        if canvas.cut_drag is None or not (piece := cuts.screen or cuts.pieces[index]):
            return
        across, down = canvas.guides_on_artwork()
        zero = self._zero()
        self.guides.met = [
            (axis, zero[n] + place) for n, (axis, places, sides) in enumerate(((UPRIGHT, across, (piece.x, piece.right)), (ACROSS, down, (piece.y, piece.bottom))))
            for place in places if any(abs(place - side) < 1e-6 for side in sides)
        ]
        self.guides.update()

    def _rulers_turned(self):
        self.page_settings.setValue("artboard/rulers", self.guides.rulers)
        self._arrange()

    def _first_corner(self):
        scene = self.canvas.scene
        corner = next((scene.corners[key] for key in self.profiles if key in scene.corners), None)
        return corner + scene.shift if corner is not None else None

    def _guides_changed(self):
        if self.job_revision:
            self.keep_guides(self.job_revision.path)

    def _kept_guides(self):
        """{job file: its guides}, the ones saved last at the end."""
        try:
            kept = json.loads(self.page_settings.value(GUIDES, "") or "{}")
        except ValueError:
            return {}
        return kept if isinstance(kept, dict) else {}

    def keep_guides(self, path):
        """Remember the guides of a job on this computer, counted from its first artboard."""
        corner = self._first_corner()
        if corner is None:
            return
        rows = [[axis, round(place - (corner.x() if axis == UPRIGHT else corner.y()), 3)] for axis, place in self.guides.rows]
        kept = self._kept_guides()
        kept.pop(str(path), None)
        if rows:
            kept[str(path)] = rows
        self.page_settings.setValue(GUIDES, json.dumps(dict(list(kept.items())[-JOBS:])))

    def find_guides(self, path):
        corner, found = self._first_corner(), []
        if corner is not None:
            try:
                found = [(axis, float(place) + (corner.x() if axis == UPRIGHT else corner.y())) for axis, place in self._kept_guides().get(str(path), ()) if axis in (UPRIGHT, ACROSS)]
            except (ValueError, TypeError):
                found = []
        self.guides.set_rows(found)

    # Menus and keys

    def add_list_commands(self, menu):
        idle = not self.busy
        for text, action, on in (
            ("Rename…\tF2", lambda: self.rename(self.active), self.active), ("Get Illustrator names", self.fetch_names, self.profiles),
            ("Remove the highlighted rows\tDel", self.remove_selected, self.tree.selected_keys()), ("Remove everything…", self.clear, self.profiles or self.pending),
        ):
            menu.addAction(text, action).setEnabled(bool(idle and on))

    def _menu(self):
        under(self._menus(), self.more_button)

    def _menus(self):
        menu, idle = QMenu(self), not self.busy
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        file, edit, view = (menu.addMenu(name) for name in ("&File", "&Edit", "&View"))

        def add(to, text, action, on=True, checked=None):
            made = to.addAction(text, lambda: action())
            made.setEnabled(bool(on))
            if checked is not None:
                made.setCheckable(True)
                made.setChecked(checked)

        add(file, "Add files…\tCtrl+O", self.open_file, idle)
        add(file, "Open job…\tCtrl+L", self.load_job_dialog, idle)
        add(file, "Save job\tCtrl+S", self.save_job_dialog, self.save_button.isEnabled())
        add(file, "Save job as…\tCtrl+Shift+S", self.save_job_as, self.save_button.isEnabled())
        file.addSeparator()
        add(file, "Export what is chosen\tCtrl+Enter", self.export, self.run.isEnabled() and idle)
        add(file, "Export what failed or was stopped", self.retry, idle and self.tree.retryable)
        add(file, "Output folder\tAlt+D", self.edit_folder, idle)
        add(file, "Show the exported files", self.reveal, self.directory)
        file.addSeparator()
        add(file, "Open the Harbor sample", self.sample_button.click, idle)

        add(edit, "Undo\tCtrl+Z", self.undo.click, self.undo.isEnabled())
        add(edit, "Redo\tCtrl+Y", self.redo.click, self.redo.isEnabled())
        edit.addSeparator()
        add(edit, "Choose all\tCtrl+A", self.select_all_boards, idle and self.profiles)
        add(edit, "Choose nothing\tEsc", lambda: self.select_artboard(False), self.canvas.selected_boards)
        edit.addSeparator()
        add(edit, "Crop…\tShift+C", self.crop_artboard, self.crop_button.isEnabled())
        add(edit, "Batch size…", self.batch_size, self.size_button.isEnabled() and len(self.profiles) > 1)
        add(edit, "Arrange all artboards\tCtrl+Shift+A", self.canvas.arrange, idle and self.canvas.scene.multi)
        edit.addSeparator()
        self.add_list_commands(edit)

        add(view, "Fit all\tCtrl+0", self.canvas.fit_view)
        add(view, "Fit this artwork\tCtrl+1", self.canvas.focus_artboard, self.profile)
        add(view, "Only the canvas\tTab", self._focus_mode, self.profile)
        view.addSeparator()
        for text, old in (("Snapping\tCtrl+U", self.snap_button), ("Panel and bleed lines\tCtrl+G", self.show_guides), ("Dots", self.grid_button), ("Map", self.map_button)):
            add(view, text, old.click, old.isEnabled(), old.isChecked())
        view.addSeparator()
        add(view, "Rulers\tCtrl+R", lambda: self.guides.turn(rulers=not self.guides.rulers), checked=self.guides.rulers)
        add(view, "Guides\tCtrl+;", lambda: self.guides.turn(shown=not self.guides.shown), checked=self.guides.shown)
        add(view, "Clear guides", self.guides.clear, self.guides.rows)
        view.addSeparator()
        for key, text in (("queue", "Files\tCtrl+J"), ("proofs", "Print pieces"), ("log", "Activity log")):
            add(view, text, lambda key=key: self.drawer.toggle(key), checked=self.windows.shown(LISTS[key]))
        add(view, "Settings\tCtrl+I", self.toggle_inspector.click, self.toggle_inspector.isEnabled(), self.toggle_inspector.isChecked())
        add(view, "Put the windows back", self._windows_back)
        view.addSeparator()
        colors = view.addMenu("Appearance")
        for name, says in (("Dark Pro", "Dark"), ("High Contrast", "High contrast")):
            add(colors, says, lambda name=name: self.set_theme(name), checked=(self.theme == "High Contrast") == (name == "High Contrast"))
        add(view, "Trackpad momentum", lambda: setattr(self.canvas, "glide", not self.canvas.glide), checked=self.canvas.glide)
        add(view, "Glow effects", lambda: self.set_glow_effects(not self.canvas.effects.on), checked=self.canvas.effects.on)
        add(view, "Keys at the top", lambda: self.keys.turn(not self.keys.on), checked=self.keys.on)
        menu.addSeparator()
        add(menu, "All keys…\t?", self.all_keys)
        add(menu, "Help\tF1", self.help)
        if UPDATE_MANIFEST_URL:
            add(menu, "Check for updates", self.check_updates)
        add(menu, "About Artboard Cutter", self.about)
        return menu

    def _windows_back(self):
        self.windows.reset()
        for settings in (self.inspector, self.selection_settings):
            settings.automatic()

    def message(self, title, text, **options):
        return super().message(title, text.replace("The bottom format picker", "The format at the top right"), **options)  # in its help

    def all_keys(self):
        keys = AllKeys("Artboard Cutter", [("On the canvas", KEYS[:4]), ("With what is chosen", BOARD_KEYS), ("View", VIEW_KEYS), ("File and edit", FILE_KEYS)], self)
        styled(keys)
        keys.show()
