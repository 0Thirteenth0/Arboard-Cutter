"""Collapsible queue and activity log with a compact toolbar at narrow widths."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QMenu, QPlainTextEdit, QStackedWidget, QVBoxLayout

from .controls import box, line
from .proofs import ProofStrip
from .queue import ArtworkTree
from .style import icon


class Drawer(QFrame):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setObjectName("drawer")
        self.setMinimumWidth(0)
        self.panel = "proofs"
        self.explicit = None
        self.auto_proofs = False
        self.short = False
        self.expanded = False
        self._fold_style = None
        self.tree = ArtworkTree()
        self.log = QPlainTextEdit()
        self.log.setAccessibleName("Activity log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setAcceptDrops(False)
        self.log.viewport().setAcceptDrops(False)
        self.pages = QStackedWidget()
        self.pages.setMinimumWidth(0)
        self.proofs = ProofStrip(studio)
        studio.canvas.previewChanged.connect(self._proofs_changed)
        self.pages.addWidget(self.proofs)
        self.pages.addWidget(self.tree)
        self.pages.addWidget(self.log)
        self.pages.hide()
        self.bar = box(margins=(7, 0, 6, 0), spacing=2)
        self.bar.setFixedHeight(44)
        button = studio.button
        self.proof_tab = button("Print pieces", "Preview sheets including bleed and overlap",
                                lambda: self.toggle("proofs"), kind="tab")
        self.queue_tab = button("File queue", "Show or hide the queue   Ctrl+J",
                                lambda: self.toggle("queue"), kind="tab")
        self.log_tab = button("Activity log", "Show or hide the activity log", lambda: self.toggle("log"), kind="tab")
        for tab in (self.proof_tab, self.queue_tab, self.log_tab):
            tab.setCheckable(True)
            tab.setFixedHeight(44)
        self.all_button = button("Select all", "Select all artboards   Ctrl+A", studio.select_all_boards)
        self.none_button = button("None", "Clear export selection", lambda: studio.select_artboard(False))
        self.remove = button("Remove", "Remove highlighted rows   Del", studio.remove_selected)
        self.more = button("More", "Queue actions", self._commands)
        self.open_logs = button("Open logs folder", "Show persistent logs", studio.open_logs)
        self.fold = button("", "Collapse or expand", lambda: self.toggle(self.panel))
        self._locked = [self.all_button, self.none_button, self.remove, self.more]
        for item in (self.proof_tab, self.queue_tab, self.log_tab, None, *self._locked, self.open_logs, self.fold):
            if item is None:
                self.bar.layout().addStretch()
            else:
                self.bar.layout().addWidget(item)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addWidget(line())
        layout.addWidget(self.pages)
        self.update_count()
        self._fit()

    def _commands(self):
        tree, w = self.tree, self.studio
        menu = QMenu(self)
        menu.addAction("Restore preview" if self.expanded else "Expand queue", self.expand)
        menu.addSeparator()
        for name, callback in (
            ("Select all    Ctrl+A", w.select_all_boards),
            ("Clear selection", lambda: w.select_artboard(False)),
            ("Add highlighted rows to export", lambda: tree.check(tree.selected_keys(), True)),
            ("Exclude highlighted rows", lambda: tree.check(tree.selected_keys(), False)),
            ("Batch size…", w.batch_size),
            ("Rename    F2", lambda: w.rename(w.active) if w.active else None),
            ("Get Illustrator names", lambda: w.fetch_names()),
            ("Remove highlighted rows    Del", w.remove_selected),
            ("Clear queue", w.clear),
        ):
            menu.addAction(name, callback)
        menu.addSeparator()
        menu.addAction("Retry / Resume", w.retry)
        menu.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))
        menu.deleteLater()

    def _proofs_changed(self):
        count = len(self.proofs.names)
        self.proofs.refresh()
        if len(self.proofs.names) != count:
            self._fit()

    def update_count(self):
        self.queue_tab.setToolTip(f"{len(self.tree.checked)} of {len(self.tree.profiles)} artboards selected for export")
        self._fit()

    def expand(self):
        self.expanded = not self.expanded
        self.show_panel("queue")

    def enable(self, idle):
        self.tree.locked = not idle
        self.proofs.setEnabled(idle)
        for button in self._locked:
            button.setEnabled(idle)

    def auto_open(self):
        # Selecting the only artboard must not resize it underneath the pointer.
        self.auto_proofs = len(self.tree.profiles) == 1 and bool(self.tree.checked)
        if self.explicit is None:
            self.show_panel("proofs", auto=True)

    def toggle(self, panel):
        self.show_panel(None if self.panel == panel and not self.pages.isHidden() else panel)

    def show_panel(self, panel, auto=False):
        if not auto:
            self.explicit = bool(panel)
        if panel:
            self.panel = panel
            if panel != "queue":
                self.expanded = False
            self.pages.setCurrentWidget({"proofs": self.proofs, "queue": self.tree, "log": self.log}[panel])
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        visible = self.explicit if self.explicit is not None else (
            len(self.tree.profiles) == 1 and self.auto_proofs and not self.short)
        queue = self.panel == "queue"
        self.pages.setVisible(visible)
        proofs = self.panel == "proofs"
        wide = self.width() >= 610
        self.proof_tab.setChecked(visible and proofs)
        self.queue_tab.setChecked(visible and queue)
        self.log_tab.setChecked(visible and self.panel == "log")
        self.proof_tab.setText(f"{'Print pieces' if wide else 'Pieces'}  {len(self.proofs.names)}")
        count = f"{len(self.tree.checked)}/{len(self.tree.profiles)}"
        self.queue_tab.setText(f"{'File list' if wide else 'Queue'}  {count}")
        self.log_tab.setText("Activity log" if wide else "Log")
        jobs = queue and bool(self.tree.profiles)
        self.all_button.setVisible(jobs and self.width() > 804)
        self.none_button.setVisible(jobs and self.width() > 804)
        self.remove.setVisible(jobs and self.width() > 708)
        self.more.setVisible(queue and bool(self.tree.profiles or self.studio.pending))
        self.open_logs.setVisible(self.panel == "log")
        self.open_logs.setText("Open logs folder" if wide else "Folder")
        fold_style = visible, self.studio.theme
        if self._fold_style != fold_style:
            self.fold.setIcon(icon("down" if visible else "up", self.studio.colors["sub"]))
            self._fold_style = fold_style
        large = visible and not self.studio.focus_mode and ((self.short and not proofs) or self.expanded)
        if hasattr(self.studio, "preview_area"):
            self.studio.preview_area.setVisible(not large)
        rows = 3 if self.studio.height() >= 785 else 2
        if queue:
            rows = min(rows, max(1, len(self.tree.profiles) + int(bool(self.tree.topLevelItemCount() and
                                                                    self.tree.topLevelItem(0).childCount()))))
        height = 78 + 30 * rows
        if proofs:
            height = max(126, min(174, self.studio.height() // 6))
        self.setMaximumHeight(16777215 if large else height if visible else 45)
        self.setMinimumHeight(45 if not visible or large else height)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
