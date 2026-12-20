from __future__ import annotations

import json
import logging
import tempfile
import time
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .settings import default_log_dir


class _SharedLogHandler(RotatingFileHandler):
    """Keep appending when another Windows process has the log open."""

    _retry_after = 0.0

    def doRollover(self):
        if self.backupCount <= 0 or time.monotonic() < self._retry_after:
            return
        if self.stream:
            self.stream.close()
            self.stream = None
        # The standard handler drops the oldest archive before finding out
        # whether Windows will allow the current log to move. Claim it first.
        current = Path(self.baseFilename)
        pending = current.with_name(f".{current.name}.{uuid.uuid4().hex}.pending")
        oldest = pending.with_suffix(".oldest")
        moved = []
        try:
            self.rotate(self.baseFilename, str(pending))
            if not pending.exists():
                return  # Another process already rotated it.
            moved.append((current, pending))
            next_path = oldest
            for i in range(self.backupCount, 0, -1):
                archive = Path(self.rotation_filename(f"{current}.{i}"))
                if archive.exists():
                    archive.rename(next_path)
                    moved.append((archive, next_path))
                next_path = archive
            pending.rename(next_path)
        except OSError:
            # Even an archived log can be locked. Restore the original names
            # where possible, leaving any concurrent writer's files intact.
            for source, target in reversed(moved):
                with suppress(OSError):
                    if not source.exists():
                        target.rename(source)
            # FileHandler.emit reopens the current file in append mode.
            self._retry_after = time.monotonic() + 60
        else:
            with suppress(OSError):
                oldest.unlink(missing_ok=True)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).astimezone().isoformat(timespec="seconds"),
            "level": record.levelname,
            "module": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "extra_data", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def get_logger(name: str, log_dir: Path | str | None = None, filename: str = "app.log") -> logging.Logger:
    logger = logging.getLogger(f"artboard_cutter.{name}")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False

    preferred_path = Path(log_dir) if log_dir is not None else default_log_dir()
    fallback_path = Path(tempfile.gettempdir()) / "ArtboardCutter" / "logs"
    handler = None
    last_error = None
    for log_path in dict.fromkeys((preferred_path, fallback_path)):
        try:
            log_path.mkdir(parents=True, exist_ok=True)
            handler = _SharedLogHandler(
                log_path / filename,
                maxBytes=1_000_000,
                backupCount=5,
                encoding="utf-8",
            )
            break
        except OSError as exc:
            last_error = exc
    if handler is None:
        raise last_error or OSError("Could not create an Artboard Cutter log file.")
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    return logger


def log_event(logger: logging.Logger | None, level: int, action: str, **extra_data) -> None:
    if logger is None:
        return
    logger.log(level, action, extra={"extra_data": {"action": action, **extra_data}})
