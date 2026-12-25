"""Which color modes an artwork file really uses, read without drawing or converting it."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

mupdf = pymupdf.mupdf
PICTURES = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
# Boothworks' home page names the modes of pictures the same way.
PICTURE_MODES = {"CMYK": "CMYK", "L": "Gray", "1": "Gray", "I;16": "Gray"}
ORDER = ("CMYK", "RGB", "Lab", "Gray")
CHECK_EVERY = 2000


@dataclass(frozen=True)
class ArtworkColors:
    modes: tuple[str, ...] = ()
    spots: tuple[str, ...] = ()

    @property
    def mixed(self) -> bool:
        """Gray beside another mode is ordinary black text, not a mix."""
        return len(set(self.modes) - {"Gray"}) > 1

    @property
    def label(self) -> str:
        names = [m for m in self.modes if m != "Gray"] or list(self.modes)
        if self.spots:
            names.append("spot")
        return " + ".join(names) or "No color"

    @property
    def details(self) -> str:
        text = "The color mode saved in the artwork file. Exporting does not change the file."
        if self.mixed:
            text = f"This artwork mixes {' and '.join(m for m in self.modes if m != 'Gray')}.\n{text}"
        if self.spots:
            text += "\nSpot colors: " + ", ".join(self.spots)
        return text


class _ColorDevice(mupdf.FzDevice2):
    """Receives what MuPDF would paint. Unused swatches and hidden layers never arrive here."""

    def __init__(self, cookie, cancelled):
        super().__init__()
        self.cookie, self.cancelled = cookie, cancelled
        self.known = {}  # keeps each color space alive, so that its address stays its own
        self.modes, self.spots = set(), set()
        self.masks = self.count = 0
        for name in ("fill_path", "stroke_path", "fill_text", "stroke_text", "fill_shade", "fill_image",
                     "fill_image_mask", "begin_mask", "end_mask"):
            getattr(self, "use_virtual_" + name)()

    def note(self, space):
        self.count += 1
        if self.cancelled and self.count % CHECK_EVERY == 0 and self.cancelled():
            self.cookie.set_abort()
        # The gray inside a soft mask is transparency, not ink.
        if self.masks or not space or int(space.this) in self.known:
            return
        held = mupdf.FzColorspace(mupdf.ll_fz_keep_colorspace(space))
        self.known[int(space.this)] = held
        if mupdf.fz_colorspace_is_indexed(held):
            held = mupdf.fz_base_colorspace(held)
        if mupdf.fz_colorspace_is_device_n(held):
            inks = {mupdf.fz_colorspace_colorant(held, i) for i in range(mupdf.fz_colorspace_n(held))}
            process = inks & {"Cyan", "Magenta", "Yellow", "Black"}
            if process:
                self.modes.add("CMYK")
            self.spots |= inks - process - {"All", "None"}
        elif mupdf.fz_colorspace_is_cmyk(held):
            self.modes.add("CMYK")
        elif mupdf.fz_colorspace_is_gray(held):
            self.modes.add("Gray")
        elif mupdf.fz_colorspace_is_lab(held) or mupdf.fz_colorspace_is_lab_icc(held):
            self.modes.add("Lab")
        else:
            self.modes.add("RGB")

    def fill_path(self, ctx, path, even_odd, ctm, space, *rest):
        self.note(space)

    def stroke_path(self, ctx, path, stroke, ctm, space, *rest):
        self.note(space)

    def fill_text(self, ctx, text, ctm, space, *rest):
        self.note(space)

    def stroke_text(self, ctx, text, stroke, ctm, space, *rest):
        self.note(space)

    def fill_shade(self, ctx, shade, *rest):
        self.note(shade.colorspace)

    def fill_image(self, ctx, image, *rest):
        self.note(image.colorspace)

    def fill_image_mask(self, ctx, image, ctm, space, *rest):
        self.note(space)

    def begin_mask(self, ctx, *rest):
        self.masks += 1

    def end_mask(self, ctx, *rest):
        self.masks -= 1


def page_colors(page, cancelled=None) -> ArtworkColors:
    """The caller holds the PDF lock, as for every other use of the page."""
    cookie = mupdf.FzCookie()
    device = _ColorDevice(cookie, cancelled)
    mupdf.fz_run_page(page.this, device, mupdf.FzMatrix(), cookie)
    mupdf.fz_close_device(device)
    return ArtworkColors(tuple(m for m in ORDER if m in device.modes), tuple(sorted(device.spots)))


def picture_colors(path: Path, index: int = 0) -> ArtworkColors:
    with Image.open(path) as image:
        if index:
            image.seek(index)
        return ArtworkColors((PICTURE_MODES.get(image.mode, "RGB"),))


def read_colors(path: Path, page, index: int = 0, cancelled=None) -> ArtworkColors | None:
    """None when the file doesn't say. A preview never fails because of it."""
    try:
        if path.suffix.lower() in PICTURES:
            return picture_colors(path, index)
        return page_colors(page, cancelled)
    except Exception:
        logging.getLogger("artboard_cutter.gui").warning("Cannot read the color mode of %s", path, exc_info=True)
        return None
