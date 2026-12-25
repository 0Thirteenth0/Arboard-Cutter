"""Colors, type and icons, the same as in Boothworks.

The grays have no color in them, so that they don't change how artwork beside them looks.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

FOLDER = Path(__file__).resolve().parent

# From dark to light.
RAIL = "#121212"  # the bar with the pages
FIELD = "#141414"  # what is typed in, and lists
CANVAS = "#181818"  # around artwork
WINDOW = "#1c1c1c"
RULER = "#202020"
BAR = "#222222"
POPUP = "#282828"
BUTTON = "#303030"
BORDER = "#333333"
HOVER = "#3c3c3c"
CHOSEN = "#3f3f3f"  # a row in a list
EDGE = "#454545"
ON = "#4b4b4b"  # a button that is switched on
DIM = "#7e7e7e"  # what can't be used now
MUTED = "#a8a8a8"
TEXT = "#ededed"
STRONG = "#ffffff"

INK = "#141414"  # on a page's color
PLAIN = "#dcdcdc"  # instead of a page's color, where no page is meant
SELECT = "#3d8bff"  # what is selected on artwork
GOOD = "#1f8a53"
WARNING = "#ffd38a"

PAGES = {"artboard": "#4fd0bd"}
# Barlow has no Chinese or Korean. Windows has both of these.
FAMILIES = ("Barlow", "Microsoft YaHei UI", "Malgun Gothic", "Segoe UI")
SIZE = 14


@lru_cache(maxsize=1)
def _load_fonts():
    for path in sorted((FOLDER / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))


def font(size=SIZE):
    _load_fonts()
    made = QFont()
    made.setFamilies(FAMILIES)
    made.setPixelSize(size)
    return made


def _picture(file, color, size, room=0, tile=None):
    """An SVG drawn in one color. room is left free around it, and tile is the color of a rounded square behind it."""
    picture = QPixmap(size * 3, size * 3)
    picture.fill(Qt.GlobalColor.transparent)
    p = QPainter(picture)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(3, 3)
    if tile:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(tile))
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.26, size * 0.26)
    svg = file.read_text(encoding="utf-8").replace("currentColor", color)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(room, room, size - 2 * room, size - 2 * room))
    p.end()
    picture.setDevicePixelRatio(3)
    return picture


def with_off(pixmap):
    """An icon that is faint while its button is off. Qt itself leaves a light icon nearly as light."""
    faint = QPixmap(pixmap.size())
    faint.setDevicePixelRatio(pixmap.devicePixelRatio())
    faint.fill(Qt.GlobalColor.transparent)
    p = QPainter(faint)
    p.setOpacity(0.35)
    p.drawPixmap(0, 0, pixmap)
    p.end()
    made = QIcon(pixmap)
    made.addPixmap(faint, QIcon.Mode.Disabled)
    return made


@lru_cache(maxsize=256)
def icon(name, color=TEXT, size=20):
    """One of the drawings in the icons folder."""
    return with_off(_picture(FOLDER / "icons" / f"{name}.svg", color, size))
