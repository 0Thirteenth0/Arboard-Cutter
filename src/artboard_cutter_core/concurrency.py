import os
import threading
import time
from pathlib import Path
from typing import BinaryIO

# PyMuPDF documents are processed on background threads to keep the GUI
# responsive, but library operations are serialized for process-wide safety.
PDF_OPERATION_LOCK = threading.RLock()


def replace_file(source: Path, destination: Path, *, patience: float, check=lambda: None) -> None:
    """Move a finished file over another, trying again while Windows refuses it.

    A virus scanner or a preview may hold either file for a moment. check() runs
    before every try, so a file that someone changed meanwhile is not replaced.
    """
    deadline = time.monotonic() + patience
    while True:
        check()
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
        time.sleep(0.05)


def open_locked_file(path: Path, *, blocking: bool) -> BinaryIO:
    """Hold an interprocess lock until the returned file is closed."""
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
    except Exception:
        handle.close()
        raise
    return handle
