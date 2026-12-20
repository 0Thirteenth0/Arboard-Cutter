"""Compile the editable application glyph into PNG and multi-resolution Windows icons."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ASSETS = Path(__file__).resolve().parents[1] / "assets"
DEFAULT = "ivory-fold"
DESIGNS = ("wave", "fold", "cut", DEFAULT)
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def make_icon(size: int = 1024, design: str = DEFAULT) -> Image.Image:
    if design == DEFAULT:
        source = ASSETS / "artboard_cutter_icon.png"
        surface = QImage(str(source))
        if surface.isNull() or surface.width() != surface.height():
            raise ValueError(f"Invalid icon source: {source}")
    else:
        source = ASSETS / "brand" / f"{design}.svg"
        renderer = QSvgRenderer(source.read_bytes())
        if not renderer.isValid():
            raise ValueError(f"Invalid icon source: {source}")
        # Supersample at an integer multiple of each Windows display size.
        side = size * (8 if size < 128 else 3)
        surface = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        surface.fill(Qt.GlobalColor.transparent)
        with QPainter(surface) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(painter)
    rgba = surface.scaled(size, size, mode=Qt.TransformationMode.SmoothTransformation)
    rgba = rgba.convertToFormat(QImage.Format.Format_RGBA8888)
    return Image.frombytes("RGBA", (size, size), rgba.constBits().tobytes())


def compile_icon(folder: Path, design: str, name: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if folder != ASSETS:
        make_icon(design=design).save(folder / f"{name}_icon.png")
    frames = [make_icon(side, design) for side in SIZES]
    frames[-1].save(folder / f"{name}.ico", sizes=[f.size for f in frames], append_images=frames[:-1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variants", type=Path, help="Write each candidate to this folder without changing the app.")
    args = parser.parse_args()
    if args.variants:
        for design in DESIGNS:
            compile_icon(args.variants, design, design)
    else:
        compile_icon(ASSETS, DEFAULT, "artboard_cutter")


if __name__ == "__main__":
    main()
