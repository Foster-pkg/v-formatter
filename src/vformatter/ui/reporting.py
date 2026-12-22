"""The user decides about error reports: once at the first start, later in the feedback menu."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QMessageBox, QWidget

from vformatter.reporting import ErrorReporting
from vformatter.ui.i18n import I18n


def ask_consent(parent: QWidget | None, i18n: I18n) -> bool:
    """What is sent and what is not, two buttons; closing the box is a no."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(i18n.t("reporting.consent.title"))
    box.setText(i18n.t("reporting.consent.question"))
    box.setInformativeText(i18n.t("reporting.consent.details"))
    send = box.addButton(i18n.t("reporting.consent.send"), QMessageBox.ButtonRole.YesRole)
    dont_send = box.addButton(i18n.t("reporting.consent.dont_send"), QMessageBox.ButtonRole.NoRole)
    # Off unless the user turns it on.
    box.setDefaultButton(dont_send)
    box.setEscapeButton(dont_send)
    box.exec()
    return box.clickedButton() is send


def settle_reporting(
    parent: QWidget | None, i18n: I18n, reporting: ErrorReporting, crash_log: Path
) -> None:
    """Ask if never asked, then report a crash of the previous run (with consent only)."""
    if reporting.consent is None:
        reporting.set_consent(ask_consent(parent, i18n))
    reporting.report_crash_log(crash_log)
