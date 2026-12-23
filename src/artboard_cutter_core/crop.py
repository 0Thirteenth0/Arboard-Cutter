"""Show only part of the artwork, like a clipping mask. The source file and its vectors stay as they are.

A crop is (left, top, right, bottom) as shares of the visible page, from 0 to 1, measured from its
top left corner. None shows the whole page. Shares keep their meaning at every print size.
"""

from __future__ import annotations

import math

import pymupdf as fitz

Crop = tuple[float, float, float, float]
WHOLE: Crop = (0.0, 0.0, 1.0, 1.0)
_NEAR = 1e-9


def check_crop(value) -> Crop | None:
    """A crop that can be used, or None for the whole page. Raises ValueError for anything else."""
    if value is None:
        return None
    if (not isinstance(value, (list, tuple)) or len(value) != 4
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)):
        raise ValueError("The crop needs four numbers.")
    left, top, right, bottom = (min(1.0, max(0.0, float(v))) if -_NEAR < v < 1 + _NEAR else math.nan for v in value)
    if not (left < right and top < bottom):  # also False for a side outside the page
        raise ValueError("The crop must keep a part of the artwork.")
    crop = left, top, right, bottom
    return None if all(abs(a - b) < _NEAR for a, b in zip(crop, WHOLE, strict=True)) else crop


def span(crop: Crop | None) -> tuple[float, float]:
    """The kept share of the width and of the height."""
    return (1.0, 1.0) if crop is None else (crop[2] - crop[0], crop[3] - crop[1])


def crop_rect(rect: fitz.Rect, crop: Crop | None) -> fitz.Rect:
    if crop is None:
        return fitz.Rect(rect)
    return fitz.Rect(rect.x0 + crop[0] * rect.width, rect.y0 + crop[1] * rect.height,
                     rect.x0 + crop[2] * rect.width, rect.y0 + crop[3] * rect.height)


def crop_pdf_page(doc, index: int, crop: Crop | None) -> None:
    """Narrow the CropBox of an open PDF. Only the copy in memory changes, and nothing on the page does."""
    if crop is None:
        return
    page = doc.load_page(index)
    kept = crop_rect(page.rect, crop)
    if min(kept.width, kept.height) < 1:
        raise ValueError("The cropped artwork must be at least one point (0.353 mm) wide and high in its file.")
    mupdf = fitz.mupdf
    obj = mupdf.pdf_page_from_fz_page(page.this).obj()

    def box(name):
        value = mupdf.pdf_dict_gets_inheritable(obj, name)
        return fitz.Rect(mupdf.pdf_to_rect(value)).normalize() if mupdf.pdf_is_array(value) else None

    media = box("MediaBox") or fitz.Rect(0, 0, 612, 792)
    visible = box("CropBox") or media
    visible = fitz.Rect(max(media.x0, visible.x0), max(media.y0, visible.y0),
                        min(media.x1, visible.x1), min(media.y1, visible.y1))
    if visible.is_empty:
        visible = media
    left, top, right, bottom = crop
    # Shares of the box before the page is turned: from its left side, and up from its bottom.
    x0, y0, x1, y1 = {
        0: (left, 1 - bottom, right, 1 - top),
        90: (top, left, bottom, right),
        180: (1 - right, top, 1 - left, bottom),
        270: (1 - bottom, 1 - right, 1 - top, 1 - left),
    }[page.rotation % 360]
    values = (visible.x0 + x0 * visible.width, visible.y0 + y0 * visible.height,
              visible.x0 + x1 * visible.width, visible.y0 + y1 * visible.height)
    doc.xref_set_key(page.xref, "CropBox", "[" + " ".join(f"{v:.8f}" for v in values) + "]")
