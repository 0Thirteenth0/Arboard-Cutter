import os
import threading
from pathlib import Path
from typing import BinaryIO

# PyMuPDF documents are processed on background threads to keep the GUI
# responsive, but library operations are serialized for process-wide safety.
PDF_OPERATION_LOCK = threading.RLock()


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
