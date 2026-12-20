"""Tell the user about an unhandled exception instead of carrying on silently."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QMessageBox, QWidget

from vformatter.core.errors import add_error_reporter
from vformatter.threads.manage import GuiInvoker
from vformatter.ui.i18n import I18n


class ErrorDialog:
    """Shows one message box at a time, in the GUI thread, whatever thread failed."""

    def __init__(self, parent: QWidget, i18n: I18n, log_file: Path) -> None:
        self._parent = parent
        self._i18n = i18n
        self._log_file = log_file
        # Created in the GUI thread: reports from other threads are queued to it.
        self._gui = GuiInvoker(parent)
        self._showing = False

    def report(self, error: BaseException) -> None:
        self._gui.call(self._show, f"{type(error).__name__}: {error}")

    def _show(self, text: str) -> None:
        # A second error while the box is open (or one raised by it) is only logged.
        if self._showing:
            return

        self._showing = True
        try:
            QMessageBox.critical(
                self._parent,
                self._i18n.t("error.unhandled.title"),
                self._i18n.t("error.unhandled.message", text, self._log_file),
            )
        finally:
            self._showing = False


def install_error_dialog(parent: QWidget, i18n: I18n, log_file: Path) -> ErrorDialog:
    """Call from the GUI thread once the window exists."""
    dialog = ErrorDialog(parent, i18n, log_file)
    add_error_reporter(dialog.report)
    return dialog
