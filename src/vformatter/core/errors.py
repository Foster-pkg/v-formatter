"""Unhandled errors into the log.

pythonw has no console: an exception raised in a Qt slot or a thread goes to
``sys.excepthook``, which prints to a missing stderr, and the application carries
on as if nothing happened. A crash of Python or Qt itself (access violation)
leaves no trace either. ``install_error_logging`` sends both to files; a reporter
added with ``add_error_reporter`` (the error dialog of the window) is told as well.
"""

from __future__ import annotations

import faulthandler
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import TextIO

from loguru import logger

ErrorReporter = Callable[[BaseException], None]

_reporters: list[ErrorReporter] = []
# faulthandler writes into this file at the moment of a crash: it stays open.
_crash_file: TextIO | None = None


def log_unhandled(
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_tb: TracebackType | None,
) -> None:
    """``sys.excepthook``: Qt slots and QThread.run end up here, in their own thread."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return

    logger.opt(exception=(exc_type, exc_value, exc_tb)).critical("Unhandled exception")
    for reporter in list(_reporters):
        try:
            reporter(exc_value)
        except Exception:
            logger.exception("Error reporter {} failed", reporter)


def log_unhandled_in_thread(args: threading.ExceptHookArgs) -> None:
    """``threading.excepthook``: a ``threading.Thread`` that died of an exception."""
    if args.exc_type is SystemExit:
        return

    thread = args.thread.name if args.thread else "?"
    logger.opt(exception=(args.exc_type, args.exc_value, args.exc_traceback)).critical(
        "Unhandled exception in thread {}", thread
    )


def install_error_logging(crash_log: Path) -> None:
    """Log unhandled exceptions; tracebacks of crashes go to ``crash_log``."""
    global _crash_file

    sys.excepthook = log_unhandled
    threading.excepthook = log_unhandled_in_thread

    crash_log.parent.mkdir(parents=True, exist_ok=True)
    _crash_file = open(crash_log, "a", encoding="utf-8")
    faulthandler.enable(file=_crash_file)


def add_error_reporter(reporter: ErrorReporter) -> None:
    _reporters.append(reporter)
