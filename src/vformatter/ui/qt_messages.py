"""Qt diagnostics into the application log.

pythonw has no console, so Qt warnings would be lost; QT_FATAL_WARNINGS is left to
developers: in production one warning (a font, a window geometry) would kill the app.
"""

from loguru import logger
from PySide6.QtCore import QMessageLogContext, QtMsgType, qInstallMessageHandler

QT_LOG_LEVELS = {
    QtMsgType.QtDebugMsg: "DEBUG",
    QtMsgType.QtInfoMsg: "INFO",
    QtMsgType.QtWarningMsg: "WARNING",
    QtMsgType.QtCriticalMsg: "ERROR",
    QtMsgType.QtFatalMsg: "CRITICAL",
}


def log_qt_message(msg_type: QtMsgType, context: QMessageLogContext, message: str) -> None:
    logger.log(QT_LOG_LEVELS.get(msg_type, "WARNING"), "[Qt] {}", message)


def install_qt_message_handler() -> None:
    qInstallMessageHandler(log_qt_message)
