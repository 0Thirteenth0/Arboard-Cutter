"""Per-window recovery snapshots. A crash releases the OS lock, leaving the queue."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from .concurrency import open_locked_file
from .errors import error_message
from .jobs import LEGACY_JOB_FILE_EXTENSION

_logger = logging.getLogger(__name__)


class RecoveryWriter:
    """Run one snapshot at a time, retaining just the newest pending edit.

    The UI is the only producer. Flush before taking a synchronous checkpoint,
    removing a session or releasing its file lock.
    """

    def __init__(self, on_error: Callable[[str], None]):
        self._on_error = on_error
        self._lock = threading.Lock()
        self._pending: Callable[[], None] | None = None
        self._thread: threading.Thread | None = None

    def submit(self, write: Callable[[], None]) -> None:
        with self._lock:
            self._pending = write
            if self._thread is None:
                worker = threading.Thread(target=self._drain, name="recovery", daemon=True)
                worker.start()
                self._thread = worker

    def _drain(self) -> None:
        while True:
            with self._lock:
                write, self._pending = self._pending, None
                if write is None:
                    self._thread = None
                    return
            try:
                write()
            except Exception as exc:
                # Neither callback may terminate this worker with a queued
                # snapshot. Keep tracebacks even if the window has closed.
                _logger.exception("Could not save session recovery")
                try:
                    self._on_error(f"[WARN] Could not save session recovery: {error_message(exc)}")
                except Exception:
                    _logger.exception("Could not notify the window of a recovery failure")

    def flush(self) -> None:
        with self._lock:
            worker = self._thread
        if worker is not None:
            worker.join()


def new_snapshot_path(legacy: Path) -> Path:
    stem = legacy.name.removesuffix(LEGACY_JOB_FILE_EXTENSION)
    return legacy.with_name(f"{stem}-{uuid.uuid4().hex}{LEGACY_JOB_FILE_EXTENSION}")


def is_snapshot_path(path: Path, legacy: Path) -> bool:
    if path.parent.resolve() != legacy.parent.resolve():
        return False
    if path.name.casefold() == legacy.name.casefold():
        return True
    prefix = legacy.name.casefold().removesuffix(LEGACY_JOB_FILE_EXTENSION) + "-"
    name = path.name.casefold()
    if not name.startswith(prefix) or not name.endswith(LEGACY_JOB_FILE_EXTENSION):
        return False
    token = name[len(prefix):-len(LEGACY_JOB_FILE_EXTENSION)]
    return len(token) == 32 and all(c in "0123456789abcdef" for c in token)


def snapshot_candidates(legacy: Path) -> list[Path]:
    """Include the old single-session filename, never unrelated saved jobs."""
    return [
        path for path in legacy.parent.glob(f"*{LEGACY_JOB_FILE_EXTENSION}")
        if is_snapshot_path(path, legacy)
    ]


class SnapshotLock:
    """Lock a separate file because each save replaces the snapshot atomically."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = path.with_name(path.name + ".lock")
        self._lock.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open_locked_file(self._lock, blocking=False)

    def close(self):
        self._handle.close()
        # Leave the lock file in place while a snapshot can still be claimed.
        # Deleting a lock another process just acquired could admit two owners.
        if not self.path.exists():
            with suppress(OSError):
                self._lock.unlink(missing_ok=True)
