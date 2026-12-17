from __future__ import annotations

import json
import logging
import queue
import subprocess
import sys
import threading
from pathlib import Path

_logger = logging.getLogger(__name__)
_AI_PROMPT_TO_SAVE_CHANGES = 3
_packaged_lookup = threading.Lock()


def get_illustrator_artboard_names(
    file_path: Path,
    timeout_seconds: int = 45,
    require_running: bool = False,
) -> list[str] | None:
    """Return Illustrator artboard names through COM when available.

    This is intentionally optional. PyMuPDF reads the PDF-compatible layer of
    `.ai` files, but Illustrator artboard names usually live in Illustrator's
    own document model. On Windows with Adobe Illustrator and pywin32 installed,
    COM automation can open the document and read those names directly.
    """

    path = Path(file_path)
    if path.suffix.lower() != ".ai" or not sys.platform.startswith("win"):
        return None
    if timeout_seconds and timeout_seconds > 0:
        if getattr(sys, "frozen", False):
            return _get_packaged_names(path, timeout_seconds, require_running)
        return _get_illustrator_artboard_names_subprocess(path, timeout_seconds, require_running=require_running)

    return _get_illustrator_artboard_names_direct(path, require_running=require_running)


def _get_packaged_names(path: Path, timeout: float, require_running: bool) -> list[str] | None:
    # The packaged windowed EXE has no stdout helper. Expire the GUI request
    # independently of COM. Only one outstanding call may own Illustrator.
    if not _packaged_lookup.acquire(blocking=False):
        return None
    result = queue.Queue()

    def lookup():
        names = None
        try:
            names = _get_illustrator_artboard_names_direct(path, require_running=require_running)
        except Exception:
            _logger.exception("Illustrator name lookup failed")
        finally:
            _packaged_lookup.release()
            result.put(names)

    try:
        threading.Thread(target=lookup, name="Illustrator COM", daemon=True).start()
    except RuntimeError:
        _packaged_lookup.release()
        return None
    try:
        return result.get(timeout=timeout)
    except queue.Empty:
        _logger.warning("Illustrator lookup timed out for %s", path)
        return None


def _get_illustrator_artboard_names_subprocess(
    path: Path,
    timeout_seconds: int,
    require_running: bool = False,
) -> list[str] | None:
    try:
        args = [sys.executable, str(Path(__file__).resolve()), str(path.resolve())]
        if require_running:
            args.append("--require-running")
        # A timeout stops only this Python helper. Any Illustrator process
        # that appeared during the lookup may belong to the user.
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

    if result.returncode != 0:
        return None
    try:
        names = json.loads(result.stdout.strip() or "null")
    except json.JSONDecodeError:
        return None
    if isinstance(names, list):
        return [str(name) for name in names]
    return None


def _open_documents(app):
    collection = app.Documents
    count = int(collection.Count)
    documents = [collection.Item(index) for index in range(1, count + 1)]
    if int(collection.Count) != count:
        raise RuntimeError("Illustrator documents changed during lookup.")
    return documents


def _matches_path(document, source: Path) -> bool:
    path = Path(document.FullName)
    if not path.is_absolute():
        raise ValueError("Cannot identify an Illustrator document.")
    return path == source or path.samefile(source)


def _names(document) -> list[str]:
    artboards = document.Artboards
    return [str(artboards.Item(i).Name) for i in range(1, int(artboards.Count) + 1)]


def _lookup_names(app, source: Path) -> list[str] | None:
    # If any FullName is unreadable, propagate to the optional lookup's
    # fallback before calling Open. This also handles unidentifiable aliases.
    before = _open_documents(app)
    matches = [doc for doc in before if _matches_path(doc, source)]
    if matches:
        return _names(matches[0]) if len(matches) == 1 else None

    # Alias checks on network paths can take time. Check for activity again
    # immediately before asking Illustrator to open the file.
    if int(app.Documents.Count) != len(before):
        return None
    opened = app.Open(str(source))
    if opened in before or not _matches_path(opened, source):
        return None
    try:
        return _names(opened)
    finally:
        # COM proxies compare by object identity. Leave the document open on
        # ambiguous ownership, a Save As, user edits, or failed COM calls.
        try:
            after = _open_documents(app)
            if (
                len(after) == len(before) + 1
                and opened in after
                and all(doc in after for doc in before)
                and _matches_path(opened, source)
                and opened.Saved is True
            ):
                # Never suppress alerts or force a discard, even if an edit
                # arrives between the Saved check and the Close call.
                opened.Close(_AI_PROMPT_TO_SAVE_CHANGES)
        except Exception:
            _logger.debug("Could not confirm or close the Illustrator document", exc_info=True)


def _get_illustrator_artboard_names_direct(path: Path, *, require_running: bool = False) -> list[str] | None:
    path = Path(path)
    if path.suffix.lower() != ".ai" or not sys.platform.startswith("win"):
        return None

    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        # The packaged app performs this lookup on a worker thread.
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    except Exception:
        _logger.debug("Illustrator COM automation unavailable", exc_info=True)
        return None

    try:
        connect = win32com.client.GetActiveObject if require_running else win32com.client.Dispatch
        return _lookup_names(connect("Illustrator.Application"), path.resolve())
    except Exception:
        _logger.debug("Could not read Illustrator artboard names", exc_info=True)
        return None
    finally:
        pythoncom.CoUninitialize()


if __name__ == "__main__" and len(sys.argv) >= 2:
    names = _get_illustrator_artboard_names_direct(Path(sys.argv[1]), require_running="--require-running" in sys.argv[2:])
    print(json.dumps(names))
