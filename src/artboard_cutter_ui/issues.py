"""Warnings about artboards: their glow on the canvas, the Warnings tab and the buttons that dismiss them."""

from __future__ import annotations

from dataclasses import fields
from functools import partial
from operator import attrgetter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QVBoxLayout

from src.artboard_cutter_core.issues import find_issues, level, live
from src.artboard_cutter_core.profiles import ArtworkProfile

from .controls import label, row
from .glow import GLOWS

# Everything that a warning may depend on. Moving and selecting artboards doesn't check them again.
_state = attrgetter(*(f.name for f in fields(ArtworkProfile)
                      if f.name not in ("selected", "canvas_position", "dismissed")))


class IssueRow(QFrame):
    """One warning, with a button that dismisses it."""

    def __init__(self, studio, issue, dismiss):
        super().__init__()
        dot = label("●")
        dot.setStyleSheet(f"color: {GLOWS['severe' if issue.severe else 'warning']};")
        self.title = label(issue.title, "name")
        self.title.setWordWrap(True)
        self.text = label("", "sub")
        self.text.setWordWrap(True)
        self.dismiss = None
        if not issue.fixed:
            self.dismiss = studio.button("Dismiss", "It doesn't matter here. The warning and its glow go away.",
                                         partial(dismiss, issue.code), kind="outline")
            self.dismiss.setAccessibleName(f"Dismiss: {issue.title}")
            self.dismiss.setFixedHeight(26)
        top = row(dot, self.title, self.dismiss or label("Fix first", "sub"), spacing=6)
        top.layout().setStretch(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(3)
        layout.addWidget(top)
        layout.addWidget(self.text)


class IssueList(QFrame):
    """The warnings of one artboard, or of several together. keys() says which."""

    def __init__(self, studio, keys):
        super().__init__()
        self.studio = studio
        self.keys = keys
        self.rows = {}
        self.heads = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.back = studio.button("Bring back", "Show the dismissed warnings again",
                                  lambda: studio.restore_warnings(keys()), kind="link")
        layout.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)

    def refresh(self):
        keys, found, dismissed = self.keys(), {}, 0  # found is {code: [(artboard, warning)]}
        for key in keys:
            p, issues = self.studio.profiles[key], self.studio.issues.get(key, ())
            counting = live(issues, p.dismissed)
            dismissed += len(issues) - len(counting)
            for issue in counting:
                found.setdefault(issue.code, []).append((p, issue))
        found = dict(sorted(found.items(), key=lambda item: not item[1][0][1].severe))
        heads = [(code, hits[0][1].title) for code, hits in found.items()]
        if heads != self.heads:  # else a button keeps its focus
            self.heads = heads
            for old in self.rows.values():
                self.layout().removeWidget(old)
                old.hide()
                old.deleteLater()
            self.rows = {code: IssueRow(self.studio, hits[0][1], self._dismiss) for code, hits in found.items()}
            for i, new in enumerate(self.rows.values()):
                self.layout().insertWidget(i, new)
        for code, hits in found.items():
            text = hits[0][1].text
            if len(keys) > 1:
                names = [p.file_name for p, _ in hits]
                more = f" and {len(names) - 4} more" if len(names) > 4 else ""
                text = f"{len(hits)} of {len(keys)} artboards: {', '.join(names[:4])}{more}"
            self.rows[code].text.setText(text)
        self.back.setText(f"Bring back {dismissed} dismissed")
        self.back.setVisible(bool(dismissed))

    @property
    def empty(self):
        return not self.rows and self.back.isHidden()

    def _dismiss(self, code):
        self.studio.dismiss_warning(self.keys(), code)


class IssueActions:
    def setup_issues(self):
        self.issues = {}  # {artboard: its warnings}, dismissed ones too
        self._checked_states = {}

    def live_issues(self):
        """Of the open artboard, without the dismissed ones."""
        return live(self.issues.get(self.active, ()), self.profile.dismissed) if self.profile else []

    def check_issues(self):
        """Look again at the artboards that changed, and show the result everywhere."""
        if self._closing or not hasattr(self, "issues"):
            return
        cache, levels = self.canvas.cache, {}
        for gone in self._checked_states.keys() - self.profiles.keys():
            del self._checked_states[gone], self.issues[gone]
        for key, p in self.profiles.items():
            pictures, unreadable = cache.pictures.get(key, ()), key in cache.failed
            problem = "Enter a positive total width." if key in self.invalid_totals else ""
            state = _state(p), pictures, unreadable, problem
            if self._checked_states.get(key) != state:
                self._checked_states[key] = state
                self.issues[key] = find_issues(p, pictures, unreadable=unreadable, problem=problem)
            if found := level(self.issues[key], p.dismissed):
                levels[key] = found
        scene = self.canvas.scene
        exported = frozenset(key for key, p in self.profiles.items() if p.output_status == "Done")
        if (levels, exported) != (scene.levels, scene.exported):
            scene.levels, scene.exported = levels, exported
            scene.revision += 1
            self.canvas.update()
        if self.active in self.profiles:
            self.issue_list.refresh()
            self.no_issues.setVisible(not self.issue_list.rows)
            count = len(self.live_issues())
            tab = self.page_tabs.button(3)
            tab.setText(f"Warnings {count}" if count else "Warnings")
            style = f"color: {GLOWS[levels[self.active]]};" if count else ""
            if tab.styleSheet() != style:
                tab.setStyleSheet(style)

    def dismiss_warning(self, keys, code):
        if self.busy:
            return
        for key in keys:
            p = self.profiles[key]
            if any(issue.code == code for issue in live(self.issues.get(key, ()), p.dismissed)):
                p.dismissed = (*p.dismissed, code)
        self._warnings_changed()

    def restore_warnings(self, keys):
        """Count the dismissed ones again."""
        if self.busy:
            return
        for key in keys:
            for issue in self.issues.get(key, ()):
                self.profiles[key].warn_again(issue.code)
        self._warnings_changed()

    def _warnings_changed(self):
        self.schedule_recovery()
        self._refresh(keep_message=True)
