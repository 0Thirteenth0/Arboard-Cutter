from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .units import fmt_mm

MAX_PANELS = 999


def check_panel_limit(count: int) -> None:
    if count > MAX_PANELS:
        raise ValueError(f"An artwork can have at most {MAX_PANELS} panels.")


def panel_width_tokens(text: str) -> list[str]:
    # Bound token creation even for pasted lists and imported job files.
    tokens = text.replace(",", " ").split(maxsplit=MAX_PANELS)
    check_panel_limit(len(tokens))
    return tokens


def format_panel_widths(widths: list[float]) -> str:
    """Serialize the measurements without rounding the saved or exported sizes."""
    return " ".join(str(width).removesuffix(".0") for width in widths)


def format_panel_label(width: float) -> str:
    """Use the same compact dimensions in the editor and activity log."""
    return f"{width:.3g}" if 0 < abs(width) < 0.001 else fmt_mm(width)


@dataclass(frozen=True)
class PanelWidthText:
    """Keep the editable millimetre labels separate from the measurements."""

    exact: str = ""
    display: str = ""
    # Each hidden measurement owns a span of the displayed text. Two equal
    # labels can carry different measurements, even for evenly split panels.
    _spans: tuple[tuple[int, int, str], ...] = ()

    @classmethod
    def from_saved(cls, text: str) -> PanelWidthText:
        try:
            widths = parse_widths_list(text)
        except ValueError:
            return cls(text, text)  # Leave an incomplete job editable.
        labels = iter(widths)
        spans = []
        offset = 0

        def compact(match):
            nonlocal offset
            label = format_panel_label(next(labels))
            if label != match[0]:
                start = match.start() + offset
                spans.append((start, start + len(label), match[0]))
                offset += len(label) - len(match[0])
            return label

        display = re.sub(r"[^,\s]+", compact, text)
        return cls(text, display, tuple(spans))

    def edited(self, text: str, *, index: int | None = None) -> PanelWidthText:
        """Apply one insertion or deletion at the entry's actual cursor index."""
        if text == self.display:
            return self
        if not self._spans:
            return PanelWidthText(text, text)

        delta = len(text) - len(self.display)
        if index is None:
            # Whole-text callers can replace an arbitrary range. Widget edits
            # always supply an index, including when labels are identical.
            index = 0
            while index < min(len(text), len(self.display)) and text[index] == self.display[index]:
                index += 1
            stop = len(self.display)
            while stop > index and stop + delta > index and text[stop + delta - 1] == self.display[stop - 1]:
                stop -= 1
        else:
            stop = index + max(0, -delta)

        spans = []
        for start, end, value in self._spans:
            if start >= stop:
                start += delta
                end += delta
            elif end > index:
                continue  # The measurement itself was edited.
            spans.append((start, end, value))
        exact = self._extract(text, spans, 0, len(text))
        return PanelWidthText(exact, text, tuple(spans))

    def selection(self, first: int, last: int) -> str:
        """Copy whole values at full precision and partial selections as shown."""
        return self._extract(self.display, self._spans, first, last)

    @staticmethod
    def _extract(text, spans, first, last):
        parts = []
        cursor = first
        for start, end, value in spans:
            if start < first or end > last:
                continue
            # A space-to-comma replacement briefly merges two labels. Keep
            # both spans but use them only when they are whole tokens again.
            if start and not (text[start - 1].isspace() or text[start - 1] == ","):
                continue
            if end < len(text) and not (text[end].isspace() or text[end] == ","):
                continue
            parts.extend((text[cursor:start], value))
            cursor = end
        parts.append(text[cursor:last])
        return "".join(parts)


@dataclass(frozen=True)
class PanelLayout:
    index: int
    outer_left: float
    outer_right: float
    content_left: float
    content_right: float
    width: float

    @property
    def outer_width(self) -> float:
        return self.outer_right - self.outer_left

    def to_legacy_dict(self) -> dict[str, float]:
        return {
            "outer_left": self.outer_left,
            "outer_right": self.outer_right,
            "content_left": self.content_left,
            "content_right": self.content_right,
            "width": self.width,
        }


