"""One finished size for many artboards."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .batch import validate_profile
from .crop import Crop, span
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


@dataclass(frozen=True)
class Resize:
    """What a new size does to one artboard. A problem means that it keeps its size."""

    panel_widths: str = ""
    height_mm: str = ""
    size: tuple[float, float] | None = None
    stretch: float = 0.0  # how much more one side is scaled than the other, 0.01 is 1%
    changed: bool = False
    problem: str = ""


def plan_resize(profile: ArtworkProfile, width: float | None, height: float | None) -> Resize:
    """Set the finished size. A side left as None follows from the shape of the artwork.

    Panels keep their share of the width, as when the total width is typed for one artboard.
    """
    now = finished_size(profile)
    if profile.cuts:
        if now and None not in (width, height) and same_size(now, (width, height)):
            return Resize(size=now)
        return Resize(problem="LED screen and Manual sizes are fixed")
    source = profile.artwork_size_mm
    try:
        bleed = float(profile.bleed_mm)
        if width is None or height is None:
            if not all(source):
                return Resize(problem="Original size unknown")
            # The artwork covers the bleed too.
            if height is None:
                height = round((width + 2 * bleed) * source[1] / source[0] - 2 * bleed, 6)
            else:
                width = round((height + 2 * bleed) * source[0] / source[1] - 2 * bleed, 6)
        if min(width, height) <= 0:
            return Resize(problem="Too small for its bleed")
        widths = [width]
        if now:
            old = parse_widths_list(profile.panel_widths)
            if len(old) > 1:
                widths = [w / now[0] * width for w in old]
                widths[-1] = width - sum(widths[:-1])
        panels, tall = format_panel_widths(widths), str(height).removesuffix(".0")
        validate_profile(replace(profile, panel_widths=panels, height_mm=tall), preview=True)
        stretch = 0.0
        if all(source):
            sx, sy, _ = artwork_scale(widths, height, bleed, *source)
            stretch = max(sx, sy) / min(sx, sy) - 1
    except (ValueError, OverflowError) as exc:
        text = str(exc)
        return Resize(problem="Check its settings" if "could not convert" in text else text)
    return Resize(panels, tall, (width, height), stretch,
                  now is None or any(abs(a - b) > 0.0005 for a, b in zip(now, (width, height), strict=True)))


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
