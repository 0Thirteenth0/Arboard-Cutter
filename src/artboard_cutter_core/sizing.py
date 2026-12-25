"""One finished size, and one bleed and overlap, for many artboards."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from .batch import validate_profile
from .crop import Crop, span
from .cuts import build_layout
from .layout import artwork_scale, format_panel_widths, parse_widths_list
from .profiles import ArtworkProfile

CLOSE = 0.002  # a file that is off by less than this was meant to have the same size


def finished_size(profile: ArtworkProfile) -> tuple[float, float] | None:
    """Width and height without bleed, or None while the typed values are incomplete."""
    try:
        widths, height = parse_widths_list(profile.panel_widths), float(profile.height_mm)
    except ValueError:
        return None
    return (sum(widths), height) if widths and min(*widths, height) > 0 else None


def same_size(one, other) -> bool:
    return bool(one and other) and all(abs(a - b) <= CLOSE * max(a, b) for a, b in zip(one, other, strict=True))


def usual_size(sizes) -> tuple[float, float] | None:
    """The size that more than half of the artboards have, or None when they are a mix."""
    sizes = list(sizes)
    best, count = None, 1
    for size in dict.fromkeys(filter(None, sizes)):
        # Between sizes that differ by a rounding error, prefer the one used most.
        near = sum(same_size(size, other) for other in sizes) + sizes.count(size) / (len(sizes) + 1)
        if near > count:
            best, count = size, near
    if best is None or int(count) * 2 <= len(sizes):
        return None
    # Pictures often miss a whole millimetre by part of a pixel.
    width, height = (float(round(side)) if abs(side - round(side)) < 0.15 else side for side in best)
    return width, height


def in_proportion(size, bleed: float, *, width: float | None = None, height: float | None = None) -> tuple[float, float]:
    """The finished size with one new side, and the other following so that the artwork keeps its shape.

    The artwork covers the bleed too, so that is scaled along.
    """
    across, down = (side + 2 * bleed for side in size)
    if width is not None:
        height = round((width + 2 * bleed) / across * down - 2 * bleed, 6)
    else:
        width = round((height + 2 * bleed) / down * across - 2 * bleed, 6)
    if not 0 < min(width, height) <= max(width, height) < float("inf"):
        raise ValueError("Too small for its bleed")
    return width, height


@dataclass(frozen=True)
class Allowance:
    """Bleed and overlap to set. None leaves what an artboard has. An empty overlap is twice its bleed."""

    on: bool | None = None
    bleed_mm: str | None = None
    overlap_mm: str | None = None
    overlap_mode: str | None = None  # Shared or Left
    overlap_marks: bool | None = None
    overlap_mark_opacity: str | None = None

    def changes(self, profile: ArtworkProfile) -> dict:
        """The fields of an artboard that get another value."""
        fields = {}
        if self.on is not None and self.on != profile.bleed_on:
            fields["bleed_on"] = self.on
        if self.overlap_marks is not None and self.overlap_marks != profile.overlap_marks:
            fields["overlap_marks"] = self.overlap_marks
        for name in ("bleed_mm", "overlap_mm", "overlap_mark_opacity"):
            value = getattr(self, name)
            if value is not None and not _same_number(value, getattr(profile, name)):
                fields[name] = value
        if self.overlap_mode is not None and _left(self.overlap_mode) != _left(profile.overlap_mode):
            fields["overlap_mode"] = self.overlap_mode
        return fields


def _left(mode: str) -> bool:
    return mode.strip().lower().startswith("left")


def _same_number(one: str, other: str) -> bool:
    try:
        return float(one) == float(other)
    except ValueError:
        return one.strip() == other.strip()


@dataclass(frozen=True)
class Resize:
    """What the new settings do to one artboard. A problem means that it stays as it is."""

    panel_widths: str = ""
    height_mm: str = ""
    size: tuple[float, float] | None = None
    stretch: float = 0.0  # how much more one side is scaled than the other, 0.01 is 1%
    changed: bool = False  # the size
    bleed: dict = field(default_factory=dict)  # the bleed and overlap fields that change
    note: str = ""
    problem: str = ""


def plan_resize(profile: ArtworkProfile, width: float | None, height: float | None,
                allowance: Allowance = Allowance()) -> Resize:
    """Set the finished size, bleed and overlap. One side left as None follows from the shape of the artwork,
    and both left as None keep the size.

    Panels keep their share of the width, as when the total width is typed for one artboard.
    """
    now = finished_size(profile)
    bleeds = allowance.changes(profile)
    profile = replace(profile, **bleeds)
    note = ""
    if profile.cuts:
        if width is not None or height is not None:
            if not (now and None not in (width, height) and same_size(now, (width, height))):
                note = "LED screen and Manual sizes are fixed"
                if not bleeds:
                    return Resize(problem=note)
        width = height = None
    keep = width is None and height is None
    source = profile.artwork_size_mm
    try:
        bleed = profile.active_bleed_mm
        if keep:
            if not now:
                return Resize(problem="Check its settings")
            width, height = now
        elif width is None or height is None:
            if not all(source):
                return Resize(problem="Original size unknown")
            # The artwork covers the bleed too.
            if height is None:
                height = round((width + 2 * bleed) * source[1] / source[0] - 2 * bleed, 6)
            else:
                width = round((height + 2 * bleed) * source[0] / source[1] - 2 * bleed, 6)
        if min(width, height) <= 0:
            return Resize(problem="Too small for its bleed")
        if keep:
            widths, panels, tall = parse_widths_list(profile.panel_widths), profile.panel_widths, profile.height_mm
        else:
            widths = [width]
            if now:
                old = parse_widths_list(profile.panel_widths)
                if len(old) > 1:
                    widths = [w / now[0] * width for w in old]
                    widths[-1] = width - sum(widths[:-1])
            panels, tall = format_panel_widths(widths), str(height).removesuffix(".0")
        values = validate_profile(replace(profile, panel_widths=panels, height_mm=tall), preview=True)
        if profile.cuts:
            build_layout(widths, height, values.bleed_mm, values.overlap_mm, values.overlap_mode, profile.cuts)
        stretch = 0.0
        if all(source):
            sx, sy, _ = artwork_scale(widths, height, bleed, *source)
            stretch = max(sx, sy) / min(sx, sy) - 1
    except (ValueError, OverflowError) as exc:
        text = str(exc)
        return Resize(problem="Check its settings" if "could not convert" in text else text)
    changed = now is None or any(abs(a - b) > 0.0005 for a, b in zip(now, (width, height), strict=True))
    return Resize(panels, tall, (width, height), stretch, changed, bleeds, note)


def plan_change(profile: ArtworkProfile, width: float | None, height: float | None,
                allowance: Allowance = Allowance(), *, keep_shape: bool = False) -> Resize:
    """Set only what is given. A side left as None stays as it is, or follows the other one to keep the shape."""
    now = finished_size(profile)
    if now and (width is None) != (height is None):
        if keep_shape:
            try:
                bleed = replace(profile, **allowance.changes(profile)).active_bleed_mm
                width, height = in_proportion(now, bleed, width=width, height=height)
            except ValueError as exc:
                return Resize(problem=str(exc))
        else:
            width, height = (old if new is None else new for new, old in zip((width, height), now, strict=True))
    return plan_resize(profile, width, height, allowance)


def cropped_size(profile: ArtworkProfile, crop: Crop | None) -> tuple[str, str]:
    """(panel widths, height) that print the kept part as large as it is now. Panels keep their share."""
    if profile.cuts:
        raise ValueError("LED screen and Manual layouts have fixed pieces. Switch to Vertical before cropping.")
    now = validate_profile(profile, preview=True)
    (across, down), (was_across, was_down) = span(crop), span(profile.crop)
    total = sum(now.widths_mm)
    # The artwork covers the bleed too.
    width = round((total + 2 * now.bleed_mm) * across / was_across - 2 * now.bleed_mm, 6)
    height = round((now.height_mm + 2 * now.bleed_mm) * down / was_down - 2 * now.bleed_mm, 6)
    if min(width, height) <= 0:
        raise ValueError("Keep more of the artwork. This is smaller than its bleed.")
    widths = [w / total * width for w in now.widths_mm]
    widths[-1] = width - sum(widths[:-1])
    panels, tall = format_panel_widths(widths), str(height).removesuffix(".0")
    validate_profile(replace(profile, crop=crop, panel_widths=panels, height_mm=tall), preview=True)
    return panels, tall