def parse_widths_list(s: str) -> list[float]:
    widths = [float(c) for c in panel_width_tokens(s)]
    if any(not math.isfinite(width) for width in widths):
        raise ValueError("Panel widths must contain only finite numbers.")
    return widths


def split_last_panel_width(widths_mm: list[float] | tuple[float, ...]) -> list[float]:
    """Append one panel by splitting the last panel without changing total width."""
    check_panel_limit(len(widths_mm) + 1)
    widths = [float(w) for w in widths_mm]
    if not widths:
        raise ValueError("At least one panel width is required.")
    if any(not math.isfinite(width) or width <= 0 for width in widths):
        raise ValueError("Panel widths must contain one or more positive finite numbers.")
    half = widths[-1] * 0.5
    return widths[:-1] + [half, half]


def redistribute_panel_widths(total_width_mm: float, panel_count: int) -> list[float]:
    """Divide a content width evenly while preserving the exact floating-point total."""
    total = float(total_width_mm)
    count = int(panel_count)
    if not math.isfinite(total) or total <= 0:
        raise ValueError("Total artwork width must be a positive finite number.")
    if count < 1:
        raise ValueError("Panel count must be at least 1.")
    check_panel_limit(count)
    width = total / count
    widths = [width] * count
    # Put any floating-point remainder in the final panel so sum(widths) stays exact.
    widths[-1] = total - sum(widths[:-1])
    return widths


def add_evenly_distributed_panel(widths_mm: list[float] | tuple[float, ...]) -> list[float]:
    """Add one panel and redistribute the complete artwork width evenly."""
    check_panel_limit(len(widths_mm) + 1)
    widths = [float(width) for width in widths_mm]
    if not widths or any(not math.isfinite(width) or width <= 0 for width in widths):
        raise ValueError("Panel widths must contain one or more positive finite numbers.")
    return redistribute_panel_widths(sum(widths), len(widths) + 1)


def resize_adjacent_panel_widths(
    widths_mm: list[float] | tuple[float, ...],
    edge_index: int,
    delta_mm: float,
    *,
    min_width_mm: float = 1.0,
    clamp: bool = True,
) -> list[float]:
    """
    Move the boundary between two adjacent panels while preserving total width.

    edge_index is the zero-based internal edge between widths[edge_index] and
    widths[edge_index + 1]. Positive delta increases the left panel and
    decreases the right panel.
    """
    check_panel_limit(len(widths_mm))
    widths = [float(w) for w in widths_mm]
    if len(widths) < 2:
        raise ValueError("At least two panel widths are required.")
    if any(not math.isfinite(width) or width <= 0 for width in widths):
        raise ValueError("Panel widths must contain only positive finite numbers.")
    if edge_index < 0 or edge_index >= len(widths) - 1:
        raise IndexError("edge_index must reference an internal panel edge.")
    min_width = float(min_width_mm)
    requested_delta = float(delta_mm)
    if not math.isfinite(min_width) or not math.isfinite(requested_delta):
        raise ValueError("Panel resize values must be finite numbers.")
    min_width = max(0.01, min_width)
    left = widths[edge_index]
    right = widths[edge_index + 1]
    if min_width * 2 > left + right:
        raise ValueError("Minimum panel width is too large for this panel pair.")

    min_delta = min_width - left
    max_delta = right - min_width
    if not clamp and (requested_delta < min_delta or requested_delta > max_delta):
        return widths
    delta = min(max(requested_delta, min_delta), max_delta)
    widths[edge_index] = left + delta
    widths[edge_index + 1] = right - delta
    return widths


