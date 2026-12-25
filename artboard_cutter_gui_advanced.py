#!/usr/bin/env python3
"""Windows entry point for Artboard Cutter. The command-line renderer is separate."""
from __future__ import annotations

import logging
import multiprocessing
import sys
import traceback
from functools import partial
from pathlib import Path

if __name__ == "__main__":
    # A bundled renderer re-enters this executable. Divert it before Qt
    # initializes any plugins, preferences, recovery checks or windows.
    multiprocessing.freeze_support()

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src.artboard_cutter_core.jobs import startup_job_path
from src.artboard_cutter_core.logging_config import get_logger
from src.artboard_cutter_core.profiles import ArtworkProfile
from src.artboard_cutter_desk import look
from src.artboard_cutter_desk.window import Desk
from src.artboard_cutter_ui.compat import (
    compute_panel_layout,
    compute_scale_matrix,
    estimate_pixels,
    export_artboards_streaming_from_src,
    export_artboards_vector_uniform,
    fmt_mm,
    force_page_boxes,
    mm_to_pt,
    normalize_export_mode,
    normalize_overlap_mode,
    open_pdf_robust,
    overlap_mode_key,
    parse_widths_list,
    process_file,
    pt_to_mm,
    validate_output_name,
)
from src.artboard_cutter_ui.self_test import run_packaged_self_test
from src.artboard_cutter_ui.window import Studio

App = Desk

# Preserve the helper imports used by existing automation and print scripts.
__all__ = [
    "App", "ArtworkProfile", "Desk", "Studio", "compute_panel_layout", "compute_scale_matrix",
    "estimate_pixels", "export_artboards_streaming_from_src", "export_artboards_vector_uniform",
    "fmt_mm", "force_page_boxes", "main", "mm_to_pt", "normalize_export_mode",
    "normalize_overlap_mode", "open_pdf_robust", "overlap_mode_key", "parse_widths_list",
    "process_file", "pt_to_mm", "resource_path", "run_packaged_self_test", "validate_output_name",
]


def resource_path(relative_path: str) -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / relative_path


def main():
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Artboard Cutter")
    app.setStyle("Fusion")
    app.setFont(look.font())
    if "--self-test" in sys.argv:
        try:
            run_packaged_self_test(app)
        except Exception:
            logging.getLogger(__name__).exception("The desktop self-test failed")
            report = traceback.format_exc()
            try:
                Path("packaged-self-test-error.log").write_text(report, encoding="utf-8")
            except OSError:
                logging.getLogger(__name__).exception("Could not write self-test report")
            return 1
        return 0
    try:
        logger = get_logger("gui", filename="gui.log")
    except OSError:
        logger = logging.getLogger("artboard_cutter.gui")
    window = App()

    def callback_failed(kind, exc, tb):
        logger.error("Desktop callback failed", exc_info=(kind, exc, tb))
        window.warn("Unexpected application error", str(exc) or kind.__name__)

    sys.excepthook = callback_failed
    window.show()
    args = sys.argv[1:]
    job = startup_job_path(args)
    files = [arg for arg in args if arg and not arg.startswith("-")] if job is None else []
    QTimer.singleShot(0, partial(window.startup, job, files))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
