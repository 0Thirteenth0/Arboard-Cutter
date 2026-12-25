"""What may go wrong when an artboard is printed as it is now.

Exporting never asks about these. The canvas glows around the artboard, and its Warnings tab lists them.
Artwork that is scaled more in one direction is not among them: a typed size is meant.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf as fitz

from .batch import validate_profile
from .layout import artwork_scale
from .picture_quality import LOW_DPI, lowest_picture
from .preflight import estimate_export_job
from .profiles import ArtworkProfile

VERY_LOW_DPI = LOW_DPI // 2
NOTICES = {  # the warnings of an export estimate that are about the artwork: (title, severe)
    "joins": ("Panels without overlap", True),
    "narrow": ("Panel narrower than a pixel", True),
    "marks": ("Overlap marks missing", False),
    "sheet": ("Very large PDF page", False),
    "dpi": ("Lower DPI", False),
}


@dataclass(frozen=True)
class Issue:
    code: str  # what is remembered when it is dismissed
    title: str
    text: str
    severe: bool = False
    fixed: bool = False  # can't be dismissed, because the artboard can't be exported like this


def _why(path) -> str:
    """Why a file can't be read, and what to do about it."""
    again = "Ask the client to send it again."
    try:
        with open(path, "rb") as file:
            start = file.read(1024)
        if not start:
            return f"The file is empty. {again}"
        if b"%PDF-" not in start and str(path).lower().endswith(".ai"):
            return "Only Illustrator can read it. Save it again with Create PDF Compatible File turned on."
        if b"%PDF-" in start:
            with fitz.open(path, filetype="pdf") as document:
                if document.needs_pass:
                    return "It is locked with a password. Ask the client for an unlocked copy."
    except PermissionError:
        return "Another program is using it. Close it there, then open this job again."
    except (OSError, RuntimeError, ValueError):
        pass
    return f"It is damaged, or not what its name says. {again}"


def find_issues(profile: ArtworkProfile, pictures=(), *, unreadable=False, problem="") -> tuple[Issue, ...]:
    """Severe ones first. problem says what is wrong with a value that is still being typed."""
    if profile.validation_state == "missing":
        return (Issue("missing", "File not found", "The artwork was moved, renamed or deleted.", True, True),)
    if unreadable or profile.output_status == "Probe failed":
        return (Issue("unreadable", "Can't read the file", _why(profile.file_path), True, True),)
    found = []
    if profile.output_status == "Error":
        found.append(Issue("failed", "The last export failed", "The activity log says why.", True))
    if profile.source_changed:
        found.append(Issue("changed", "The file has changed",
                           "It was saved again after it was added. It prints as it is now, at the size set here."))
    try:
        if problem:
            raise ValueError(problem)
        values = validate_profile(profile)
        if all(profile.artwork_size_mm):
            sx, sy, _ = artwork_scale(values.widths_mm, values.height_mm, values.bleed_mm, *profile.artwork_size_mm)
            low = lowest_picture(pictures, sx, sy, profile.crop)
            if low and low.blurry:
                severe = low.dpi < VERY_LOW_DPI
                found.append(Issue(
                    "very blurry" if severe else "blurry", f"{'Very blurry' if severe else 'Blurry'} picture",
                    f"A picture prints {low.width_mm:.0f} × {low.height_mm:.0f} mm at {low.label}. "
                    f"Below {LOW_DPI} dpi it looks blurry. Ask the client for a larger one.", severe))
        estimate = estimate_export_job(
            cuts=values.cuts, widths_mm=values.widths_mm, height_mm=values.height_mm, bleed_mm=values.bleed_mm,
            overlap_mm=values.overlap_mm, overlap_mode=values.overlap_mode, dpi=values.dpi,
            color_mode=values.color_mode, export_format=values.export_format,
            preserve_vectors=values.preserve_vectors, source_size_bytes=0,
            overlap_marks=values.overlap_marks and values.overlap_mark_opacity > 0,
        )
    except (ValueError, OverflowError) as exc:
        text = str(exc)
        if "could not convert" in text:
            text = "Enter valid millimetre values for widths, height, bleed and overlap."
        found.append(Issue("settings", "Can't be exported like this", text, True, True))
    else:
        for notice in estimate.warnings:
            if notice.code in NOTICES:
                title, severe = NOTICES[notice.code]
                found.append(Issue(notice.code, title, str(notice), severe))
    return tuple(sorted(found, key=lambda issue: not issue.severe))


def live(issues, dismissed) -> list[Issue]:
    """Those that still count."""
    return [issue for issue in issues if issue.fixed or issue.code not in dismissed]


def level(issues, dismissed) -> str:
    """"severe", "warning" or nothing, for the glow around an artboard."""
    left = live(issues, dismissed)
    return "severe" if any(issue.severe for issue in left) else "warning" if left else ""
