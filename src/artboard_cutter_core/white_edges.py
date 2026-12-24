"""Find where the artwork starts inside white edges."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic

import numpy as np
import pymupdf as fitz

from .concurrency import PDF_OPERATION_LOCK
from .crop import Crop, check_crop, crop_rect
from .errors import ExportCancelled
from .pdf_io import checked_png_page, open_pdf_robust
from .vector_export import print_pixmap, printable_page

_WHITE = 253  # what a white margin may be after color conversion and JPEG noise
_SLOW = 1.5  # seconds after which the edges are not looked at a second time


@dataclass(frozen=True)
class _Side:
    """One edge: whether it is across or down, and whether it is at the far end."""
    axis: int
    far: bool


def _levels(page, rect, width, height):
    """How light the darkest ink of every pixel is, 255 for white."""
    pix = print_pixmap(page, matrix=fitz.Matrix(width / rect.width, height / rect.height), clip=rect,
                       colorspace=fitz.csRGB, alpha=False)
    pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * pix.n]
    return pixels.reshape(pix.height, pix.width, pix.n).min(axis=2)


def _fades(levels, side):
    """Whether the artwork only slowly gets darker from this side, so that its white belongs to it."""
    darkest, usual = levels.min(axis=side.axis), levels.mean(axis=side.axis)
    if side.far:
        darkest, usual = darkest[::-1], usual[::-1]
    first = int(np.argmax(darkest < _WHITE))
    if first + 24 >= len(usual):
        return False
    return darkest[first + 24] > 235 and usual[first + 2] - usual[first + 24] > 0.3  # a logo is dark at once


def _edge(marked, side):
    """The first line that has artwork, counted from the near end and as a share. None when all is white.

    Artwork that runs along the edge is cut just inside it, so no white line is left. A logo is kept whole.
    """
    lines = marked.mean(axis=side.axis)  # the share of each column or row that has artwork
    found = np.flatnonzero(lines)
    if not len(found):
        return None
    count = len(lines)
    first = int(found[-1] if side.far else found[0])
    step = -1 if side.far else 1
    beside = first + step
    full = lines[beside] > 0.5 if 0 <= beside < count else False
    if full:
        # A side that is not at the end of the picture has a blended line between white and artwork.
        at_end = first == (count - 1 if side.far else 0)
        return (first + side.far if at_end else beside + side.far) / count
    return (first + side.far) / count


def find_white_edges(path: Path, page_index: int = 0, *, cancelled=None) -> Crop | None:
    """The crop that leaves out white edges, or None when there are none or the page is empty."""
    def check():
        if cancelled and cancelled():
            raise ExportCancelled("Superseded.")

    path = Path(path)
    with PDF_OPERATION_LOCK, open_pdf_robust(path) as doc:
        check()
        with printable_page(doc, page_index) as (prepared, index), \
                checked_png_page(prepared.load_page(index), path, cancelled) as (page, _):
            start = monotonic()
            rect = page.rect
            scale = 1600 / max(rect.width, rect.height)
            width, height = (max(1, round(side * scale)) for side in (rect.width, rect.height))
            levels = _levels(page, rect, width, height)
            marked = levels < _WHITE
            if not marked.any():
                return None
            slow = monotonic() - start > _SLOW
            crop = []
            for side in (_Side(0, False), _Side(1, False), _Side(0, True), _Side(1, True)):
                check()
                share = float(side.far) if _fades(levels, side) else _edge(marked, side)
                count = (width, height)[side.axis]
                if share in (0.0, 1.0) or slow:
                    crop.append(share)
                    continue
                # Look again at a narrow strip around the edge, where a pixel is a small part of a millimetre.
                near, far = max(0.0, share - 3 / count), min(1.0, share + 3 / count)
                strip = (near, 0, far, 1) if side.axis == 0 else (0, near, 1, far)
                size = (96, height) if side.axis == 0 else (width, 96)
                closer = _edge(_levels(page, crop_rect(rect, strip), *size) < _WHITE, side)
                crop.append(share if closer is None else near + closer * (far - near))
    try:
        return check_crop(crop)
    except ValueError:
        return None
