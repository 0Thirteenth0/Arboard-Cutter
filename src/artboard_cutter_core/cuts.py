"""Two-dimensional finished pieces, measured from the top left inside the outside bleed."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import groupby

from .layout import PanelLayout, check_panel_limit, compute_panel_layout
from .units import mm_to_pt

EPS = 1e-7  # mm, only for floating point noise at abutting edges


@dataclass(frozen=True)
class Piece:
    x: float
    y: float
    width: float
    height: float
    group: int = 1
    anchor: int = 0  # row-major, 0 = top left, 8 = bottom right

    def __post_init__(self):
        if any(
            type(v) not in (int, float) or not math.isfinite(v)
            for v in (self.x, self.y, self.width, self.height, self.right, self.bottom)
        ):
            raise ValueError("Piece dimensions must be finite numbers.")
        if min(self.width, self.height) <= EPS or min(self.x, self.y) < -EPS:
            raise ValueError("Enter a positive size and non-negative position.")
        if type(self.anchor) is not int or not 0 <= self.anchor <= 8:
            raise ValueError("Invalid reference point.")
        if type(self.group) is not int or self.group < 1:
            raise ValueError("Invalid panel number.")

    @property
    def right(self):
        return self.x + self.width

    @property
    def bottom(self):
        return self.y + self.height

    def resize(self, width, height):
        return replace(
            self,
            x=self.x + (self.width - width) * (self.anchor % 3) / 2,
            y=self.y + (self.height - height) * (self.anchor // 3) / 2,
            width=width,
            height=height,
        )


@dataclass(frozen=True)
class Cuts:
    """An LED opening or ordered manual leaves. None on a job means conventional vertical cuts."""

    screen: Piece | None = None
    pieces: tuple[Piece, ...] = ()

    def __post_init__(self):
        if bool(self.screen) == bool(self.pieces):
            raise ValueError("Choose either an LED opening or manual panels.")
        check_panel_limit(len(self.pieces))
        last = 0
        for p in self.pieces:
            if p.group not in (last, last + 1):
                raise ValueError("Panel groups must be consecutive.")
            last = p.group

    @classmethod
    def from_job(cls, data):
        if not isinstance(data, dict) or set(data) != {"screen", "pieces"} or not isinstance(data["pieces"], list):
            raise ValueError("Invalid cut layout.")
        check_panel_limit(len(data["pieces"]))
        screen = data["screen"]
        return cls(Piece(**screen) if screen is not None else None, tuple(Piece(**p) for p in data["pieces"]))

    @property
    def count(self):
        return 4 if self.screen else len(self.pieces)

    def leaves(self, width, height):
        s = self.screen
        if s is None:
            return self.pieces
        if min(s.x, s.y, width - s.right, height - s.bottom) <= EPS:
            raise ValueError("Leave room for a printed panel on all four sides of the LED screen.")
        return (
            Piece(0, 0, s.x, height),
            Piece(s.x, 0, s.width, s.y, 2),
            Piece(s.x, s.bottom, s.width, height - s.bottom, 2, 6),
            Piece(s.right, 0, width - s.right, height, 3, 2),
        )

    def changed(self, index, piece):
        if self.screen:
            return Cuts(screen=piece)
        return Cuts(pieces=self.pieces[:index] + (piece,) + self.pieces[index + 1 :])

    def split(self, index, count, *, horizontal):
        """Divide one leaf into rows in the same group or create a new vertical panel."""
        check_panel_limit(len(self.pieces) + count - 1)
        if count < 2:
            raise ValueError("Use at least two pieces.")
        p = self.pieces[index]
        before, after = self.pieces[:index], self.pieces[index + 1 :]
        if horizontal:
            step = p.height / count
            new = tuple(replace(p, y=p.y + i * step, height=step) for i in range(count))
        else:
            if any(q.group == p.group for q in (*before, *after)):
                raise ValueError("Select an undivided panel to add a column.")
            step = p.width / count
            new = tuple(replace(p, x=p.x + i * step, width=step, group=p.group + i) for i in range(count))
            after = tuple(replace(q, group=q.group + count - 1) for q in after)
        return Cuts(pieces=before + new + after)

    def remove(self, index):
        remaining = self.pieces[:index] + self.pieces[index + 1 :]
        return Cuts(
            pieces=tuple(
                replace(p, group=i)
                for i, (_, group) in enumerate(groupby(remaining, lambda p: p.group), 1)
                for p in group
            )
        )


def panel_labels(pieces):
    labels = []
    for number, group in groupby(pieces, lambda p: p.group):
        count = len(list(group))
        labels.extend(str(number) if count == 1 else f"{number}-{i + 1}" for i in range(count))
    return labels


@dataclass(frozen=True)
class SheetSide:
    """One allowance for the complete side, with actual seam ends for marks."""

    extra: float
    neighbor_extra: float | None = None  # None means bleed. Zero is a one-sided join.
    joined_start: bool = False
    joined_end: bool = False


@dataclass(frozen=True)
class CutSheet(PanelLayout):
    outer_top: float
    outer_bottom: float
    content_top: float
    content_bottom: float
    sides: dict[str, SheetSide]
    outer_sides: frozenset[str]
    trim: tuple[float, float, float, float]

    @property
    def outer_height(self):
        return self.outer_bottom - self.outer_top


def _contacts(pieces, width, height, bleed, overlap, left):
    """A positive length of contact makes the whole side a seam, even across gaps."""
    sides = [dict.fromkeys(("left", "right", "top", "bottom"), SheetSide(bleed)) for _ in pieces]
    early, late = (0, overlap) if left else (overlap / 2, overlap / 2)

    def touch(i, side, start, end, extra, neighbor):
        previous = sides[i][side]
        length = pieces[i].height if side in ("left", "right") else pieces[i].width
        sides[i][side] = SheetSide(extra, neighbor, previous.joined_start or start <= EPS,
                                   previous.joined_end or end >= length - EPS)

    def join(i, j, start, end, vertical):
        a, b = pieces[i], pieces[j]
        if vertical:
            limit, first, second, ai, bj = min(a.width, b.width), "right", "left", a.y, b.y
        else:
            limit, first, second, ai, bj = min(a.height, b.height), "bottom", "top", a.x, b.x
        if overlap >= limit:
            raise ValueError(f"Overlap must be smaller than the adjoining panel dimension ({limit:g} mm).")
        touch(i, first, start - ai, end - ai, early, late)
        touch(j, second, start - bj, end - bj, late, early)

    # Sweep along the more finely divided axis. A stack of 999 rows should
    # only compare consecutive rows while dragging a horizontal divider.
    by_x = sum(p.width / width for p in pieces) <= sum(p.height / height for p in pieces)
    active = []
    for j in sorted(range(len(pieces)), key=lambda k: pieces[k].x if by_x else pieces[k].y):
        b = pieces[j]
        if b.right > width + EPS or b.bottom > height + EPS:
            raise ValueError(f"Piece {j + 1} extends beyond the artwork.")
        if by_x:
            active = [i for i in active if pieces[i].right >= b.x - EPS]
        else:
            active = [i for i in active if pieces[i].bottom >= b.y - EPS]
        for i in active:
            a = pieces[i]
            x0, x1 = max(a.x, b.x), min(a.right, b.right)
            y0, y1 = max(a.y, b.y), min(a.bottom, b.bottom)
            if x1 - x0 > EPS and y1 - y0 > EPS:
                raise ValueError(f"Pieces {i + 1} and {j + 1} intersect. Align their edges or leave a gap.")
            if y1 - y0 > EPS and x1 >= x0 - EPS:
                first, second = (i, j) if a.x < b.x else (j, i)
                join(first, second, y0, y1, True)
            elif x1 - x0 > EPS and y1 >= y0 - EPS:
                upper, lower = (i, j) if a.y < b.y else (j, i)
                join(upper, lower, x0, x1, False)
        active.append(j)
    return sides


def _sheet(index, p, sides, bleed, width, height):
    extra = {side: edge.extra for side, edge in sides.items()}
    # The PDF trim includes overlap. Only completely exposed sides have bleed.
    trim = {side: mm_to_pt(bleed) if edge.neighbor_extra is None else 0 for side, edge in sides.items()}
    l, t = extra["left"], extra["top"]
    w, h = l + p.width + extra["right"], t + p.height + extra["bottom"]
    # The opening removes finished pieces only. Fill the complete rectangular
    # sheet from the source, even where a join ends partway along an edge.
    x, y = p.x + bleed, p.y + bleed
    # The perimeter belongs to the full artwork, even when every manual piece is inset.
    distances = {"left": p.x, "top": p.y, "right": width - p.right, "bottom": height - p.bottom}
    return CutSheet(
        index,
        x - l,
        x + p.width + extra["right"],
        x,
        x + p.width,
        p.width,
        y - t,
        y + p.height + extra["bottom"],
        y,
        y + p.height,
        sides,
        frozenset(side for side, gap in distances.items() if abs(gap) <= EPS),
        (trim["left"], trim["bottom"], mm_to_pt(w) - trim["right"], mm_to_pt(h) - trim["top"]),
    )


def build_layout(widths, height, bleed, overlap, method, cuts=None):
    if cuts is None:
        return compute_panel_layout(widths, bleed, overlap, method)
    width = sum(widths)
    if (
        not all(math.isfinite(n) for n in (width, height, bleed, overlap))
        or min(width, height) <= 0
        or min(bleed, overlap) < 0
    ):
        raise ValueError("Enter a valid size and non-negative bleed and overlap.")
    pieces = cuts.leaves(width, height)
    joins = _contacts(pieces, width, height, bleed, overlap, method.lower().startswith("left"))
    sheets = [
        _sheet(i, p, contacts, bleed, width, height)
        for i, (p, contacts) in enumerate(zip(pieces, joins, strict=True), 1)
    ]
    return sheets, width + 2 * bleed, overlap
