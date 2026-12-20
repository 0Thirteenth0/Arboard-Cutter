"""Faint alignment ticks at the two ends of a panel join."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .cuts import EPS, CutSheet
from .layout import PanelLayout
from .units import mm_to_pt

DEFAULT_MARK_OPACITY = 20


def parse_mark_opacity(value: str | int) -> int:
    """Use whole percentages in controls, job files and export options."""
    text = str(value).strip()
    if not text.isdecimal() or len(text) > 3 or int(text) > 100:
        raise ValueError("Overlap mark opacity must be a whole number from 0 to 100%.")
    return int(text)


def mark_strokes(opacity_percent: int):
    """Width in mm, gray and alpha, with a lighter backing on dark artwork."""
    return ((0.40, 1, opacity_percent * 7 / 1000), (0.20, 0, opacity_percent / 100))


@dataclass(frozen=True)
class OverlapMarks:
    positions_mm: tuple[float, ...]
    panel_width_mm: float
    bleed_mm: float
    opacity_percent: int = DEFAULT_MARK_OPACITY
    segments: tuple[tuple[float, float, float, float], ...] = ()


def mark_length_mm(bleed_mm: float) -> float:
    return bleed_mm / 2


def cut_ticks(sheet, bleed):
    """Mark only joins reaching the artwork perimeter. Cutout and gap bleed stays clean."""
    left = sheet.content_left - sheet.outer_left
    top = sheet.content_top - sheet.outer_top
    height = sheet.content_bottom - sheet.content_top
    tick = mark_length_mm(bleed)
    for side, runs in sheet.sides.items():
        vertical = side in ("left", "right")
        size = height if vertical else sheet.width
        ends = ("top", "bottom") if vertical else ("left", "right")
        for run in runs:
            if not run.neighbor_extra:
                continue
            center = run.neighbor_extra
            if side in ("bottom", "right"):
                center = (sheet.width if vertical else height) - center
            for at_end, perpendicular in enumerate(ends):
                if perpendicular not in sheet.outer_sides:
                    continue
                if (size - run.end if at_end else run.start) > EPS:
                    continue
                if not any(s.start <= center <= s.end and s.neighbor_extra is None
                           for s in sheet.sides[perpendicular]):
                    continue
                pos = (left if vertical else top) + center
                a = (top if vertical else left) + (size + bleed if at_end else -bleed)
                b = a - tick if at_end else a + tick
                yield (pos, a, pos, b) if vertical else (a, pos, b, pos)


def panel_marks(
    panels: list[PanelLayout], index: int, bleed_mm: float, *, enabled: bool,
    opacity_percent: int = DEFAULT_MARK_OPACITY,
) -> OverlapMarks | None:
    """Locate each neighbor's cut edge on this panel, in local coordinates."""
    if not enabled or bleed_mm <= 0 or not opacity_percent:
        return None
    panel = panels[index]
    if isinstance(panel, CutSheet):
        ticks = tuple(cut_ticks(panel, bleed_mm))
        return OverlapMarks((), panel.outer_width, bleed_mm, opacity_percent, ticks) if ticks else None
    positions = []
    # In Left mode the preceding panel ends at the seam, so it never
    # extends into this panel and there is no mark on this side.
    if index > 0 and panels[index - 1].outer_right > panel.content_left:
        positions.append(panels[index - 1].outer_right - panel.outer_left)
    if index + 1 < len(panels) and panels[index + 1].outer_left < panel.content_right:
        positions.append(panels[index + 1].outer_left - panel.outer_left)
    if not positions:
        return None
    return OverlapMarks(tuple(positions), panel.outer_width, bleed_mm, opacity_percent)


def check_height_fit_marks(panels: list[PanelLayout], bleed_mm: float, artwork_width_pt: float) -> None:
    """A centered partial crop would shift the artwork away from its neighbor."""
    if len(panels) < 2 or not panel_marks(panels, 0, bleed_mm, enabled=True):
        return
    required = mm_to_pt(panels[-1].outer_right)
    # MuPDF exposes page dimensions as single-precision floats.
    if artwork_width_pt < required and not math.isclose(artwork_width_pt, required, rel_tol=2e-7):
        raise ValueError(
            "Overlap marks cannot align a centered partial panel. "
            "Use stretch or fit to width, or reduce the panel widths."
        )


def _segments_pt(marks: OverlapMarks, height_pt: float):
    if marks.segments:
        return
    if 2 * mm_to_pt(marks.bleed_mm) >= height_pt:
        raise ValueError(
            "Overlap marks need a finished area between the top and bottom bleed. "
            "Reduce the bleed or increase the fitted page height."
        )
    length = mm_to_pt(mark_length_mm(marks.bleed_mm))
    for position in marks.positions_mm:
        x = mm_to_pt(position)
        yield x, 0, length
        yield x, height_pt - length, height_pt


