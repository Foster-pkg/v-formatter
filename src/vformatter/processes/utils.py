from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

from loguru import logger

DEFAULT_ERROR_FLAGS: frozenset[str] = frozenset(
    {
        "error",
        "errors",
        "failed",
        "failure",
        "fatal",
        "panic",
        "exception",
        "traceback",
        "crash",
    }
)


ERROR_LEVELS = frozenset({"ERROR", "CRITICAL"})

# `-loglevel level+info` makes ffmpeg/ffprobe tag every message with its level:
# "[info] Stream mapping:", "[h264 @ 000001a5] [error] non-existing PPS 0 referenced".
FFMPEG_EXECUTABLES = frozenset({"ffmpeg", "ffprobe"})
FFMPEG_LOG_ARGS = ("-hide_banner", "-loglevel", "level+info")
FFMPEG_LEVEL_PATTERN = re.compile(
    r"^(?P<context>(?:\[[^\]]* @ [^\]]*\] )*)"
    r"\[(?P<level>panic|fatal|error|warning|info|verbose|debug|trace)\] "
)
# ffmpeg level -> loguru level; None keeps the process's own level.
FFMPEG_LOG_LEVELS: dict[str, str | None] = {
    "panic": "ERROR",
    "fatal": "ERROR",
    "error": "ERROR",
    "warning": "WARNING",
    "info": None,
    "verbose": "DEBUG",
    "debug": "DEBUG",
    "trace": "TRACE",
}


def normalize_line(line: str) -> str:
    return line.rstrip("\r\n")


@lru_cache(maxsize=16)
def _error_pattern(error_flags: frozenset[str]) -> re.Pattern[str] | None:
    flags = sorted({flag.casefold() for flag in error_flags})
    if not flags:
        return None

    return re.compile(r"\b(?:" + "|".join(re.escape(flag) for flag in flags) + r")\b")


def is_error_line(
    line: str,
    error_flags: Iterable[str] = DEFAULT_ERROR_FLAGS,
) -> bool:
    """Whole words only: "terror.mp4" or "error_resilience" are not errors."""
    pattern = _error_pattern(frozenset(error_flags))
    return pattern is not None and pattern.search(line.casefold()) is not None


def with_level_tags(command: Sequence) -> list:
    """ffmpeg/ffprobe ``command`` that tags its messages with their level.

    Left as is when it is not ffmpeg/ffprobe or already sets the log level.
    """
    args = list(command)
    if not args or Path(str(args[0])).stem.casefold() not in FFMPEG_EXECUTABLES:
        return args

    if any(str(arg) in ("-v", "-loglevel") for arg in args[1:]):
        return args

    return [args[0], *FFMPEG_LOG_ARGS, *args[1:]]


def split_level_tag(line: str) -> tuple[str | None, str]:
    """ffmpeg level of a tagged line and the line without the tag; (None, line) if untagged."""
    match = FFMPEG_LEVEL_PATTERN.match(line)
    if match is None:
        return None, line

    return match.group("level"), match.group("context") + line[match.end() :]


def emit_log(
    title: str,
    line: str,
    *,
    log_level: str = "INFO",
) -> None:
    logger.log(log_level, "[{}] {}", title, line)
