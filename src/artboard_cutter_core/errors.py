class ExportError(RuntimeError):
    """Base exception for a failed export job."""


class ExportCancelled(ExportError):
    """Raised when the user requests cooperative export cancellation."""


def error_message(exc: BaseException) -> str:
    """Never turn a message-less failure into an empty (success) worker result."""
    return str(exc).strip() or type(exc).__name__