def draw_pdf_marks(page, marks: OverlapMarks | None) -> bytes | None:
    """Append an independent overlay to a fresh, single-artwork output page."""
    states, commands = pdf_mark_commands(marks, page.rect.height)
    if not commands:
        return None
    # Shape.finish can map 0.7% and 1% to the same graphics-state name.
    # Use the same distinct graphics states and commands as the native writer.
    doc = page.parent
    kind, ref = doc.xref_get_key(page.xref, "Resources")
    if kind == "xref":
        doc.xref_set_key(int(ref.split()[0]), "ExtGState", states)
    else:
        doc.xref_set_key(page.xref, "Resources/ExtGState", states)
    stream = doc.get_new_xref()
    doc.update_object(stream, "<<>>")
    doc.update_stream(stream, commands)
    contents = " ".join(f"{xref} 0 R" for xref in (*page.get_contents(), stream))
    doc.xref_set_key(page.xref, "Contents", f"[{contents}]")
    return commands


def pdf_mark_commands(marks: OverlapMarks | None, height_pt: float) -> tuple[str, bytes]:
    """Return the graphics-state dictionary and overlay for all PDF writers."""
    if not marks:
        return "", b""
    # The top and bottom segments are symmetric in native PDF coordinates.
    lines = "".join(
        f"{x:.8f} {start:.8f} m {x:.8f} {end:.8f} l\n"
        for x, start, end in _segments_pt(marks, height_pt)
    )
    if marks.segments:
        lines = "".join(
            f"{mm_to_pt(x):.8f} {height_pt-mm_to_pt(y):.8f} m "
            f"{mm_to_pt(r):.8f} {height_pt-mm_to_pt(b):.8f} l\n"
            for x, y, r, b in marks.segments
        )
    if not lines:
        return "", b""
    states = []
    commands = []
    for i, (width, gray, opacity) in enumerate(mark_strokes(marks.opacity_percent)):
        states.append(f"/Mark{i} << /Type /ExtGState /CA {opacity} >>")
        commands.append(f"q /Mark{i} gs {gray} G {mm_to_pt(width):.8f} w 0 J\n{lines}S\nQ\n")
    return "<< " + " ".join(states) + " >>", "".join(commands).encode("ascii")


def unmarked_rows(ranges, *, jpeg: bool):
    """The same paint-free region for checking the source and the encoded result."""
    top, bottom = ranges[0][1], ranges[1][0]
    if jpeg:
        return (top + 7) // 8 * 8, bottom // 8 * 8
    return top, bottom


def raster_mark_ranges(bleed_mm: float, height_mm: float, height: int, *, jpeg: bool):
    """Keep even the encoder's block boundaries outside the finished artwork."""
    bleed_rows = math.floor(height * (bleed_mm / height_mm) + 1e-9)
    if bleed_rows < (8 if jpeg else 1) or 2 * bleed_rows >= height:
        return ()
    rows = max(1, math.floor(height * (mark_length_mm(bleed_mm) / height_mm) + 0.5 + 1e-9))
    ranges = ((0, rows), (height - rows, height))
    # JPEG 4:4:4 changes full 8x8 blocks. The bottommost block may be
    # partial. Never silently shorten just one end of an alignment pair.
    top_end, bottom_start = unmarked_rows(ranges, jpeg=jpeg)
    if top_end > bleed_rows or bottom_start < height - bleed_rows:
        return ()
    return ranges


def raster_mark_boxes(marks: OverlapMarks | None, width: int, ranges, *, positions_px=None):
    """Locate each tick on the panel's final pixel grid."""
    if not marks or not ranges:
        return ()
    scale = width / marks.panel_width_mm
    centers = sorted(positions_px if positions_px is not None else (p * scale for p in marks.positions_mm))
    boxes = []
    for thickness, gray, opacity in mark_strokes(marks.opacity_percent):
        pixels = max(2 if gray else 1, round(thickness * scale))
        # An unusually narrow middle panel can put two marks on the same
        # pixels. Apply each ink pass just once, as in a stroked PDF path.
        previous_right = 0
        for position in centers:
            # A subpixel overlap can put the center on the outer boundary.
            # Keep at least one ink pixel on the sheet, even for odd strokes.
            x0 = min(width - 1, round(position - pixels / 2))
            left, right = max(previous_right, x0), min(width, x0 + pixels)
            if right <= left:
                continue
            previous_right = right
            for start, end in ranges:
                boxes.append(((left, start, right, end), gray, opacity))
    return tuple(boxes)


def paint_raster_marks(image, boxes, *, row0=0):
    """Blend only the part of each tick in this RGB or CMYK output band."""
    from PIL import Image

    for (left, top, right, bottom), gray, opacity in boxes:
        top = max(0, top - row0)
        bottom = min(image.height, bottom - row0)
        if top >= bottom or left >= right:
            continue
        ink = (0, 0, 0, 255 * (1 - gray)) if image.mode == "CMYK" else (255 * gray,) * 3
        mask = Image.new("L", (right - left, bottom - top), round(opacity * 255))
        image.paste(ink, (left, top, right, bottom), mask)
