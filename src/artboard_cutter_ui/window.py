"""The production PySide6 desktop. The canvas, queue and editor share one active row."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QDesktopServices, QIcon, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from src.artboard_cutter_core.settings import default_log_dir, default_output_dir
from src.artboard_cutter_core.studio_window import window_placement
from src.artboard_cutter_core.themes import normalize_theme_name
from src.artboard_cutter_core.updates import check_for_update
from src.artboard_cutter_core.version import APP_VERSION, UPDATE_MANIFEST_URL

from .backend import SAMPLE_PATH
from .canvas import Canvas
from .controls import Elided, FolderEdit, box, label, line, row
from .cropping import CropActions
from .drawer import Drawer
from .editor import Editor
from .floating import FloatingInspector
from .issues import IssueActions
from .library import ArtworkActions
from .printing import PrintActions
from .selection import SelectionInspector
from .session import RECOVER, JobActions
from .sizing import SizeActions
from .style import PALETTES, icon, stylesheet
from .workers import Workers


class Studio(Editor, ArtworkActions, SizeActions, CropActions, IssueActions, PrintActions, JobActions, QMainWindow):
    # The window in artboard_cutter_desk has its own.
    palettes = PALETTES
    make_canvas = Canvas
    make_drawer = Drawer
    make_sheet = staticmethod(stylesheet)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Artboard Cutter")
        self.setWindowIcon(QIcon(str(SAMPLE_PATH.parents[2] / "assets/artboard_cutter.ico")))
        self.setAcceptDrops(True)
        self._icons = []
        self._syncing = True
        self._closing = self._keep_snapshot = self._closed = False
        self._asking_close = False
        self._valid = False
        self.focus_mode = False
        self._return_inspector = None
        self._feedback = ""
        self.chains = []  # the buttons that keep proportions, on both settings windows
        self._feedback_warns = False
        self.pending = set()
        self.workers = Workers(self)
        self.workers.event.connect(self._worker_event, Qt.ConnectionType.QueuedConnection)
        self.workers.idle.connect(self._idle)
        self.setup_session()
        self.keep_shape = self.session.settings.keep_shape
        self.setup_printing()
        self._message_token = QTimer(self, singleShot=True)
        self._message_token.timeout.connect(self._restore_status)
        self.theme = normalize_theme_name(self.session.settings.theme)
        self.colors = self.palettes[self.theme]
        self.canvas = self.make_canvas()
        self.setFocusProxy(self.canvas)  # so that the keys of the tools work as soon as the page is shown
        self.canvas.effects.on = self.session.settings.glow_effects
        self.canvas.selectionRequested.connect(self.select_artboard)
        self.canvas.restoreRequested.connect(self._restore_selection)
        self.canvas.widthsChanged.connect(self._drag_widths)
        self.canvas.gestureStarted.connect(self._remember_layout)
        self.canvas.gestureCancelled.connect(self._restore_layout)
        self.canvas.gestureEnded.connect(self._commit)
        root = box(vertical=True, spacing=0)
        self.setCentralWidget(root)
        self.header = self._header()
        self.preview_area = self._workspace()
        # The drawer shows and hides the preview. Without a parent, that opens it as a window of its own,
        # which Windows may paint before the canvas has its colors.
        self.left = box("workspace", vertical=True, spacing=0)
        self.left.layout().addWidget(self.preview_area, 1)
        self.drawer = self.make_drawer(self)
        self.tree = self.drawer.tree
        self.setup_library()
        self.setup_issues()
        self.setup_sizing()
        self.setup_cropping()
        self.left.layout().addWidget(line())
        self.left.layout().addWidget(self.drawer)
        self.settings_position = None  # where the user dragged the floating settings
        self.inspector = FloatingInspector(self, self._inspector())
        self.selection_settings = SelectionInspector(self)
        self.body = self.left
        self.footer = self._footer()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        for item in (self.header, line(), self.body, line(), self.progress, self.footer):
            root.layout().addWidget(item, int(item is self.body))
        self.set_theme(self.theme)
        self._syncing = False
        self.set_directory(Path(self.session.settings.last_output_dir or default_output_dir()))
        self._clear_active()
        self._enable()
        self._restore_geometry()
        for shortcut, action in [
            ("Ctrl+O", self.open_file), ("Ctrl+S", self.save_job_dialog), ("Ctrl+L", self.load_job_dialog),
            ("Shift+S", self.save_job_dialog), ("Ctrl+Shift+S", self.save_job_as),
            ("Ctrl+E", self.export), ("Ctrl+Return", self.export), ("Ctrl+Enter", self.export),
            ("Ctrl+0", self.canvas.fit), ("Ctrl+J", self._toggle_queue),
            ("Ctrl+A", self.select_all_boards),
            ("Ctrl+1", self.canvas.focus_artboard), ("Ctrl+Shift+A", self.canvas.arrange),
            ("Alt+D", self.edit_folder), ("Shift+C", self.crop_artboard),
            ("Ctrl++", lambda: self.canvas.zoom_by(1.2)), ("Ctrl+-", lambda: self.canvas.zoom_by(1/1.2)),
            ("Ctrl+G", self.show_guides.click), ("Ctrl+Z", self.undo.click),
            ("Ctrl+Y", self.redo.click), ("F1", self.help), ("Ctrl+I", self.toggle_inspector.click),
        ]:
            QShortcut(shortcut, self, activated=action)
        # Text boxes keep the key for themselves. Holding it down must not empty the job.
        QShortcut("Delete", self, activated=self.delete_selected).setAutoRepeat(False)

    @property
    def busy(self):
        return self._exporting or self.job_busy or self._closing

    @Slot(object)
    def _worker_event(self, event):
        self.worker_event(event)

    def _restore_geometry(self):
        areas = []
        for screen in QApplication.screens():
            rect = screen.availableGeometry()
            areas.append((rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height()))
        saved = self.session.settings.window_geometry or "1340x872"
        minimum, placement = window_placement(saved, areas, 1, minimum_size=(720, 450))
        size, x, y = placement.split("+")
        w, h = map(int, size.split("x"))
        self.setMinimumSize(*minimum)
        self.resize(w, h)
        self._normal_position = QPoint(int(x), int(y))
        self.move(self._normal_position)

    def moveEvent(self, event):
        super().moveEvent(event)
        if not (self.isMinimized() or self.isMaximized() or self.isFullScreen()):
            self._normal_position = self.pos()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width, height = event.size().width(), event.size().height()
        self.drawer.short = height < 605
        self.drawer._fit()
        self.brand.setVisible(width > 834)
        compact = width < 900
        if self.zoom.parentWidget() is not (self.lower if compact else self.top):
            if compact:
                self.lower.layout().addWidget(self.zoom)
            else:
                self.top.layout().insertWidget(self.top.layout().count() - 1, self.zoom)
            self.zoom.show()
        self.legend.setVisible(not compact)
        self.selection_hint.setVisible(not self.canvas.inspector_open and width >= 970)
        self.doc_icon.setVisible(width >= 870)
        self.show_guides.setText("" if compact else " Guides")
        self.size_button.setText("" if compact else " Batch size")
        self.crop_button.setText("" if compact else " Crop")
        self.mode.setFixedWidth(144 if width < 970 else 185)
        self.exit_focus.move(max(0, width - 158), 10)
        self.summary.setVisible(width >= 1080 and bool(self.tree.checked) and not self._exporting)

    def button(self, text, tip, action, glyph=None, kind=""):
        item = QPushButton(text)
        item.setFixedHeight(32)
        item.setObjectName(kind or ("icon" if not text else ""))
        item.setCursor(Qt.CursorShape.PointingHandCursor)
        item.setAccessibleName(text or tip)
        item.setToolTip(tip)
        if not text:
            item.setFixedWidth(32)
        item.clicked.connect(lambda: action())
        if glyph:
            item.setIconSize(QSize(17, 17))
            self._icons.append((item, glyph))
        return item

    def set_glow_effects(self, on):
        self.canvas.effects.set_on(on)
        self.persist()

    def set_theme(self, name):
        name = normalize_theme_name(name)
        self.theme = name
        c = self.colors = self.palettes[name]
        self.setStyleSheet(self.make_sheet(c))
        self.canvas.set_colors(c)
        for item, glyph in self._icons:
            color = c["text"] if item.text() else c["sub"]
            if self.top.isAncestorOf(item) or self.lower.isAncestorOf(item):
                color = "#f5f8ff"
            elif item.objectName() in ("link", "add"):
                color = c["accent"]
            elif item.objectName() == "action":
                color = c["ink"]
            item.setIcon(icon(glyph, color))
        self.doc_icon.setPixmap(icon("file", "#f5f8ff").pixmap(19))
        self.drawer.proofs.viewport().update()
        self.mark_toggle.update()
        self.inspector.update_icon()
        self.selection_settings.update_icon()
        self.show_shape()
        self.drawer._fit()

    def _header(self):
        bar = box("bar", margins=(20, 0, 18, 0), spacing=10)
        bar.setFixedHeight(56)
        logo = label("")
        logo.setPixmap(self.windowIcon().pixmap(29))
        self.open_button = self.button(" Add files", "Add artwork   Ctrl+O", self.open_file, "plus", "add")
        self.open_button.setFixedHeight(35)
        self.load_button = self.button(" Load job", "Open a saved job   Ctrl+L", self.load_job_dialog, "file")
        self.save_button = self.button(" Save job", "Save job   Shift+S or Ctrl+S\nSave As   Ctrl+Shift+S",
                                       self.save_job_dialog, "save")
        self.brand = label("Artboard Cutter", "brand")
        self.undo = self.button("", "Undo   Ctrl+Z", lambda: self._history(-1), "undo")
        self.redo = self.button("", "Redo   Ctrl+Y", lambda: self._history(1), "redo")
        self.menu_button = self.button("", "Appearance and shortcuts", self._menu, "settings")
        divider = line(True)
        divider.setFixedHeight(22)
        for child in (logo, self.brand, divider, self.undo, self.redo, None,
                      self.load_button, self.save_button, self.open_button, self.menu_button):
            if child is None:
                bar.layout().addStretch()
            else:
                bar.layout().addWidget(child)
        return bar

    def _menu(self):
        menu = QMenu(self)
        themes = menu.addMenu("Appearance")
        for name in self.palettes:
            action = themes.addAction(name)
            action.setCheckable(True)
            action.setChecked(self.theme == name)
            action.triggered.connect(lambda checked=False, key=name: self.set_theme(key))
        menu.addAction("Save As…    Ctrl+Shift+S", self.save_job_as).setEnabled(
            not self.busy and bool(self.profiles or self.pending))
        menu.addAction("Retry / Resume", self.retry).setEnabled(not self.busy)
        menu.addAction("Auto-arrange artboards    Ctrl+Shift+A", self.canvas.arrange).setEnabled(
            not self.busy and self.canvas.scene.multi)
        glide = menu.addAction("Trackpad momentum")
        glide.setCheckable(True)
        glide.setChecked(self.canvas.glide)
        glide.toggled.connect(lambda on: setattr(self.canvas, "glide", on))
        effects = menu.addAction("Glow effects")
        effects.setCheckable(True)
        effects.setChecked(self.canvas.effects.on)
        effects.toggled.connect(self.set_glow_effects)
        menu.addAction("Open logs folder", self.open_logs)
        menu.addSeparator()
        menu.addAction("Open Harbor sample", lambda: self.add_files([SAMPLE_PATH], sample=True)).setEnabled(not self.busy)
        menu.addAction("Controls and shortcuts    F1", self.help)
        if UPDATE_MANIFEST_URL:
            menu.addAction("Check for updates", self.check_updates)
        menu.addAction("About Artboard Cutter", self.about)
        button = self.menu_button
        anchor = button.mapToGlobal(button.rect().bottomRight())
        menu.exec(anchor - QPoint(menu.sizeHint().width(), 0))
        menu.deleteLater()

    def help(self):
        self.message("Controls and shortcuts",
            "Click an artboard to select it for export and open Layout and Output. "
            "Blue outlines show what will export. Click empty canvas or press Esc to clear the selection. "
            "Drag from empty canvas to select every artboard the box touches. "
            "Shift-click to add an artboard. Shift-drag a box to add to the selection, also from artwork. "
            "Ctrl-click toggles one artboard. Ctrl+A selects all artboards after imports finish. "
            "The bottom format picker changes all selected artboards. Mixed formats keeps each choice. "
            "While several are selected, the floating settings change size, bleed, overlap and overlap marks of all of them. "
            "Varies means that they differ. "
            "The chain between width and height keeps the shape: type one side and the other follows. "
            "A blue glow around an artboard means that it is still to be exported, a green one that it was exported. "
            "Yellow is a warning and red a serious problem. "
            "The Warnings tab says what it is, and Dismiss removes what doesn't matter. "
            "Batch size sets one finished size, bleed, overlap and overlap marks for the selected artboards, or for all of them. "
            "Right-click artwork to crop it. The original file stays whole, and the crop can be changed or removed. "
            "Drag an artboard's name or artwork to move it, and with it all that are selected. Esc cancels a drag. Double-click to focus. "
            "Drag the settings header to move it or double-click it to restore automatic placement. "
            "Choose a file-list row to preview it. Its checkbox controls the same export selection. "
            "Double-click its name to rename the output. Space toggles inclusion.\n\n"
            "Set or Enter divides the finished width equally. Drag a seam to resize neighboring panels. "
            "In LED screen mode, drag or draw the opening. Switch to Manual to edit the four pieces. "
            "In Manual, split panels into rows, drag edges or draw new pieces in gaps. Hold Ctrl to turn off snapping "
            "and move one edge independently. The reference point stays fixed when you type a new size.\n\n"
            "A join anywhere along a side applies overlap to the entire side. Left puts horizontal overlap "
            "on the lower piece. Sides without joins use bleed. Marks print only in outside bleed. "
            "Click a print piece to locate it. Middle-drag or Space-drag to pan. Wheel to zoom. "
            "With canvas focus, press F to fit the selection, Tab for focus mode or arrows to nudge "
            "by 1 mm (Shift for 10 mm). Hold Ctrl to leave out artboard snapping. Double-click blank space to fit all.\n\n"
            "Ctrl+O    Add files\nCtrl+L    Load job\nShift+S or Ctrl+S    Save job\n"
            "Ctrl+Shift+S    Save As in the output folder\nCtrl+Enter    Export selected\n"
            "Ctrl+J    Toggle file list\nCtrl+0    Fit all\nCtrl+1    Focus artwork\n"
            "Ctrl+Shift+A    Auto-arrange\nShift+C    Crop\nCtrl+G    Toggle guides\n"
            "Ctrl+I    Toggle inspector\nAlt+D    Edit output path\n"
            "Del    Remove the selected artboards, or the chosen piece in Manual. Files stay on disk\n"
            "Ctrl+Z / Ctrl+Y    Undo / redo layout changes and removals")

    def about(self):
        self.message("About Artboard Cutter",
            f"Artboard Cutter {APP_VERSION}  ·  Qt desktop\n\n"
            "Large-format panel export with verified PDF, TIFF and JPG output.\n\n"
            "Copyright © 2026 Artboard Cutter contributors\n"
            "Licensed under GNU AGPLv3. You may redistribute and modify this program under that license. "
            "This program comes with NO WARRANTY.\n\n"
            "https://www.gnu.org/licenses/agpl-3.0.html\nhttps://github.com/0Thirteenth0/Artboard-Cutter\n"
            "See LICENSE and THIRD_PARTY_NOTICES.md in the release downloads.")

    def check_updates(self):
        def finished(info, error):
            if self._closing:
                return
            if error:
                self.warn("Cannot check for updates", str(error))
            elif info.is_newer:
                self.message("Update available", f"Version {info.version}\n{info.download_url}")
            else:
                self.message("Check for updates", "This version is up to date.")
        self.workers.start(check_for_update, finished)

    def _workspace(self):
        area = box("workspace", vertical=True, spacing=0)
        self.top = top = box("canvasBar", margins=(17, 0, 11, 0), spacing=7)
        top.setFixedHeight(52)
        self.doc_icon = label("")
        self.name = Elided("name")
        self.page_label = label("", "sub")
        self.previous = self.button("", "Previous page", lambda: self.change_page(-1), "prev")
        self.next = self.button("", "Next page", lambda: self.change_page(1), "next")
        self.navigation = row(self.previous, self.page_label, self.next, spacing=2)
        self.navigation.hide()
        self.size_button = self.button(" Batch size", "Set size, bleed, overlap and marks for the selected artboards, or for all of them",
                                       self.batch_size, "resize")
        self.size_button.hide()
        self.crop_button = self.button(" Crop", "Crop this artwork   Shift+C", self.crop_artboard, "crop")
        self.show_guides = self.button(" Guides", "Show or hide guides   Ctrl+G", self._guides, "eye")
        self.show_guides.setCheckable(True)
        self.show_guides.setChecked(True)
        self.selection_hint = label("Click artwork to edit", "sub")
        self.toggle_inspector = self.button("", "Show or hide inspector   Ctrl+I", self._toggle_inspector,
                                            "inspector")
        self.toggle_inspector.setCheckable(True)
        for child in (self.doc_icon, self.name, self.navigation, self.selection_hint, self.crop_button, self.size_button,
                      self.show_guides,
                      self.toggle_inspector):
            top.layout().addWidget(child, int(child is self.name))
        area.layout().addWidget(top)
        area.layout().addWidget(self.canvas, 1)
        self.lower = lower = box("canvasBar", margins=(17, 0, 15, 0))
        lower.setFixedHeight(46)
        self.dimensions = Elided("label")
        lower.layout().addWidget(self.dimensions, 1)
        self.zoom = zoom = box("zoom", margins=(3, 2, 3, 2), spacing=0)
        zoom.setFixedHeight(39)
        self.zoom_label = label("100%", "name")
        self.zoom_label.setFixedWidth(55)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.zoomChanged.connect(lambda z: self.zoom_label.setText(f"{z:.0%}"))
        divider = line(True)
        divider.setFixedHeight(18)
        self.fit_button = self.button(" Fit", "Fit all artboards   Ctrl+0", self.canvas.fit_view, "fit")
        for item in (self.button("", "Zoom out", lambda: self.canvas.smooth_zoom(1/1.2), "minus"),
                     self.zoom_label, self.button("", "Zoom in", lambda: self.canvas.smooth_zoom(1.2), "plus"),
                     divider, self.fit_button):
            zoom.layout().addWidget(item)
        top.layout().insertWidget(top.layout().count() - 1, zoom)
        band, bleed = label("", "band"), label("", "bleed")
        for sample in (band, bleed):
            sample.setFixedSize(25, 12)
        self.legend_on = row(band, label("Overlap", "sub"), bleed, label("Bleed", "sub"), spacing=9)
        self.legend_off = label("Bleed and overlap off", "warning")
        self.legend_off.hide()
        self.legend = row(self.legend_on, self.legend_off, spacing=0)
        lower.layout().addWidget(self.legend)
        lower.layout().addSpacing(6)
        lower.layout().addWidget(line(True))
        self.grid_button = self.button("", "Dot grid", self._canvas_tools, "grid")
        self.snap_button = self.button("", "Snap artboards to edges and centers   Hold Ctrl to leave it out",
                                       self._canvas_tools, "snap")
        self.map_button = self.button("", "Navigator   Click or drag to pan", self._canvas_tools, "map")
        for item in (self.grid_button, self.snap_button, self.map_button):
            item.setCheckable(True)
            lower.layout().addWidget(item)
        self.snap_button.setChecked(True)
        lower.layout().addWidget(self.button("", "Focus mode   Tab", self._focus_mode, "focus"))
        self.canvas.focusRequested.connect(self._focus_mode)
        self.exit_focus = self.button(" Exit focus   Tab", "Return to workspace", self._focus_mode, "focus", "outline")
        self.exit_focus.setParent(self.canvas)
        self.exit_focus.setFixedWidth(144)
        self.exit_focus.hide()
        area.layout().addWidget(lower)
        self.welcome = box("welcome", vertical=True, margins=(25, 23, 25, 24), spacing=10)
        self.welcome.setFixedSize(420, 212)
        logo = label("")
        logo.setPixmap(self.windowIcon().pixmap(45))
        title = label("Drop artwork here", "welcomeTitle")
        hint = label("PDF, Illustrator, TIFF, PNG or JPEG", "label")
        self.sample_button = self.button("Open sample", "Try the three-panel Harbor job",
                                         lambda: self.add_files([SAMPLE_PATH], sample=True), kind="outline")
        self.start_button = self.button(" Add files", "Add artwork   Ctrl+O", self.open_file, "open", "action")
        self.start_button.setFixedHeight(37)
        self.sample_button.setFixedHeight(37)
        for widget in (logo, title, hint):
            self.welcome.layout().addWidget(widget, 0, Qt.AlignmentFlag.AlignCenter)
        self.welcome.layout().addSpacing(4)
        self.welcome.layout().addWidget(row(None, self.sample_button, self.start_button, None))
        overlay = QVBoxLayout(self.canvas)
        overlay.setContentsMargins(0, 0, 0, 0)
        overlay.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        overlay.addWidget(self.welcome, 0, Qt.AlignmentFlag.AlignCenter)
        return area

    def _canvas_tools(self):
        self.canvas.grid = self.grid_button.isChecked()
        self.canvas.snap = self.snap_button.isChecked()
        self.canvas.map.enabled = self.map_button.isChecked()
        self.canvas.setFocus()
        self.canvas.update()

    def _toggle_queue(self):
        if self.focus_mode:
            self._focus_mode()
        self.drawer.queue_tab.click()

    def _focus_mode(self):
        if self.canvas.editing_gesture:
            return
        self.focus_mode = not self.focus_mode
        if self.focus_mode:
            self._return_inspector = self.active if self.canvas.inspector_open else None
            self.show_inspector(False)
        self.header.setVisible(not self.focus_mode)
        self.drawer.setVisible(not self.focus_mode)
        self.drawer._fit()
        self.top.setVisible(not self.focus_mode and bool(self.profile))
        self.lower.setVisible(not self.focus_mode and bool(self.profile))
        self.exit_focus.setVisible(self.focus_mode)
        self.canvas.map.enabled = not self.focus_mode and self.map_button.isChecked()
        self.canvas.setFocus()
        if not self.focus_mode and self._return_inspector == self.active and self.tree.checked == {self.active}:
            self.show_inspector(True)
        self.selection_settings.refresh()

    def _guides(self):
        self.canvas.guides = self.show_guides.isChecked()
        if not self.canvas.guides:
            self.canvas._end_drag()
        self.legend.setEnabled(self.canvas.guides)
        self.canvas.update()

    def _toggle_inspector(self):
        if self.focus_mode:
            self._focus_mode()
            self.show_inspector(True)
            return
        several = self.selection_settings
        if several.wanted:
            several.closed = self.canvas.inspector_open or not several.isHidden()
            self.show_inspector(False)
            several.refresh()
            return
        self.show_inspector(not self.canvas.inspector_open)

    def _restore_selection(self, keys, inspector, proof):
        if self.busy or self.tree.checked or not keys.issubset(self.profiles):
            return
        self.tree.replace_checked(keys)
        self.tree.highlight_keys(self.tree.checked)
        if inspector:
            self.show_inspector(True)
            self.canvas.select_proof(proof)

    def select_artboard(self, selected, anchor=None):
        self.pick_boards({self.active} if selected and self.profile else set())

    def show_inspector(self, visible):
        """Opening or closing the settings panel alone leaves the print set intact."""
        canvas = self.canvas
        if self.focus_mode and visible:
            self._return_inspector = self.active
            return
        visible = visible and self.profile is not None
        if visible == canvas.inspector_open:
            return
        canvas.inspector_open = visible
        canvas.piece_picked = False
        if self.active in self.profiles:
            self._title()
        self.toggle_inspector.setChecked(visible)
        if visible:
            self.inspector.reveal()
            if canvas.options and canvas.options.cuts and not canvas.options.cuts.screen:
                canvas.select_proof(canvas.selected)
        else:
            self.inspector.hide()
            canvas.select_proof(-1)
        self.selection_hint.setVisible(not visible and self.width() >= 970)
        self.selection_settings.refresh()
        canvas.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.canvas.cancel_drag():
            return
        if event.key() == Qt.Key.Key_Escape and self.focus_mode:
            self._focus_mode()
            return
        if event.key() == Qt.Key.Key_Escape and (
                self.canvas.selected_boards or self.canvas.inspector_open or self.select_after_imports):
            self.select_artboard(False)
            return
        super().keyPressEvent(event)

    def _footer(self):
        bar = box("bar", margins=(20, 0, 20, 0), spacing=14)
        bar.setFixedHeight(68)
        self.folder = FolderEdit()
        self.folder.textChanged.connect(self._folder_changed)
        self.folder.editingFinished.connect(lambda: self.set_directory(self.directory))
        self.status = Elided("sub")
        info = box(vertical=True, spacing=3)
        info.setFixedHeight(46)
        info.layout().addWidget(self.folder)
        info.layout().addWidget(self.status)
        self.browse = self.button("", "Output folder   Alt+D", self.select_folder, "open")
        self.browse.setIconSize(QSize(22, 22))
        self.browse.setFixedHeight(38)
        self.view_folder = self.button("", "Show exported files", self.reveal, "reveal")
        self.view_folder.hide()
        self.retry_button = self.button("Retry / Resume", "Export only failed and interrupted jobs",
                                        self.retry, kind="outline")
        self.retry_button.setFixedHeight(38)
        self.run = self.button(" Export selected", "Export selected   Ctrl+Enter", self._run, "export", "action")
        self.run.setFixedHeight(42)
        self.run.setMinimumWidth(180)
        self.summary = label("", "summary")
        self.mode.setFixedSize(185, 40)
        for widget in (self.browse, info, self.view_folder, self.retry_button, self.summary, self.mode, self.run):
            bar.layout().addWidget(widget, int(widget is info))
        return bar

    def _status(self, text, warning=False, temporary=False):
        self._message_token.stop()
        style = "warning" if warning else "sub"
        if self.status.objectName() != style:
            self.status.setObjectName(style)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        self.status.set_value(text)
        if temporary:
            self._message_token.start(7000)

    def show_legend(self, bleed_on):
        self.legend_on.setVisible(bleed_on)
        self.legend_off.setVisible(not bleed_on)

    def _restore_status(self):
        if not self.busy:
            if self.profile and self._valid and not self.tree.checked:
                self._status("Select artboards to export. Ctrl+A selects all.")
            elif self.profile:
                self._status(self._feedback or "Ready to export",
                             warning=not self._valid or self._feedback_warns)
            else:
                self._status("Add artwork to start a job.")

    def _enable(self):
        idle = not self.busy
        state = self.history.get(self.active)
        loaded = self.profile is not None
        self.welcome.setVisible(not loaded)
        self.welcome.setEnabled(idle)
        if self.focus_mode and not loaded:
            self._focus_mode()
        self.top.setVisible(loaded and not self.focus_mode)
        self.lower.setVisible(loaded and not self.focus_mode)
        self.snap_button.setEnabled(self.canvas.scene.multi)
        self.map_button.setEnabled(self.canvas.scene.multi)
        self.toggle_inspector.setEnabled(loaded)
        self.size_button.setVisible(self.canvas.scene.multi)
        self.size_button.setEnabled(idle and not self.pending)
        self.crop_button.setEnabled(idle and loaded)
        self.canvas.can_move = idle
        self.fit_button.setText(" Fit all" if self.canvas.scene.multi else " Fit")
        if not idle:
            self.canvas.cache.cancel()
        elif self.canvas.scene.multi:
            self.canvas.update()
        self.open_button.setEnabled(idle)
        self.save_button.setEnabled(idle and bool(self.profiles or self.pending))
        self.load_button.setEnabled(idle)
        self.undo.setEnabled(idle and bool(self.removed or state and state.undo))
        self.redo.setEnabled(idle and bool(self.restored or state and state.redo))
        self.inspector.setEnabled(idle and bool(self.profile))
        self.browse.setEnabled(idle)
        self.mode.setEnabled(idle and loaded and not self.select_after_imports)
        self.folder.setReadOnly(not idle)
        self.retry_button.setVisible(bool(self.tree.retryable) and not self._exporting)
        self.retry_button.setEnabled(idle)
        self.drawer.enable(idle)
        self.canvas.editable = bool(idle and self._valid and self.profile and
                                    self.profile.pending_panel_count is None)
        self.progress.setVisible(self._exporting)
        self.summary.setVisible(self.width() >= 1080 and bool(self.tree.checked) and not self._exporting)
        if self._exporting:
            self.run.setText(" Cancel export")
            self.run.setToolTip("Cancel export")
            self.run.setEnabled(not self._cancel.is_set())
        else:
            checked = len(self.tree.checked)
            self.run.setEnabled(idle and bool(checked) and not self.select_after_imports
                                and (self._valid or self.active not in self.tree.checked))
            self.run.setText(" Export selected")
            detail = f"{checked} artboard{'s' if checked != 1 else ''}"
            if checked:
                pieces = self._piece_count()
                if pieces:
                    detail += f" · {pieces} panel{'s' if pieces != 1 else ''}"
            self.summary.setText(detail)
            self.run.setToolTip(f"Export selected · {detail}   Ctrl+Enter" if checked else
                                "Select an artboard or press Ctrl+A to select all")
        self.check_issues()
        self.selection_settings.refresh()

    def _piece_count(self):
        count = 0
        for key in self.tree.checked:
            board = self.canvas.scene.boards.get(key)
            if (not board or not board.valid or key in self.invalid_totals
                    or key == self.active and not self._valid or self.profiles[key].pending_panel_count is not None):
                return None
            cuts = self.profiles[key].cuts
            count += cuts.count if cuts else len(board.seams) + 1
        return count

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder", str(self.directory or ""))
        if folder:
            self.set_directory(Path(folder))
            return True
        return False

    def edit_folder(self):
        if not self.busy:
            self.folder.setFocus()
            self.folder.selectAll()

    def set_directory(self, folder):
        value = str(folder or "")
        if self.folder.text() == value:
            self._folder_changed(value)
        else:
            self.folder.setText(value)

    def _folder_changed(self, text):
        value = text.strip()
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            value = value[1:-1].strip()
        self.directory = Path(value) if value else None
        self.folder.setToolTip(value or "Type or paste an output folder path   Alt+D")
        self.view_folder.setVisible(bool(self.directory))
        self.schedule_recovery()

    def reveal(self):
        if self._closing or not self.directory or not self.view_folder.isEnabled():
            return
        folder = self.directory
        self.view_folder.setEnabled(False)

        def check():
            target = folder.expanduser().absolute()
            if target.is_dir():
                return QUrl.fromLocalFile(target.as_posix().rstrip("/") + "/")
            return None

        def open_directory(url, error):
            self.view_folder.setEnabled(True)
            if self._closing or self.directory != folder:
                return
            if error or not url or not QDesktopServices.openUrl(url):
                self._status("The destination folder is unavailable or has not been created yet.", True, True)

        self.workers.start(check, open_directory)

    def open_logs(self):
        try:
            folder = default_log_dir()
            folder.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                raise OSError(f"Could not open {folder}")
        except OSError as exc:
            self.warn("Logs folder unavailable", str(exc))

    def log(self, text):
        self.drawer.log.appendPlainText(str(text))

    def message(self, title, text, *, question=False, warning=False):
        # Filenames, codec errors and queue entries are data, never rich text.
        dialog = QMessageBox(self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dialog.setWindowTitle(title)
        dialog.setText(text)
        if question:
            dialog.setIcon(QMessageBox.Icon.Question)
            dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            # Enter never loses work: here No would delete what wasn't saved.
            safe = QMessageBox.StandardButton.Yes if title == RECOVER else QMessageBox.StandardButton.No
            dialog.setDefaultButton(safe)
        else:
            dialog.setIcon(QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Information)
        result = dialog.exec()
        dialog.deleteLater()
        return result == QMessageBox.StandardButton.Yes

    def confirm(self, title, text):
        return self.message(title, text, question=True)

    def ask_save_changes(self):
        button = QMessageBox.StandardButton
        dialog = QMessageBox(self)
        dialog.setOption(QMessageBox.Option.DontUseNativeDialog)
        dialog.setWindowTitle("Save changes?")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        if self.job_revision:
            dialog.setText(f"Save changes to “{self.job_revision.path.name}”?")
        else:
            dialog.setText("Save this job before closing?")
        dialog.setInformativeText("You can recover the interrupted export on your next launch." if self._keep_snapshot
                                  else "Your changes will be lost if you don't save.")
        dialog.setStandardButtons(button.Save | button.Discard | button.Cancel)
        dialog.button(button.Discard).setText("Don't Save")
        for choice in dialog.buttons():
            choice.setObjectName("action" if choice == dialog.button(button.Save) else "outline")
            choice.style().polish(choice)
            choice.setMinimumSize(84, 32)
        dialog.setDefaultButton(button.Save)
        dialog.setEscapeButton(dialog.button(button.Cancel))
        result = dialog.exec()
        dialog.deleteLater()
        return result

    def warn(self, title, text):
        self.log(f"[WARN] {title} · {text}")
        self._status(text.splitlines()[0] if text else title, True)
        if not self._closing:
            self.message(title, text, warning=True)

    @Slot()
    def _idle(self):
        if self._closing:
            QTimer.singleShot(0, self.close)
        elif not self.profiles and not self.pending:
            self.workers.release_renderer()

    def _ready_to_close(self):
        if self._saving or (self.save_after_imports and not self._exporting):
            self._close_after_save = True
            return False
        if self.job_busy and (self.profiles or self.pending):
            self._status("Wait for the job to finish loading before closing.", True, temporary=True)
            return False
        if self._exporting:
            if self._keep_snapshot or not self.confirm(
                "Export in progress", "Stop exporting and close? You can recover this queue on the next launch."
            ):
                return False
            if self._exporting:
                self._keep_snapshot = True
                self.cancel_export()
                return False
        if self.canvas.editing_gesture:
            self._status("Release the mouse or press Esc before closing.", True, temporary=True)
            return False
        if not self.piece_editor.apply_fields():
            return False
        if not self.has_unsaved_changes():
            return True
        answer = self.ask_save_changes()
        if answer == QMessageBox.StandardButton.Save:
            self.save_before_close()
            return False
        return answer == QMessageBox.StandardButton.Discard

    def closeEvent(self, event):
        if self._closed:
            event.accept()
            return
        if not self._closing:
            event.ignore()
            if self._asking_close:
                return
            self._asking_close = True
            try:
                if not self._ready_to_close():
                    if not (self._exporting or self._close_after_save):
                        self._keep_snapshot = False
                    return
            finally:
                self._asking_close = False
        self._closing = True
        self._cancel_preview()
        self.canvas.cache.cancel()
        self.recover_timer.stop()
        if self.workers.pending or self._exporting:
            self._enable()
            self._status("Closing when the current operation finishes…")
            event.ignore()
            return
        if self.workers.renderer.process is not None:
            # Joining the idle renderer can include native library teardown.
            # Let the existing idle callback resume close on the GUI thread.
            self._enable()
            self.workers.release_renderer()
            event.ignore()
            return
        if self._keep_snapshot:
            try:
                self.session.checkpoint(self.snapshot())
            except (OSError, RuntimeError, ValueError) as exc:
                self._closing = self._keep_snapshot = False
                self._enable()
                event.ignore()
                self.warn("Could not save interrupted queue", f"{exc}\nSave the job before closing.")
                return
        self.persist()
        try:
            self.session.release(keep=self._keep_snapshot)
        except OSError as exc:
            self.message("Recovery file retained", f"This queue may appear on startup.\n\n{exc}", warning=True)
        self.workers.stop()
        self._closed = True
        event.accept()

