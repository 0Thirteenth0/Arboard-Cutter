"""The size that a picture was saved with."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

PICTURES = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".psd", ".bmp", ".gif", ".webp")
LEAST_DPI = 72  # MuPDF takes this for a picture that has less
RESOLUTION = 1005  # Photoshop's own note of it


def resolution(image):
    """Dots per inch as saved in an open picture, or 0 when it doesn't say."""
    if image.format == "PSD":
        saved = next((data for kind, _name, data in image.resources if kind == RESOLUTION and len(data) >= 4), None)
        dpi = int.from_bytes(saved[:4], "big") / 65536 if saved else 0
        return dpi if dpi > 1 else 0
    photoshop = image.info.get("photoshop")
    saved = photoshop.get(RESOLUTION) if isinstance(photoshop, dict) else None
    dpi = float(saved["XResolution"]) if saved else float((image.info.get("dpi") or (0,))[0])
    return dpi if dpi > 1 else 0


def saved_size(path):
    """Width and height in mm of a picture with fewer dots per inch than can be read otherwise. None for other files."""
    path = Path(path)
    if path.suffix.lower() not in PICTURES:
        return None
    try:
        with Image.open(path) as image:
            dpi, dots = resolution(image), image.size
    except (OSError, ValueError):
        return None
    if not 0 < dpi < LEAST_DPI:
        return None
    size, slack = [v / dpi * 25.4 for v in dots], 2 * 25.4 / dpi
    # 1100.2 made of whole pixels was meant to be 1100.
    return tuple(float(round(v)) if all(abs(w - round(w)) <= slack for w in size) else round(v, 1) for v in size)