def compute_panel_layout(
    widths_mm: list[float] | tuple[float, ...],
    bleed_mm: float,
    overlap_mm: float,
    overlap_mode: str = "shared",
) -> tuple[list[PanelLayout], float, float]:
    """
    Build per-panel horizontal extents.

    Rules preserved from the legacy GUI:
    - bleed exists only on the outside edges of the full assembled artwork
    - shared mode: internal overlap is shared equally by neighboring panels
    - left mode: each panel after the first extends left by the full overlap
    - total width is content width plus outside bleed, not repeated per panel
    """
    check_panel_limit(len(widths_mm))
    bleed_value = float(bleed_mm)
    overlap_value = float(overlap_mm)
    if not math.isfinite(bleed_value) or not math.isfinite(overlap_value):
        raise ValueError("Bleed and overlap must be finite numbers.")
    bleed_eff = max(0.0, bleed_value)
    widths = [float(w) for w in widths_mm]
    if any(not math.isfinite(width) or width <= 0 for width in widths):
        raise ValueError("Panel widths must contain only positive finite numbers.")
    mode = (overlap_mode or "shared").strip().lower().replace(" ", "_").replace("-", "_")
    if mode in {"left", "left_overlap", "left_only"}:
        mode = "left"
    else:
        mode = "shared"

    if not widths:
        overlap_eff = max(0.0, overlap_value)
        return [], 2 * bleed_eff, overlap_eff

    overlap_eff = max(0.0, overlap_value)
    min_w = min(widths)
    if overlap_eff >= min_w:
        overlap_eff = max(0.0, min_w - 0.01)

    layout: list[PanelLayout] = []
    cursor = bleed_eff
    correction = 0.0

    for idx, width in enumerate(widths):
        content_left = cursor
        # Compensated summation keeps half-pixel cuts stable across long
        # runs while retaining a single shared coordinate at every join.
        step = width - correction
        content_right = cursor + step
        correction = (content_right - cursor) - step

        if mode == "left":
            # Left-overlap mode keeps the preceding panel's right edge at its
            # content edge. The next panel carries the entire internal overlap
            # back over the previous panel. The first panel has no overlap.
            outer_left = content_left - (bleed_eff if idx == 0 else overlap_eff)
            outer_right = content_right + (bleed_eff if idx == len(widths) - 1 else 0.0)
        else:
            overlap_half = overlap_eff * 0.5
            outer_left = content_left - (bleed_eff if idx == 0 else overlap_half)
            outer_right = content_right + (bleed_eff if idx == len(widths) - 1 else overlap_half)

        layout.append(
            PanelLayout(
                index=idx + 1,
                outer_left=max(0.0, outer_left),
                outer_right=max(outer_left, outer_right),
                content_left=content_left,
                content_right=content_right,
                width=width,
            )
        )
        cursor = content_right

    return layout, layout[-1].outer_right, overlap_eff


def artwork_scale(
    widths_mm: list[float], height_mm: float, bleed_mm: float, source_width_mm: float, source_height_mm: float
) -> tuple[float, float, bool]:
    """Scale the source to the full target, including outside bleed but not repeated seams."""
    if source_width_mm <= 0 or source_height_mm <= 0:
        raise ValueError("Source dimensions must be positive.")
    sx = (sum(widths_mm) + 2 * bleed_mm) / source_width_mm
    sy = (height_mm + 2 * bleed_mm) / source_height_mm
    if not all(math.isfinite(scale) and scale > 0 for scale in (sx, sy)):
        raise ValueError("The target scale is too small or too large to represent.")
    # Warn on every visible difference. Retain the relative check for large
    # distortions at tiny scales where both percentages round to the same text.
    return sx, sy, f"{sx:.1%}" != f"{sy:.1%}" or abs(sx / sy - 1.0) > 0.01


def compute_preview_page_height(
    total_width_mm: float,
    height_mm: float,
    bleed_mm: float,
    preserve_vectors: bool,
    fit_mode: str,
    source_width_mm: float | None,
    source_height_mm: float | None,
) -> float:
    total_width = float(total_width_mm)
    height = float(height_mm)
    bleed = float(bleed_mm)
    if any(not math.isfinite(value) for value in (total_width, height, bleed)):
        raise ValueError("Preview dimensions must be finite numbers.")
    if preserve_vectors and fit_mode == "width" and source_width_mm and source_height_mm and source_width_mm > 0:
        source_width = float(source_width_mm)
        source_height = float(source_height_mm)
        if not math.isfinite(source_width) or not math.isfinite(source_height):
            raise ValueError("Source dimensions must be finite numbers.")
        return (total_width / source_width) * source_height
    return height + 2 * max(0.0, bleed)
