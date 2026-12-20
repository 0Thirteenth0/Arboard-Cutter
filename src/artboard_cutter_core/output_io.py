from __future__ import annotations

import hashlib
import os
import re
import stat
import uuid
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from .errors import ExportCancelled
from .layout import check_panel_limit
from .source_state import check_source


class OutputConflictError(RuntimeError):
    """Raised when an export would overwrite files without permission."""


def normalized_extension(export_fmt: str, preserve_vectors: bool = False) -> str:
    if preserve_vectors:
        return "pdf"
    value = (export_fmt or "pdf").strip().lower()
    if value == "jpeg":
        return "jpg"
    if value == "tiff":
        return "tif"
    if value not in {"pdf", "jpg", "tif"}:
        raise ValueError(f"Unsupported export format: {export_fmt}")
    return value


def build_output_paths(
    output_root: Path,
    base_name: str,
    panel_count: int,
    export_fmt: str,
    *,
    preserve_vectors: bool = False,
) -> list[Path]:
    if panel_count < 1:
        raise ValueError("At least one output panel is required.")
    check_panel_limit(panel_count)
    extension = normalized_extension(export_fmt, preserve_vectors)
    root = Path(output_root)
    return [root / f"{base_name}_{index}.{extension}" for index in range(1, panel_count + 1)]


def find_stale_panel_outputs(output_paths: list[Path]) -> list[Path]:
    """Find numbered sibling panel files not present in the planned output set."""
    if not output_paths:
        return []
    first = output_paths[0]
    match = re.match(r"^(.*)_1(\.[^.]+)$", first.name, flags=re.IGNORECASE)
    if not match or not first.parent.exists():
        return []
    prefix, suffix = match.groups()
    pattern = re.compile(rf"^{re.escape(prefix)}_[1-9][0-9]*{re.escape(suffix)}$", re.IGNORECASE)
    planned = {os.path.normcase(str(path.resolve())) for path in output_paths}
    stale = []
    for candidate in first.parent.iterdir():
        if candidate.is_file() and pattern.match(candidate.name):
            key = os.path.normcase(str(candidate.resolve()))
            if key not in planned:
                stale.append(candidate)
    return sorted(stale, key=lambda path: path.name.casefold())


def find_duplicate_paths(paths: list[Path]) -> list[Path]:
    seen: dict[str, Path] = {}
    duplicates: list[Path] = []
    for path in paths:
        key = os.path.normcase(str(path.resolve()))
        if key in seen:
            duplicates.append(path)
        else:
            seen[key] = path
    return duplicates


@dataclass(frozen=True)
class FileRevision:
    path: Path
    identity: tuple[int, int]
    size: int
    modified_ns: int
    digest: bytes | None = None

    @classmethod
    def read(cls, path: Path, *, fingerprint: bool = True, check_cancelled=None) -> FileRevision | None:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            raise OutputConflictError(f"Cannot replace a link, directory or special file: {path}")
        digest = None
        if fingerprint:
            with path.open("rb") as handle:
                if check_cancelled is None:
                    digest = hashlib.file_digest(handle, "sha256").digest()
                else:
                    hasher = hashlib.sha256()
                    while block := handle.read(1024 * 1024):
                        check_cancelled()
                        hasher.update(block)
                    digest = hasher.digest()
        return cls(path, (info.st_dev, info.st_ino), info.st_size, info.st_mtime_ns, digest)

    def matches(self, path: Path, *, check_content: bool = True, check_cancelled=None) -> bool:
        current = self.read(
            path, fingerprint=check_content and self.digest is not None, check_cancelled=check_cancelled,
        )
        return current is not None and (not check_content or current.digest == self.digest) and (
            current.identity, current.size, current.modified_ns
        ) == (self.identity, self.size, self.modified_ns)


