"""The style sheet of what floats over the canvas, as in Boothworks. The colors are in look/."""

from functools import lru_cache
from pathlib import Path
from string import Template

from PySide6.QtGui import QColor

from . import look

_HERE = Path(__file__).resolve().parent.as_posix()

_SHEET = """
* { font-size: 14px; color: $TEXT; }
QMainWindow, QDialog, QWidget#page { background: $WINDOW; }
QWidget#bar { background: $BAR; border-bottom: 1px solid $BORDER; }
QWidget#menus { background: $BAR; border-bottom: 1px solid $BORDER; }
QMenuBar { background: transparent; border: none; }
QMenuBar::item { background: transparent; padding: 6px 10px; border-radius: 7px; }
QMenuBar::item:selected { background: $HOVER; }
QMenuBar::item:pressed { background: $HOVER; }
QMenu::separator { height: 1px; background: $EDGE; margin: 4px 8px; }
QMenu::indicator { width: 13px; height: 13px; left: 6px; border-radius: 3px; }
QMenu::indicator:checked { background: $PAGE; border: 1px solid $PAGE; }
QMenu::indicator:unchecked { border: 1px solid $DIM; background: $FIELD; }
QToolButton#ink { background: transparent; border: none; padding: 0; }
QToolButton#ink:focus { border: 1px solid $PAGE; }
QWidget#side { background: $BAR; }
QScrollArea { background: $BAR; border: none; }
QStatusBar { background: $BAR; border-top: 1px solid $BORDER; }
QStatusBar QLabel { color: $MUTED; }
QLabel#title { font-size: 17px; font-weight: 600; }
QLabel#heading { font-weight: 600; color: $STRONG; padding-top: 8px; }
QLabel#hint { color: $MUTED; }
QLabel#warning { color: $WARNING; }
QFrame#warningPopup { background: #2a2620; border: 2px solid #ffb020; border-radius: 10px; }
QLabel#warningSign { background: #ffb020; border-radius: 15px; color: $INK; font-size: 19px; font-weight: 700; }
QLabel#warningTitle { color: $STRONG; font-size: 15px; font-weight: 600; }
QWidget#reminder { background: #3a3120; border: 1px solid #8a6d2f; border-radius: 7px; }
QLabel#booth { font-size: 21px; font-weight: 600; }
QLabel#hero { font-size: 28px; font-weight: 600; }
QPushButton, QToolButton { background: $BUTTON; border: 1px solid $EDGE; border-radius: 7px; padding: 6px 11px; }
QPushButton:hover, QToolButton:hover { background: $HOVER; }
QPushButton:pressed, QToolButton:pressed { background: $RULER; }
QPushButton:checked, QToolButton:checked { background: $ON; border-color: $ON; color: $STRONG; }
QPushButton:disabled, QToolButton:disabled { color: $DIM; background: $BUTTON; border-color: $BORDER; }
QPushButton#primary { background: $PAGE; border-color: $PAGE; color: $INK; font-weight: 600; }
QPushButton#primary:hover { background: $PAGE_HOVER; border-color: $PAGE_HOVER; }
QPushButton#primary:disabled { background: $BUTTON; border-color: $BORDER; color: $DIM; }
QPushButton#card { text-align: left; padding: 12px 16px; font-size: 15px; }
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus, QTreeWidget:focus { border: 1px solid $PAGE; }
QToolButton#flat { background: transparent; border: 1px solid transparent; padding: 4px 7px; }
QToolButton#flat:hover { background: $HOVER; }
QToolButton#flat:checked { background: $ON; }
QToolButton#flat:disabled { background: transparent; border-color: transparent; }
QToolButton#tool { background: transparent; border: 1px solid transparent; }
QToolButton#tool:hover { background: $HOVER; }
QToolButton#tool:checked { background: $ON; color: $STRONG; }
QToolButton#tool:focus { border-color: $PAGE; }
QToolButton#row { background: transparent; border: 1px solid transparent; padding: 6px 8px; text-align: left; }
QToolButton#row:hover, QToolButton#row:focus { background: $HOVER; }
QToolButton#row[now="true"] { background: $ON; color: $STRONG; }
QLabel#cap { background: $BUTTON; border: 1px solid $EDGE; border-radius: 4px; padding: 1px 6px; font-size: 12px; color: $STRONG; }
QFrame#post { background: $EDGE; border: none; min-width: 1px; max-width: 1px; margin: 9px 3px; }
QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox { background: $FIELD; border: 1px solid $EDGE; border-radius: 7px; padding: 4px 6px; selection-background-color: $ON; selection-color: $STRONG; }
QDoubleSpinBox[plain="true"], QLineEdit[plain="true"] { background: transparent; border-color: transparent; }
QLineEdit, QComboBox { min-height: 22px; }
QDoubleSpinBox, QSpinBox { min-height: 19px; }
QTreeWidget QLineEdit { min-height: 0; }
QDoubleSpinBox QLineEdit, QSpinBox QLineEdit, QComboBox QLineEdit { min-height: 0; border: none; border-radius: 0; padding: 0; background: transparent; }
QLineEdit:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled, QComboBox:disabled { color: $DIM; }
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button, QSpinBox::up-button, QSpinBox::down-button { width: 0; border: none; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView, QMenu { background: $POPUP; border: 1px solid $EDGE; selection-background-color: $ON; selection-color: $STRONG; }
QMenu::item { padding: 6px 24px 6px 14px; }
QMenu::item:selected { background: $ON; }
QMenu::item:disabled { color: $DIM; }
QTreeWidget, QListWidget { background: $BAR; border: 1px solid $BORDER; border-radius: 7px; outline: 0; }
QTreeWidget::item, QListWidget::item { padding: 3px; }
QTreeWidget::item:selected, QListWidget::item:selected { background: $CHOSEN; color: $STRONG; }
QTreeWidget QLineEdit { padding: 0 3px; border-radius: 0; }
QLabel#dragged { background: $CHOSEN; color: $STRONG; padding: 4px 9px; }
QHeaderView::section { background: $BAR; border: none; padding: 4px; color: $MUTED; }
QCheckBox, QRadioButton { spacing: 7px; }
QListWidget::indicator { width: 13px; height: 13px; border: 1px solid $DIM; border-radius: 3px; background: $FIELD; }
QListWidget::indicator:checked { background: $PAGE; border-color: $PAGE; }
QCheckBox::indicator, QTreeWidget::indicator { width: 13px; height: 13px; border: 1px solid $DIM; border-radius: 3px; background: $FIELD; }
QCheckBox::indicator:checked, QTreeWidget::indicator:checked { background: $PAGE; border-color: $PAGE; }
QCheckBox::indicator:indeterminate, QTreeWidget::indicator:indeterminate { background: $CHOSEN; border-color: $PAGE; }
QRadioButton::indicator { width: 13px; height: 13px; border: 1px solid $DIM; border-radius: 7px; background: $FIELD; }
QRadioButton::indicator:checked { width: 7px; height: 7px; border: 4px solid $PAGE; background: $STRONG; }
QCheckBox::indicator:disabled { border-color: $EDGE; background: $BUTTON; }
QFrame#line { background: $BORDER; max-height: 1px; min-height: 1px; border: none; }
QToolTip { background: $FIELD; color: $TEXT; border: 1px solid $EDGE; padding: 4px; }
QSplitter::handle { background: $BORDER; }
QProgressBar { background: $FIELD; border: 1px solid $EDGE; border-radius: 7px; text-align: center; }
QProgressBar::chunk { background: $PAGE; }
QWidget#strip { background: $BAR; border-right: 1px solid $BORDER; }
QWidget#steps { background: $FIELD; border-radius: 7px; }
QWidget#steps QToolButton#flat { padding: 5px 10px; border-radius: 7px; font-weight: 600; color: $MUTED; }
QWidget#steps QToolButton#flat:checked { color: $STRONG; }
QWidget#steps QToolButton#flat:disabled { color: $DIM; }
QPushButton#way { background: $BAR; border: 1px solid transparent; padding: 7px 9px; text-align: left; }
QPushButton#way:hover { background: $HOVER; }
QPushButton#tag { padding: 6px 8px; }
QPushButton#tag:checked { background: $ON; border-color: $PAGE; color: $STRONG; }
QToolButton#fold { background: transparent; border: 1px solid transparent; padding: 5px 0; font-weight: 600; color: $STRONG; }
QToolButton#fold:hover { color: $STRONG; }
QToolButton#color { padding: 4px 8px; text-align: left; }
QToolButton#swatch { background: transparent; border: 1px solid transparent; padding: 1px; }
QToolButton#swatch:hover, QToolButton#swatch:focus { border-color: $PAGE; }
QFrame#popup { background: $POPUP; border: 1px solid $EDGE; }
QCalendarWidget QWidget { background: $POPUP; alternate-background-color: $POPUP; }
QCalendarWidget QAbstractItemView { background: $BAR; color: $TEXT; selection-background-color: $ON; selection-color: $STRONG; border: none; }
QCalendarWidget QAbstractItemView:disabled { color: $DIM; }
QCalendarWidget QToolButton { border: none; padding: 5px 9px; }
QCalendarWidget QToolButton::menu-indicator { image: none; }
QPlainTextEdit { background: $FIELD; border: 1px solid $EDGE; border-radius: 7px; selection-background-color: $ON; selection-color: $STRONG; }
QPlainTextEdit:focus { border: 1px solid $PAGE; }
QSlider::groove:horizontal { background: $EDGE; height: 4px; border-radius: 2px; }
QSlider::handle:horizontal { background: $TEXT; width: 12px; margin: -5px 0; border-radius: 7px; }
QScrollBar { background: $WINDOW; border: none; }
QScrollBar:vertical { width: 10px; }
QScrollBar:horizontal { height: 10px; }
QScrollBar::handle { background: $EDGE; border-radius: 7px; min-height: 28px; min-width: 28px; margin: 1px; }
QScrollBar::handle:hover { background: $HOVER; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QFrame#float { background: $POPUP; border: 1px solid $EDGE; border-radius: 10px; }
QFrame#float[docked="true"] { background: $BAR; border: 1px solid transparent; border-radius: 0; }
QFrame#float QFrame#float { background: transparent; border: none; }
QFrame#gap { background: $WINDOW; border: none; }
QLabel#ghost { background: $POPUP; border: 1px solid $PAGE; }
QWidget#tabs { border-bottom: 1px solid $BORDER; }
QScrollArea#clear, QWidget#clear { background: transparent; border: none; }
QLabel#floatTitle { font-weight: 600; color: $STRONG; }
QToolButton#tab { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 4px 6px; color: $MUTED; }
QToolButton#tab:hover { color: $STRONG; }
QToolButton#tab:checked { color: $STRONG; border-bottom: 2px solid $PAGE; }
QToolButton#tab:focus { color: $STRONG; }
QToolButton::menu-indicator { image: none; }
QToolButton#chip { background: $BUTTON; border: none; border-radius: 11px; padding: 3px 10px; color: $MUTED; font-size: 12px; }
QToolButton#chip:hover { background: $HOVER; }
QToolButton#chip:checked { background: $ON; color: $STRONG; }
QToolButton#chip:focus { border: 1px solid $PAGE; padding: 2px 9px; }
QSplitter#plain::handle { background: transparent; }
QTreeWidget#navigator { background: transparent; border: none; font-size: 14px; }
QTreeWidget#hub::item { padding: 7px 3px; }
QTreeWidget#objects { background: $BAR; border: none; border-radius: 0; }
"""
# A style sheet that changes a list box leaves out its arrow, unless it gets a picture of one.
_SHEET += f"""
QComboBox::down-arrow {{ image: url("{_HERE}/down.svg"); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url("{_HERE}/down-off.svg"); }}
QCheckBox::indicator:checked, QTreeWidget::indicator:checked, QListWidget::indicator:checked, QMenu::indicator:checked {{ image: url("{_HERE}/tick.svg"); }}
"""
_COLORS = {name: value for name, value in vars(look).items() if name.isupper() and isinstance(value, str)}


def colored(sheet, page=look.PLAIN):
    """Fill in the colors of a style sheet: $BAR for look.BAR, and $PAGE for the color of the page."""
    return Template(sheet).substitute(_COLORS, PAGE=page, PAGE_HOVER=QColor(page).lighter(112).name())


@lru_cache(maxsize=None)
def style(key):
    """The style sheet of one page."""
    return colored(_SHEET, look.PAGES[key])


STYLE = colored(_SHEET)  # for what belongs to no page
