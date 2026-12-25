"""Match the page being exported to the source shown in the queue."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .artwork_colors import ArtworkColors
from .concurrency import PDF_OPERATION_LOCK
from .pdf_io import open_pdf_robust
from .picture_quality import Picture, read_pictures
from .units import pt_to_mm


def source_stamp(path: Path) -> str:
    """Cheap preview metadata. Preflight also reads the complete file."""
    info = path.stat()
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def _fingerprint(path: Path, check_cancelled) -> str:
    with path.open("rb") as handle:
        if check_cancelled is None:
            digest = hashlib.file_digest(handle, "sha256")
        else:
            digest = hashlib.sha256()
            while block := handle.read(1024 * 1024):
                check_cancelled()
                digest.update(block)
    return digest.hexdigest()


def source_revision(path: Path, *, check_cancelled=None) -> str:
    """Fingerprint the actual bytes once per source during import or preflight."""
    stamp = source_stamp(path)
    digest = _fingerprint(path, check_cancelled)
    check_source(path, stamp, check_content=False)
    return f"{stamp}|{digest}"


def merge_revision(previous: str, current: str) -> tuple[str, bool]:
    """Preserve the stronger version when preflight and a preview arrive out of order."""
    old_stamp, _, old_digest = previous.partition("|")
    stamp, _, digest = current.partition("|")
    if old_stamp != stamp:
        return current, bool(previous)
    if not digest:
        return previous, False
    return current, bool(old_digest and old_digest != digest)


def check_source(path: Path, expected: str, *, check_content=True, check_cancelled=None) -> None:
    # Older saved jobs only carry the metadata part. Preflight upgrades them
    # to a full fingerprint before handing an approved plan to a writer.
    stamp, _, digest = expected.partition("|")
    matches = source_stamp(path) == stamp
    if matches and check_content and digest:
        matches = _fingerprint(path, check_cancelled) == digest and source_stamp(path) == stamp
    if not matches:
        raise RuntimeError(f"Source changed during processing. Review the new artwork and retry: {path}")


@dataclass(frozen=True)
class SourcePage:
    revision: str
    width_mm: float
    height_mm: float
    page_count: int
    colors: ArtworkColors | None = None  # read with the preview only
    pictures: tuple[Picture, ...] = ()

    @classmethod
    def from_page(cls, revision, page, page_count):
        rect = page.rect
        return cls(revision, pt_to_mm(rect.width), pt_to_mm(rect.height), page_count,
                   pictures=read_pictures(page))


@dataclass(eq=False)
class PreviewRequest:
    iid: str
    path: Path
    page_index: int
    source: SourcePage | None = None


def inspect_sources(jobs, check_cancelled):
    """Read each document once. Job metadata saved to disk may be out of date."""
    pages = {}
    groups = {}
    for job in jobs:
        groups.setdefault(job.source_path, []).append(job)
    for path, group in groups.items():
        check_cancelled()
        try:
            revision = source_revision(path, check_cancelled=check_cancelled)
        except FileNotFoundError:
            # Include the missing path in the GUI's batch validation.
            continue
        with PDF_OPERATION_LOCK, open_pdf_robust(path) as doc:
            for job in group:
                check_cancelled()
                if job.page_index >= doc.page_count:
                    raise ValueError(f"{path.name} no longer contains page {job.page_index + 1}. Reimport the artwork.")
                pages[job.iid] = SourcePage.from_page(revision, doc.load_page(job.page_index), doc.page_count)
        check_source(path, revision, check_content=False)
    return pages
