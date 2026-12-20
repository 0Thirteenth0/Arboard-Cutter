"""Background work is isolated from widgets, including exception delivery."""
from __future__ import annotations

import logging
from concurrent.futures import CancelledError, ThreadPoolExecutor

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from .render_process import RenderProcess


class Workers(QObject):
    """One GUI-thread receiver for task completions and ordered export events."""

    complete = Signal(object, object)
    event = Signal(object)
    idle = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="Artwork")
        self.renderer = RenderProcess()
        self._expiry = QTimer(self, singleShot=True, interval=60_000)
        self._expiry.timeout.connect(self.release_renderer)
        self.pending = {}
        self.complete.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    def start(self, operation, callback):
        # A future can complete before add_done_callback returns. Always queue it
        # so start failures and fast operations follow the same UI transitions.
        self._expiry.stop()
        token = object()
        self.pending[token] = callback
        try:
            future = self.pool.submit(operation)
        except RuntimeError as exc:
            self.complete.emit(token, (None, exc))
        else:
            def deliver(done):
                error = CancelledError() if done.cancelled() else done.exception()
                result = done.result() if error is None else None
                self.complete.emit(token, (result, error))

            future.add_done_callback(deliver)

    @Slot(object, object)
    def _finish(self, token, outcome):
        callback = self.pending.pop(token)
        try:
            callback(*outcome)
        finally:
            if not self.pending:
                if self.renderer.process is not None:
                    self._expiry.start()
                self.idle.emit()

    def release_renderer(self):
        """Return native caches when the queue is empty or has been idle."""
        def released(_, error):
            if error:
                logging.getLogger("artboard_cutter.gui").warning("Renderer shutdown failed: %s", error)
                # A stopped pool can reject submission. The renderer is idle
                # here, so finish its cleanup without repeatedly posting work.
                self.renderer.close()

        if not self.pending and self.renderer.process is not None:
            self.start(self.renderer.close, released)

    def publish(self, *event):
        self.event.emit(event)

    def stop(self):
        # Never wait for a decoder or export from the GUI event loop.
        if self.pending:
            raise RuntimeError("Cannot close while background operations are running.")
        self._expiry.stop()
        self.pool.shutdown(wait=False)
