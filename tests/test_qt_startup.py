"""Nothing may open or paint while the main window is still being built."""
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

from src.artboard_cutter_desk.bigcanvas import Lists
from src.artboard_cutter_desk.window import Desk
from src.artboard_cutter_ui.drawer import Drawer
from src.artboard_cutter_ui.window import Studio
from tests.qt_case import DesktopCase


class ShownWindows(QObject):
    def __init__(self):
        super().__init__()
        self.names = []

    def eventFilter(self, item, event):
        if event.type() == QEvent.Type.Show and isinstance(item, QWidget) and item.isWindow():
            self.names.append(f"{type(item).__name__} {item.objectName()}")
        return False


class StartupTests(DesktopCase):
    def test_no_window_opens_before_the_main_window_is_shown(self):
        for window in (Desk, Studio):
            shown = ShownWindows()
            self.app.installEventFilter(shown)
            try:
                self.windows.append(window())
            finally:
                self.app.removeEventFilter(shown)
            self.assertEqual(shown.names, [], window.__name__)

    def test_windows_may_paint_as_soon_as_something_is_visible(self):
        # On some computers Windows paints a new window at once, before the canvas has its colors.
        for window, lists in ((Desk, Lists), (Studio, Drawer)):
            fit = lists._fit

            def fit_and_paint(drawer, fit=fit):
                fit(drawer)
                if drawer.studio.canvas.isVisible():
                    drawer.studio.canvas.grab()  # paints now, also without a screen

            with patch.object(lists, "_fit", fit_and_paint):
                self.windows.append(window())
            self.assertEqual(self.errors, [], window.__name__)
