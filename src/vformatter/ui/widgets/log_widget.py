"""Log panel: loguru messages from any thread, shown in the GUI thread in batches.

A long ffmpeg run writes thousands of lines; appending them one queued signal
and one HTML paragraph at a time froze the window and grew without limit.
Messages now wait in a bounded queue, a timer moves them into a plain-text
view capped at ``MAX_LOG_BLOCKS`` lines, and what does not fit is counted
(the log file keeps everything).
"""

from collections import deque
from contextlib import suppress
from threading import Lock
from typing import Callable

from loguru import logger
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit

from vformatter.ui.models import LOG_COLORS

MAX_LOG_BLOCKS = 5000
MAX_LINES_PER_FLUSH = 1000
FLUSH_INTERVAL_MS = 100

LogLine = tuple[str, str]  # (text, loguru level name)
SkippedText = Callable[[int], str]


def default_skipped_text(count: int) -> str:
    return f"... {count} line(s) skipped"


class QtLogHandler:
    """loguru sink for any thread; the GUI thread takes the messages with ``drain``."""

    def __init__(self, log_level: str, max_pending: int = MAX_LOG_BLOCKS) -> None:
        self._lock = Lock()
        self._pending: deque[LogLine] = deque(maxlen=max_pending)
        self._dropped = 0
        self._sink_id: int | None = logger.add(
            self._emit,
            level=log_level,
            format="{time:HH:mm:ss} | {level} | {message}",
            colorize=False,
        )

    def _emit(self, message) -> None:
        line = (message.rstrip("\n"), message.record["level"].name)

        with self._lock:
            if len(self._pending) == self._pending.maxlen:
                self._dropped += 1
            self._pending.append(line)

    def drain(self, limit: int = MAX_LINES_PER_FLUSH) -> tuple[list[LogLine], int]:
        """Up to ``limit`` newest waiting lines and how many older ones were skipped."""
        with self._lock:
            lines = list(self._pending)
            dropped = self._dropped
            self._pending.clear()
            self._dropped = 0

        skipped = max(0, len(lines) - limit)
        return lines[skipped:], dropped + skipped

    def close(self) -> None:
        if self._sink_id is None:
            return

        with suppress(ValueError):
            logger.remove(self._sink_id)
        self._sink_id = None


class LogWidget(QPlainTextEdit):
    def __init__(self, skipped_text: SkippedText = default_skipped_text) -> None:
        super().__init__()
        self.skipped_text = skipped_text
        self._formats: dict[str, QTextCharFormat] = {}

        self.setReadOnly(True)
        self.setMaximumBlockCount(MAX_LOG_BLOCKS)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(
            """
            background-color: #1e1e1e;
            color: #ffffff;
            border: 1px solid #3c3c3c;
            font-family: Consolas, monospace;
            font-size: 12px;
        """
        )

    def _format(self, level: str) -> QTextCharFormat:
        if level not in self._formats:
            text_format = QTextCharFormat()
            text_format.setForeground(QColor(LOG_COLORS.get(level, LOG_COLORS["INFO"])))
            self._formats[level] = text_format

        return self._formats[level]

    def append_lines(self, lines: list[LogLine], skipped: int = 0) -> None:
        """Plain text, never HTML; follows the end only if the view was already there."""
        if not lines and not skipped:
            return

        bar = self.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 2

        entries = list(lines)
        if skipped:
            entries.insert(0, (self.skipped_text(skipped), "WARNING"))

        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()

        for text, level in entries:
            if not self.document().isEmpty():
                cursor.insertBlock()
            cursor.insertText(text, self._format(level))

        cursor.endEditBlock()

        if follow:
            bar.setValue(bar.maximum())


class LogManager:
    def __init__(self, log_level: str, skipped_text: SkippedText = default_skipped_text) -> None:
        self.widget = LogWidget(skipped_text)
        self.handler = QtLogHandler(log_level)

        self._timer = QTimer(self.widget)
        self._timer.setInterval(FLUSH_INTERVAL_MS)
        self._timer.timeout.connect(self.flush)
        self._timer.start()

    def flush(self) -> None:
        lines, skipped = self.handler.drain()
        self.widget.append_lines(lines, skipped)

    def close(self) -> None:
        """Detach from loguru; later messages go to the log file only."""
        self._timer.stop()
        self.handler.close()