@dataclass(frozen=True)
class OutputPlan:
    """The exact files shown for approval, including the revisions seen at preflight."""

    final_paths: tuple[Path, ...]
    existing: tuple[FileRevision, ...]
    stale: tuple[FileRevision, ...]
    source: tuple[Path, str] | None = None
    icc_profile_bytes: bytes | None = field(default=None, repr=False)

    @classmethod
    def capture(cls, paths: list[Path], *, cleanup_stale: bool, check_cancelled=None) -> OutputPlan:
        stale = find_stale_panel_outputs(paths) if cleanup_stale else []

        def capture_files(files):
            for path in files:
                if check_cancelled:
                    check_cancelled()
                if rev := FileRevision.read(path, check_cancelled=check_cancelled):
                    yield rev

        return cls(tuple(paths), tuple(capture_files(paths)), tuple(capture_files(stale)))

    @property
    def targets(self) -> tuple[Path, ...]:
        return self.final_paths + tuple(rev.path for rev in self.stale)

    def check_unchanged(self, *, check_content: bool = True, check_source_content=True, check_cancelled=None) -> None:
        if self.source:
            check_source(*self.source, check_content=check_source_content, check_cancelled=check_cancelled)
        expected = {rev.path: rev for rev in self.existing}
        for path in self.final_paths:
            rev = expected.get(path)
            if rev is None:
                unchanged = FileRevision.read(path, fingerprint=False) is None
            else:
                unchanged = rev.matches(path, check_content=check_content)
            if not unchanged:
                raise OutputConflictError(f"Output appeared during export or changed after preflight: {path}")
        for rev in self.stale:
            if not rev.matches(rev.path, check_content=check_content):
                raise OutputConflictError(f"Extra panel changed after preflight: {rev.path}")


def protect_sources(plans: Iterable[OutputPlan], sources: Iterable[Path]) -> None:
    """Protect both a source's name and any hard links to its data."""
    names = {path.resolve() for path in sources}
    identities = set()
    for path in names:
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        if info.st_ino:
            identities.add((info.st_dev, info.st_ino))
    for plan in plans:
        for path in plan.targets:
            if path.resolve() in names:
                raise OutputConflictError(
                    f"An output or extra panel is source artwork: {path}\n"
                    "Choose another output folder or change the output name."
                )
        for rev in (*plan.existing, *plan.stale):
            if rev.identity in identities:
                raise OutputConflictError(f"Output is a hard link to source artwork: {rev.path}")


def _install_new(source: Path, destination: Path) -> None:
    """Fail if the destination appeared, even between the last check and publication."""
    if os.name == "nt":
        source.rename(destination)
    else:
        # A POSIX rename can overwrite a file. Both paths are in the same folder.
        os.link(source, destination)
        with suppress(OSError):
            source.unlink()


