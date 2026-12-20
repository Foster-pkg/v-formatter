"""Process lines are logged at their real level; the log panel takes them in batches."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from loguru import logger  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vformatter.processes import ManagedProcess, ProcessLine, StreamType  # noqa: E402
from vformatter.processes.utils import (  # noqa: E402
    FFMPEG_LOG_ARGS,
    is_error_line,
    split_level_tag,
    with_level_tags,
)
from vformatter.ui.widgets.log_widget import LogManager, LogWidget, QtLogHandler  # noqa: E402
from vformatter.workers.process import FFProcess  # noqa: E402

FFMPEG = REPO_ROOT / "binaries" / "ffmpeg.exe"


@pytest.fixture
def records():
    """(level, message) of everything logged during the test."""
    seen: list[tuple[str, str]] = []
    sink = logger.add(lambda m: seen.append((m.record["level"].name, m.record["message"])))
    yield seen
    logger.remove(sink)


def feed(process: ManagedProcess, *lines: tuple[str, StreamType]) -> None:
    for text, stream in lines:
        process._process_line(ProcessLine(text, stream))


class TestLevelTags:
    def test_tag_with_and_without_context(self):
        assert split_level_tag("[info] Stream mapping:") == ("info", "Stream mapping:")
        assert split_level_tag("[h264 @ 000001a5] [error] non-existing PPS 0 referenced") == (
            "error",
            "[h264 @ 000001a5] non-existing PPS 0 referenced",
        )
        assert split_level_tag("[in#0 @ 0000] [error] Error opening input") == (
            "error",
            "[in#0 @ 0000] Error opening input",
        )

    def test_untagged_and_unknown(self):
        assert split_level_tag("Consider increasing the value") == (
            None,
            "Consider increasing the value",
        )
        assert split_level_tag("[q] to stop") == (None, "[q] to stop")

    def test_flags_only_for_ffmpeg_without_own_level(self):
        assert with_level_tags([FFMPEG, "-i", "a"]) == [FFMPEG, *FFMPEG_LOG_ARGS, "-i", "a"]
        assert with_level_tags(["C:/x/ffprobe.exe", "-v", "quiet"]) == [
            "C:/x/ffprobe.exe",
            "-v",
            "quiet",
        ]
        assert with_level_tags([sys.executable, "-c", "pass"]) == [sys.executable, "-c", "pass"]


class TestErrorWords:
    @pytest.mark.parametrize(
        "line, expected",
        [
            ("Error opening input file", True),
            ("Conversion failed!", True),
            ("Input #0, mov, from 'D:/terror.mp4':", False),
            ("-err_detect ignore_err error_resilience", False),
        ],
    )
    def test_whole_words_only(self, line, expected):
        assert is_error_line(line) is expected

    def test_no_flags(self):
        assert not is_error_line("fatal error", frozenset())


class TestFFProcessLevels:
    def test_levels_come_from_tags_not_words(self, records):
        p = FFProcess("ff", [FFMPEG, "-i", "x"])

        feed(
            p,
            ("[info] Input #0, h264, from 'D:/failed error/a.h264':", StreamType.STDERR),
            ("[h264 @ 0000] [error] non-existing PPS 0 referenced", StreamType.STDERR),
            ("[h264 @ 0000] [warning] Could not find codec parameters", StreamType.STDERR),
            ("Consider increasing the value for the 'analyzeduration'", StreamType.STDERR),
            ("[info] Conversion failed!", StreamType.STDERR),
            ('{"error": "data, not a log"}', StreamType.STDOUT),
        )

        assert [level for level, _ in records] == [
            "INFO",
            "ERROR",
            "WARNING",
            "WARNING",  # continues the warning above
            "INFO",
            "DEBUG",
        ]
        assert p.result.error_lines == ["[h264 @ 0000] non-existing PPS 0 referenced"]

    def test_command_with_own_level_falls_back_to_words(self, records):
        p = FFProcess("probe", ["ffprobe.exe", "-v", "error", "x"])

        feed(p, ("x: Invalid data found when processing input", StreamType.STDERR))
        feed(p, ("x: error reading header", StreamType.STDERR))

        assert [level for level, _ in records] == ["INFO", "ERROR"]

    @pytest.mark.skipif(
        not FFMPEG.is_file() or FFMPEG.stat().st_size < 1024 * 1024,
        reason="ffmpeg is a Git LFS pointer",
    )
    def test_real_ffmpeg_in_a_folder_named_error(self, tmp_path, records):
        folder = tmp_path / "failed error recordings"
        folder.mkdir()
        good = folder / "a.mp4"
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=5",
             "-c:v", "mpeg4", good],
            check=True,
        )  # fmt: skip

        res = FFProcess("ff", [FFMPEG, "-y", "-i", good, "-c", "copy", folder / "b.mp4"]).run()

        assert res.success
        assert res.error_lines == []
        assert not [m for level, m in records if level == "ERROR"]
        assert any("failed error recordings" in m for _, m in records)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestLogPanel:
    def test_handler_collects_from_any_thread_and_reports_overflow(self, qapp):
        handler = QtLogHandler("INFO", max_pending=3)
        try:
            worker = threading.Thread(target=lambda: [logger.info("line {}", n) for n in range(5)])
            worker.start()
            worker.join()

            lines, skipped = handler.drain(limit=2)

            assert [text.rsplit("| ", 1)[1] for text, _ in lines] == ["line 3", "line 4"]
            assert skipped == 3  # two dropped from the queue, one over the limit
            assert handler.drain() == ([], 0)
        finally:
            handler.close()

    def test_close_detaches_from_loguru(self, qapp):
        manager = LogManager("INFO")
        manager.close()

        logger.info("after close")

        assert manager.handler.drain() == ([], 0)

    def test_text_is_plain_and_capped(self, qapp, monkeypatch):
        widget = LogWidget(lambda count: f"skipped {count}")
        widget.setMaximumBlockCount(5)

        widget.append_lines([("<b>x</b> & y", "ERROR")])
        widget.append_lines([(f"n{n}", "INFO") for n in range(10)], skipped=7)

        text = widget.toPlainText().splitlines()
        assert len(text) == 5
        assert text[-1] == "n9"

        widget.clear()
        widget.append_lines([("<b>x</b> & y", "ERROR")], skipped=2)
        assert widget.toPlainText().splitlines() == ["skipped 2", "<b>x</b> & y"]
