"""Scalable local glyphs and workspace palettes compatible with saved themes."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from src.artboard_cutter_core.themes import THEMES

PALETTES = {
    "Soft Blue": {"panel": "#f9fafd", "field": "#ffffff", "border": "#c6cedd", "text": "#111c30",
                  "sub": "#46536a", "hover": "#e9eff9", "accent": "#0657db", "selected": "#dceaff",
                  "warning": "#a53d0a"},
    "Dark Pro": {"desk": "#12151b", "dot": "#2a303a", "panel": "#1d212a", "field": "#272d38",
                 "border": "#343b48", "text": "#f2f5fb", "sub": "#acb7c8", "hover": "#323c4d",
                 "accent": "#87bdff", "selected": "#243e5f", "warning": "#ffc07f"},
    "Minimal Light": {"desk": "#e9edf3", "dot": "#c8ced8", "panel": "#ffffff", "field": "#f3f5f9",
                  "border": "#d6dce6", "text": "#182334", "sub": "#4c5b72", "hover": "#e4eaf2",
                  "accent": "#1656aa", "selected": "#dbeaff", "warning": "#a53d0a"},
    "High Contrast": {"desk": "#000000", "dot": "#232323", "panel": "#000000", "field": "#000000",
                          "border": "#e0e0e0", "text": "#ffffff", "sub": "#eeeeee", "hover": "#1c3645",
                          "accent": "#74e5ff", "selected": "#003750", "warning": "#ffde6a"},
}

for name, theme in THEMES.items():
    colors = theme.colors
    if name not in PALETTES:
        PALETTES[name] = {
            "desk": colors["workspace_bg"], "dot": colors["border"], "panel": colors["surface"],
            "field": colors["input_bg"], "border": colors["border"], "text": colors["text_primary"],
            "sub": colors["text_secondary"], "hover": colors["button_hover"], "selected": colors["selection_bg"],
            "accent": colors["accent"], "warning": "#ffc07f" if theme.is_dark else "#963609",
        }
    palette = PALETTES[name]
    if name != "High Contrast":
        palette.update(desk="#1c2129", dot="#39414e")
    palette["ink"] = "#081c33" if theme.is_dark else "#ffffff"
    palette["over"] = "#abdaff" if theme.is_dark else colors["accent_hover"]

PATHS = {
    "link": "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
    "unlink": "M15 15l4-4a4 4 0 0 0-6-6l-1 1M9 9l-4 4a4 4 0 0 0 6 6l1-1M3 3l18 18",
    "grid": "M5 5h.1M12 5h.1M19 5h.1M5 12h.1M12 12h.1M19 12h.1M5 19h.1M12 19h.1M19 19h.1",
    "snap": "M4 4h5v10a3 3 0 0 0 6 0V4h5v10a8 8 0 0 1-16 0ZM4 9h5M15 9h5",
    "map": "M3 5h18v14H3ZM7 8h7v6H7ZM16 15h2",
    "focus": "M3 9V3h6m6 0h6v6m0 6v6h-6M9 21H3v-6",
    "lock": "M5 10h14v11H5ZM8 10V7a4 4 0 1 1 8 0v3M12 15v2",
    "screen": "M2 5h20v14H2Z",
    "manual": "M2 5h20v14H2ZM8 12h8M12 8v8",
    "save": "M4 3h13l4 4v14H4ZM8 3v6h8V3M8 21v-8h9v8",
    "queue": "M4 5h1m4 0h11M4 12h1m4 0h11M4 19h1m4 0h11",
    "up": "M6 15l6-6 6 6",
    "reveal": "M4 8V5h6l2 2h5M4 9h7M4 8v12h16v-5M13 14l8-8m0 6V6h-6",
    "open": "M3 19V5h7l3 3h7v3M3 19l3-8h16l-3 8Z",
    "file": "M6 2h8l5 5v15H6ZM14 2v6h5M9 12h7M9 16h5",
    "export": "M12 15V3m-5 5 5-5 5 5M4 14v6h16v-6",
    "reset": "M4 10a8 8 0 1 1 2 8M4 4v6h6",
    "minus": "M5 12h14", "plus": "M5 12h14M12 5v14",
    "undo": "M4 10h10a6 6 0 0 1 0 12h-3M9 5l-5 5 5 5",
    "redo": "M20 10H10a6 6 0 0 0 0 12h3M15 5l5 5-5 5",
    "fit": "M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5",
    "eye": "M2 12Q12 -3 22 12Q12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    "down": "M6 9l6 6 6-6", "prev": "M15 6l-6 6 6 6", "next": "M9 6l6 6-6 6",
    "equal": "M3 5v14M12 5v14M21 5v14M6 12h3m6 0h3",
    "shared": "M3 5h7v14H3ZM14 5h7v14h-7ZM10 9h4m-4 6h4",
    "left": "M3 5h6v14H3M14 5h7v14h-7ZM5 12h7M8 9l-3 3 3 3",
    "settings": "M3 7h4m5 0h9M3 17h10m5 0h3M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
    "panel": "M3 4h18v16H3ZM9 4v16m6-16v16",
    "inspector": "M3 4h18v16H3ZM15 4v16",
    "check": "M4 12l5 5L20 6",
    "crop": "M6 2v16h16M2 6h16v16",
    "resize": "M3 3h18v18H3ZM8 16l8-8m-5 0h5v5M8 11v5h5",
    "close": "M6 6l12 12M18 6 6 18",
}


def icon(key, color):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path stroke="{color}" stroke-linecap="round" stroke-linejoin="round" '
           f'stroke-width="1.8" fill="none" d="{PATHS[key]}"/></svg>')
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as p:
        QSvgRenderer(svg.encode()).render(p)
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def stylesheet(c):
    return """
    QWidget {{ color: {text}; font-family: "Segoe UI"; font-size: 14px; }}
    QMainWindow, QFrame#bar, QFrame#inspector, QFrame#drawer, QDialog, QMenu {{ background: {panel}; }}
    QFrame#floating {{ background: {panel}; border: 1px solid {border}; border-radius: 10px; }}
    QFrame#floating QLabel, QFrame#floating QPushButton, QFrame#floating QLineEdit,
    QFrame#floating QComboBox, QFrame#floating QToolButton#cutMode {{ font-size: 12px; }}
    QFrame#floating QPushButton#tab {{ font-size: 13px; padding: 0 2px; }}
    QFrame#floating QPushButton#section {{ font-size: 13px; font-weight: 600; text-align: left; padding: 0 3px; }}
    QLabel#summary {{ color: {accent}; font-size: 13px; font-weight: 600; }}
    QFrame#floating QLabel#grip {{ font-size: 13px; font-weight: 600; }}
    QFrame#floating QLabel#grip:focus {{ color: {accent}; }}
    QFrame#floating QLineEdit {{ padding: 0 6px; }}
    QFrame#floating QListWidget {{ background: {panel}; border: none; font-size: 13px; }}
    QFrame#floating QListWidget::item {{ padding: 8px; }}
    QFrame#floating QListWidget::item:selected {{ background: {selected}; color: {text}; }}
    QTreeWidget, QPlainTextEdit {{ background: {panel}; border: none; outline: none;
        selection-background-color: {selected}; selection-color: {text}; font-size: 13px; }}
    QTreeWidget::item {{ height: 30px; padding: 0 4px; }}
    QTreeWidget::item:selected {{ background: {selected}; color: {text}; }}
    QTreeWidget::item:hover:!selected {{ background: {hover}; }}
    QTreeWidget::item:focus {{ border-bottom: 1px solid {accent}; }}
    QHeaderView::section {{ color: {sub}; font-size: 12px; font-weight: 600; padding: 5px 6px;
        background: {field}; border: none; }}
    QHeaderView {{ background: {field}; }}
    QProgressBar {{ height: 4px; background: {field}; border: none; }}
    QProgressBar::chunk {{ background: {accent}; }}
    QFrame#drawer QPushButton {{ font-size: 13px; padding: 0 6px; }}
    QFrame#drawer QPushButton#icon {{ padding: 0; }}
    QFrame#rule {{ background: {border}; }}
    QWidget#workspace {{ background: {desk}; }}
    QFrame#welcome {{ background: {panel}; border: 1px dashed {sub}; border-radius: 12px; }}
    QLabel#welcomeTitle {{ font-size: 21px; font-weight: 650; }}
    QLabel#brand {{ font-size: 20px; font-weight: 700; }}
    QLabel#locked {{ background: {field}; border: 1px solid {border}; border-radius: 5px; }}
    QLabel#hint {{ color: {accent}; font-size: 12px; }}
    QFrame#canvasBar {{ background: {desk}; }}
    QFrame#canvasBar QLabel, QFrame#canvasBar QPushButton {{ color: #f6f8fd; }}
    QFrame#canvasBar QLabel#sub {{ color: #ced7e3; }}
    QFrame#canvasBar QLabel#warning {{ color: #ffc07f; }}
    QFrame#canvasBar QLabel#name {{ font-size: 15px; }}
    QFrame#canvasBar QFrame#zoom QLabel#name {{ font-size: 14px; }}
    QFrame#canvasBar QPushButton#icon {{ padding: 0; }}
    QFrame#canvasBar QFrame#zoom {{ background: #303844; border-color: #546171; }}
    QFrame#canvasBar QPushButton:hover {{ background: #414d5d; }}
    QFrame#canvasBar QPushButton:checked {{ background: #095fdc; }}
    QFrame#canvasBar QPushButton:focus {{ border-color: #83caff; }}
    QFrame#canvasBar QFrame#rule {{ background: #576271; }}
    QFrame#canvasBar QLabel#band {{ background: #218eaf; border: 1px solid #65d8ff; }}
    QFrame#canvasBar QLabel#bleed {{ border: 1px dashed white; border-radius: 2px; }}
    QLabel#heading {{ font-size: 16px; font-weight: 650; }}
    QLabel#name {{ font-weight: 600; font-size: 14px; }}
    QLabel#label, QLabel#sub, QLabel#unit {{ color: {sub}; }}
    QLabel#sub, QLabel#unit {{ font-size: 13px; }}
    QLabel#warning {{ font-size: 13px; color: {warning}; }}
    QLineEdit, QComboBox, QSpinBox, QFrame#stepper, QFrame#segment {{
        background: {field}; border: 1px solid {border}; border-radius: 6px;
        padding: 0px 9px; selection-background-color: {selected}; selection-color: {text};
    }}
    QLineEdit:disabled {{ color: {sub}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {accent}; }}
    QLineEdit#destination {{ border: none; padding: 0; font-weight: 600; background: transparent; }}
    QLineEdit#destination:focus {{ background: {field}; border-bottom: 1px solid {accent}; border-radius: 0; }}
    QSlider {{ background: transparent; border: none; }}
    QFrame#stepper, QFrame#segment {{ padding: 0; }}
    QPushButton {{ padding: 0 9px; background: transparent; border: 1px solid transparent;
                  border-radius: 6px; font-weight: 500; }}
    QPushButton#icon {{ padding: 0; }}
    QToolButton#cutMode {{ font-size: 13px; background: transparent; padding: 0;
            border: 1px solid transparent; border-radius: 5px; }}
    QToolButton#cutMode:hover {{ background: {hover}; }}
    QToolButton#cutMode:checked, QFrame#segment QPushButton:checked {{
            border: 1px solid {accent}; background: {selected}; color: {text}; }}
    QToolButton#cutMode:focus {{ border-color: {text}; }}
    QFrame#bar QPushButton#add {{ color: {accent}; border: 1px solid {accent}; font-weight: 600; }}
    QPushButton#tab, QFrame#drawer QPushButton#tab {{
        border: none; border-radius: 0; border-bottom: 3px solid transparent; padding: 2px 10px 0;
        font-weight: 500; color: {sub}; background: transparent; }}
    QPushButton#tab {{ font-size: 16px; }}
    QPushButton#tab:checked, QFrame#drawer QPushButton#tab:checked {{
        color: {text}; border-bottom: 3px solid {accent}; font-weight: 650; }}
    QPushButton#tab:hover, QPushButton#tab:focus, QFrame#drawer QPushButton#tab:hover,
    QFrame#drawer QPushButton#tab:focus {{ background: {hover}; }}
    QPushButton#anchor {{ padding: 0; border: 1px solid {sub}; border-radius: 4px; }}
    QPushButton#anchor:checked {{ background: {accent}; border: 1px solid {accent}; }}
    QTreeWidget#pieces {{ background: {field}; border: 1px solid {border}; border-radius: 6px; }}
    QTreeWidget#pieces::item {{ height: 23px; padding: 0 2px; }}
    QPushButton#outline, QFrame#zoom {{ background: {field}; border: 1px solid {border}; border-radius: 7px; }}
    QPushButton#link {{ padding: 0 3px; color: {accent}; font-size: 12px; font-weight: 600; }}
    QPushButton:hover, QPushButton#outline:hover, QPushButton#link:hover {{ background: {hover}; }}
    QPushButton:pressed, QPushButton:checked {{ background: {selected}; color: {accent}; }}
    QPushButton:focus, QPushButton#outline:focus {{ border-color: {accent}; }}
    QPushButton#action {{ color: {ink}; background: {accent}; font-size: 14px;
                         padding: 0 18px; font-weight: 650; border-radius: 7px; }}
    QPushButton#action:hover {{ background: {over}; }}
    QPushButton#action:pressed, QPushButton#action:focus {{ border: 2px solid {text}; }}
    QPushButton:disabled, QPushButton#action:disabled, QPushButton#link:disabled {{
        background: transparent; color: {sub}; }}
    QComboBox {{ padding-left: 10px; padding-right: 24px; }}
    QComboBox::drop-down {{ width: 0; border: none; }}
    QComboBox QAbstractItemView, QMenu {{ background: {field}; padding: 4px;
        selection-background-color: {selected}; border: 1px solid {border}; }}
    QMenu::item {{ padding: 7px 24px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {selected}; }}
    QMenu::separator {{ height: 1px; background: {border}; margin: 4px; }}
    QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {border}; }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {accent}; width: 14px; margin: -5px 0;
                                  border-radius: 7px; }}
    QSlider::handle:horizontal:focus {{ border: 1px solid {text}; }}
    QScrollArea {{ border: none; background: {panel}; }}
    QScrollBar:horizontal {{ height: 8px; border: none; background: transparent; }}
    QScrollBar::handle:horizontal {{ min-width: 32px; background: {border}; border-radius: 4px; }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
    QScrollBar:vertical {{ width: 7px; border: none; background: transparent; }}
    QScrollBar::handle:vertical {{ min-height: 34px; background: {border}; border-radius: 3px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QToolTip {{ color: {text}; background: {field}; border: 1px solid {border}; padding: 4px; }}
    """.format(**c)
