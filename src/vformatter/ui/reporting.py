"""Error reports are on: the window tells the user once, the feedback menu keeps the switch."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QMessageBox, QWidget

from vformatter.reporting import ErrorReporting
from vformatter.ui.i18n import I18n


def show_reporting_notice(parent: QWidget | None, i18n: I18n) -> bool:
    """What is sent and what is not; False if the user turned reports off here.

    Closing the box keeps them on: it is a notice, not a question.
    """
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(i18n.t("reporting.notice.title"))
    box.setText(i18n.t("reporting.notice.text"))
    box.setInformativeText(i18n.t("reporting.notice.details"))
    ok = box.addButton(i18n.t("reporting.notice.ok"), QMessageBox.ButtonRole.AcceptRole)
    dont_send = box.addButton(
        i18n.t("reporting.notice.dont_send"), QMessageBox.ButtonRole.RejectRole
    )
    box.setDefaultButton(ok)
    box.setEscapeButton(ok)
    box.exec()
    return box.clickedButton() is not dont_send


def settle_reporting(
    parent: QWidget | None, i18n: I18n, reporting: ErrorReporting, crash_log: Path
) -> None:
    """Tell about reports once, then report a crash of the previous run (if they are on).

    The notice comes first: a user who turns reports off there sends no crash report either.
    """
    if not reporting.chosen:
        reporting.set_enabled(show_reporting_notice(parent, i18n))
    reporting.report_crash_log(crash_log)
