"""Keep long native drawing calls out of the interpreter running the window.

One lazily spawned renderer owns large requests in order. The parent still owns
approvals, recovery and job state. Only detached data crosses the private pipe.
"""
from __future__ import annotations

import logging
import multiprocessing
from threading import RLock

from src.artboard_cutter_core.batch import run_batch
from src.artboard_cutter_core.errors import ExportCancelled, error_message
from src.artboard_cutter_core.logging_config import get_logger
from src.artboard_cutter_core.profiles import create_artwork_profiles
from src.artboard_cutter_core.source_state import inspect_sources
from src.artboard_cutter_core.white_edges import find_white_edges

from .backend import load_document

# Small proofs finish sooner locally than by starting another interpreter and
# transferring a preview. Compressed inputs can also produce large print sheets.
LARGE_FILE = 2 * 1024 * 1024
LARGE_PANEL_PIXELS = 4_000_000


def large_source(path):
    try:
        return path.stat().st_size >= LARGE_FILE
    except OSError:
        return False  # Let the normal import / missing-source checks report it.


def large_output(estimate):
    return (estimate.largest_panel_pixels >= LARGE_PANEL_PIXELS
            or estimate.estimated_disk_bytes >= LARGE_FILE * estimate.panel_count)


def _dispatch(action, args, cancelled, publish):
    def check():
        if cancelled():
            raise ExportCancelled("Export cancelled during preflight.")

    if action == "preview":
        path, page, crop = (*args, None)[:3]
        return load_document(path, page, preview_only=True, cancelled=cancelled, crop=crop, with_colors=True)
    if action == "thumbnail":
        path, index, edge, crop = (*args, None)[:4]
        page = load_document(path, index, preview_only=True, cancelled=cancelled, max_pixels=edge, crop=crop)
        return page.image, page.pictures
    if action == "edges":
        return find_white_edges(*args, cancelled=cancelled)
    if action == "import":
        path, values = args
        return create_artwork_profiles(path, **values)
    if action == "inspect":
        return inspect_sources(*args, check)
    if action == "export":
        return run_batch(*args, cancelled, publish)
    raise ValueError("Unknown rendering operation.")


def _serve(pipe):
    """Run serially, including when a preview is superseded during export."""
    try:
        get_logger("gui", filename="gui.log")
    except OSError:
        logging.getLogger(__name__).warning("Cannot open the renderer log.", exc_info=True)

    def publish(*event):
        pipe.send(("event", event))

    def cancelled():
        nonlocal interrupted
        # The parent holds the request lock through the final response. During
        # a request the only other incoming message can be a cancellation.
        if not interrupted and pipe.poll():
            interrupted = True
            try:
                pipe.recv()
            except (OSError, EOFError):
                pass  # Parent exited. Stop at the next safe publication point.
        return interrupted

    with pipe:
        try:
            while True:
                request = pipe.recv()
                if request is None:  # Late cancel after the final check.
                    continue
                action, args = request
                interrupted = False
                try:
                    result = _dispatch(action, args, cancelled, publish)
                except ExportCancelled as exc:
                    pipe.send(("cancelled", error_message(exc)))
                except Exception as exc:
                    logging.getLogger("artboard_cutter.gui").exception("Renderer failed during %s", action)
                    pipe.send(("error", error_message(exc)))
                else:
                    pipe.send(("result", result))
                    del result
                del request, args
        except (EOFError, OSError):
            return  # Normal shutdown or parent no longer running.


class RenderProcess:
    """Called exclusively from worker threads, never from a widget callback."""

    def __init__(self):
        self._lock = RLock()
        self.process = self.pipe = None

    def _start(self):
        context = multiprocessing.get_context("spawn")
        pipe, child = context.Pipe()
        process = context.Process(target=_serve, args=(child,), name="Print renderer", daemon=True)
        try:
            process.start()
        except Exception:
            pipe.close()
            raise
        finally:
            child.close()
        self.pipe, self.process = pipe, process

    def call(self, action, *args, cancelled=None, publish=None):
        with self._lock:
            if cancelled and cancelled():
                raise ExportCancelled("Operation cancelled.")
            if self.process is None:
                try:
                    self._start()
                except (OSError, RuntimeError):
                    # Some desktops restrict child creation. Nothing has been
                    # dispatched yet, so the ordinary worker thread is safe.
                    logging.getLogger("artboard_cutter.gui").warning(
                        "Renderer startup failed. Using a background thread.", exc_info=True)
                    return _dispatch(action, args, cancelled, publish)
            try:
                self.pipe.send((action, args))
                sent = False
                while True:
                    if not sent and cancelled and cancelled():
                        self.pipe.send(None)
                        sent = True
                    if not self.pipe.poll(.01):
                        continue
                    kind, value = self.pipe.recv()
                    if kind != "event":
                        break
                    publish(*value)
            except (EOFError, OSError) as exc:
                # Never replay a publication automatically. The checkpoint and
                # any completed rows remain available for the operator to review.
                self.close()
                raise RuntimeError("The print renderer stopped. Review the outputs before retrying.") from exc
            except Exception:
                # If a consumer rejects a progress event, discard this channel
                # so a later job can never consume replies for the aborted one.
                self.close()
                raise
            if kind == "result":
                return value
            if kind == "cancelled":
                raise ExportCancelled(value)
            raise RuntimeError(value)

    def close(self):
        """Serialize idle retirement with the next request and transport failures."""
        with self._lock:
            if self.process is not None:
                pipe, process = self.pipe, self.process
                self.process = self.pipe = None
                pipe.close()
                process.join()
                process.close()