@dataclass
class StagedOutputSet:
    """Write a complete panel set before replacing any final output files."""

    final_paths: list[Path]
    overwrite: bool = False
    cleanup_stale: bool = False
    plan: OutputPlan | None = None

    def __post_init__(self) -> None:
        if not self.final_paths:
            raise ValueError("No output paths were provided.")
        duplicates = find_duplicate_paths(self.final_paths)
        if duplicates:
            raise OutputConflictError(f"Duplicate output path: {duplicates[0]}")
        if self.plan is None:
            self.plan = OutputPlan.capture(self.final_paths, cleanup_stale=self.cleanup_stale)
        if self.plan.final_paths != tuple(self.final_paths):
            raise OutputConflictError("Export destinations differ from the approved output plan.")
        if self.plan.existing and not self.overwrite:
            raise OutputConflictError(f"Output already exists: {self.plan.existing[0].path}")
        if self.plan.stale and not self.cleanup_stale:
            raise OutputConflictError("Removal of extra panels was not approved.")
        self.plan.check_unchanged(check_content=False, check_source_content=False)

        token = uuid.uuid4().hex
        self.stage_paths = [
            path.with_name(f".{path.stem}.{token}.tmp{path.suffix}")
            for path in self.final_paths
        ]
        self._verification_inputs: dict[Path, FileRevision] = {}
        self._backup_paths = [
            path.with_name(f".{path.name}.{token}.backup")
            for path in self.plan.targets
        ]

    def __enter__(self) -> Self:
        for path in self.final_paths:
            path.parent.mkdir(parents=True, exist_ok=True)
        return self

    def snapshot_for_verification(self, path: Path, *, cancel_check=None) -> None:
        """Bind verification to these bytes before the verifier or callbacks run."""
        def check_cancelled():
            if cancel_check():
                raise ExportCancelled("Export cancelled.")

        revision = FileRevision.read(path, fingerprint=True, check_cancelled=check_cancelled if cancel_check else None)
        if revision is None:
            raise OutputConflictError(f"Staged output disappeared before verification: {path}")
        self._verification_inputs[path] = revision

    def commit(self, *, cancel_check=None) -> None:
        def check_cancelled():
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")

        # Keep the verification-time originals for rollback. When verification
        # was disabled, only a panel that can be rolled back needs a digest.
        stages = []
        for path in self.stage_paths:
            check_cancelled()
            if path in self._verification_inputs:
                staged = self._verification_inputs[path]
                if not staged.matches(path, check_content=False):
                    raise OutputConflictError(f"Staged output changed or disappeared: {path}")
                stages.append(staged)
                continue
            staged = FileRevision.read(
                path, fingerprint=path != self.stage_paths[-1],
                check_cancelled=check_cancelled if cancel_check else None,
            )
            if staged is None:
                raise RuntimeError(f"Export did not create staged output: {path}")
            stages.append(staged)
        # Check metadata cheaply here. Compare the actual bytes after moving
        # each approved file aside, before installing any new panel.
        self.plan.check_unchanged(check_content=False, check_cancelled=check_cancelled)

        backed_up: list[tuple[FileRevision, Path]] = []
        installed: list[tuple[FileRevision, Path]] = []
        try:
            # Move approved extras into the transaction too. Never rescan for deletions.
            revisions = {rev.path: rev for rev in (*self.plan.existing, *self.plan.stale)}
            # Publication must finish or roll back as one set after the first rename.
            check_cancelled()
            for final, backup in zip(self.plan.targets, self._backup_paths, strict=True):
                if rev := revisions.get(final):
                    final.rename(backup)
                    backed_up.append((rev, backup))
                    if not rev.matches(backup):
                        raise OutputConflictError(f"File changed during replacement: {final}")
            for staged, final in zip(stages, self.final_paths, strict=True):
                # Check the bytes immediately before installation, even for
                # the final panel. Edits can preserve size and timestamps.
                if not staged.matches(
                    staged.path, check_content=staged.path in self._verification_inputs,
                    check_cancelled=check_cancelled if cancel_check else None,
                ):
                    raise OutputConflictError(f"Staged output changed or disappeared: {staged.path}")
                _install_new(staged.path, final)
                installed.append((staged, final))
        except Exception as exc:
            rollback_errors = []
            for staged, final in installed:
                try:
                    if staged.matches(final):
                        final.unlink()
                    elif final.exists():
                        rollback_errors.append(f"Preserved concurrent changes to {final}.")
                except (OSError, OutputConflictError) as error:
                    rollback_errors.append(f"Could not remove {final}: {error}")
            for rev, backup in reversed(backed_up):
                try:
                    _install_new(backup, rev.path)
                except OSError as error:
                    rollback_errors.append(f"Recover {rev.path} from {backup}: {error}")
            if rollback_errors:
                raise OutputConflictError(f"{exc}\n" + "\n".join(rollback_errors)) from exc
            raise
        else:
            for rev, backup in backed_up:
                try:
                    if rev.matches(backup):
                        backup.unlink()
                except (OSError, OutputConflictError):
                    # The new panel set is installed. A locked backup is safer
                    # left for manual cleanup than turning a successful export
                    # into an apparent failure.
                    pass

    def cleanup(self) -> None:
        # Never delete backup files here. If rollback could not restore one,
        # the hidden backup is the only recoverable copy of the old output.
        for path in self.stage_paths:
            with suppress(OSError):
                path.unlink(missing_ok=True)

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.cleanup()
