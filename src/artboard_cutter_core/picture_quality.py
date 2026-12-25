"""How sharp the pictures inside an artwork are at the size they are printed."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np
import pymupdf

from .crop import WHOLE, Crop
from .units import pt_to_mm

mupdf = pymupdf.mupdf
LOW_DPI = 72  # at full size, as on the Suppliers page of Boothworks: walls are seen from a distance
# Shadows and glows are saved with few pixels on purpose, and enlarging them doesn't show.
SOFT_STEP = 24
SOFT_PIXELS = 16_000_000  # what one page may decode to find them


@dataclass(frozen=True)
class Picture:
    """One placed picture. Its sides are in millimetres and its box in shares of the page."""

    pixels: tuple[int, int]
    across: tuple[float, float]
    down: tuple[float, float]
    box: Crop

    def size_mm(self, sx: float, sy: float) -> tuple[float, float]:
        return tuple(math.hypot(x * sx, y * sy) for x, y in (self.across, self.down))

    def dpi(self, sx: float, sy: float) -> float:
        return min(n / side for n, side in zip(self.pixels, self.size_mm(sx, sy), strict=True)) * 25.4


@dataclass(frozen=True)
class LowPicture:
    dpi: float
    width_mm: float
    height_mm: float

    @property
    def blurry(self) -> bool:
        return round(self.dpi) < LOW_DPI

    @property
    def label(self) -> str:
        return f"{self.dpi:.0f} dpi" if self.dpi >= 1 else "less than 1 dpi"


class _PictureDevice(mupdf.FzDevice2):
    """Receives what MuPDF would paint, so gradients and hidden layers don't count as pictures."""

    def __init__(self):
        super().__init__()
        self.found = []
        self.soft = {}  # by address, with the image, so that its address stays its own
        self.budget = SOFT_PIXELS
        self.masks = 0
        for name in ("fill_image", "fill_image_mask", "begin_mask", "end_mask"):
            getattr(self, "use_virtual_" + name)()

    def note(self, image, ctm, alpha):
        sides = (ctm.a, ctm.b), (ctm.c, ctm.d)
        if self.masks or not alpha or min(image.w, image.h) < 1 or not all(math.hypot(*side) > 0 for side in sides):
            return
        if not self.is_soft(image):
            self.found.append(((image.w, image.h), *sides, mupdf.ll_fz_transform_rect(mupdf.fz_unit_rect, ctm)))

    def is_soft(self, image):
        key = int(image.this)
        if key not in self.soft:
            held = mupdf.FzImage(mupdf.ll_fz_keep_image(image))
            self.soft[key] = held, all(self._smooth(part) for part in (image, image.mask) if part)
        return self.soft[key][1]

    def _smooth(self, image):
        """No edges anywhere. Pictures too large to look through count as having some."""
        self.budget -= image.w * image.h
        if self.budget < 0:
            return False
        pixmap = mupdf.FzPixmap(mupdf.ll_fz_get_unscaled_pixmap_from_image(image))
        pixels = np.frombuffer(pymupdf.Pixmap(pixmap).samples, np.uint8)
        pixels = pixels.reshape(pixmap.h(), pixmap.w(), -1).astype(np.int16)
        return all(np.abs(np.diff(pixels, axis=axis)).max(initial=0) <= SOFT_STEP for axis in (0, 1))

    def fill_image(self, ctx, image, ctm, alpha, *rest):
        self.note(image, ctm, alpha)

    def fill_image_mask(self, ctx, image, ctm, space, color, alpha, *rest):
        self.note(image, ctm, alpha)

    def begin_mask(self, ctx, *rest):
        self.masks += 1

    def end_mask(self, ctx, *rest):
        self.masks -= 1


def page_pictures(page) -> tuple[Picture, ...]:
    """The caller holds the PDF lock, as for every other use of the page."""
    rect = page.rect
    if pixels := getattr(page, "pixel_size", None):  # a TIFF, or a PNG that is stored turned
        return (Picture(pixels, (pt_to_mm(rect.width), 0.0), (0.0, pt_to_mm(rect.height)), WHOLE),)
    device = _PictureDevice()
    mupdf.fz_run_page(page.this, device, mupdf.FzMatrix(), mupdf.FzCookie())
    mupdf.fz_close_device(device)
    return tuple(dict.fromkeys(
        Picture(pixels, tuple(map(pt_to_mm, across)), tuple(map(pt_to_mm, down)),
                ((box.x0 - rect.x0) / rect.width, (box.y0 - rect.y0) / rect.height,
                 (box.x1 - rect.x0) / rect.width, (box.y1 - rect.y0) / rect.height))
        for pixels, across, down, box in device.found))


def read_pictures(page) -> tuple[Picture, ...]:
    """Nothing when it can't be read. A preview or an export never fails because of it."""
    try:
        return page_pictures(page)
    except Exception:
        logging.getLogger("artboard_cutter.gui").warning("Cannot read the pictures of an artwork", exc_info=True)
        return ()


def lowest_picture(pictures, sx: float, sy: float, crop: Crop | None = None) -> LowPicture | None:
    """The picture with the fewest pixels for its printed size, of those that are printed at all."""
    left, top, right, bottom = crop or WHOLE
    shown = [p for p in pictures if min(p.box[2], right) - max(p.box[0], left) > 1e-6
             and min(p.box[3], bottom) - max(p.box[1], top) > 1e-6]
    if not shown:
        return None
    worst = min(shown, key=lambda p: p.dpi(sx, sy))
    return LowPicture(worst.dpi(sx, sy), *worst.size_mm(sx, sy))
