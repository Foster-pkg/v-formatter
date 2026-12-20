"""Time-of-day filter of the concat: which files of a directory were recorded in a window.

The directory listing stays the source of files (no subdirectories, no deleted files);
the scan's records in the DB only supply each file's start time. A file without a
usable record — never scanned, scan failed, changed since the scan — cannot be placed
in time and is reported instead of being dropped silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Mapping

from vformatter.core.models import VideoMetaModel


@dataclass(slots=True)
class TimeFilterResult:
    files: dict[int, Path] = field(default_factory=dict)  # 1-based, in recording order
    without_metadata: list[Path] = field(default_factory=list)
    outside_window: int = 0


def parse_hhmm(value: str) -> time:
    hours, minutes = map(int, value.split(":"))
    return time(hours, minutes)


def in_time_window(moment: time, start: time, end: time) -> bool:
    """Minute-precise and inclusive; ``start > end`` spans midnight, ``start == end`` is all day."""
    moment = moment.replace(second=0, microsecond=0)

    if start == end:
        return True
    if start < end:
        return start <= moment <= end
    return moment >= start or moment <= end


def is_record_current(record: VideoMetaModel, path: Path) -> bool:
    """The record describes the file as it is now (same check as the scan's need_update)."""
    try:
        stat = path.stat()
    except OSError:
        return False
    return record.mtime == stat.st_mtime and record.size == stat.st_size


def select_by_time_of_day(
    files: Mapping[int, Path],
    records: Mapping[str, VideoMetaModel],
    start: str,
    end: str,
) -> TimeFilterResult:
    """Files of ``files`` whose recording started within ``start``-``end`` local time.

    ``records`` is keyed by ``Path.as_posix()``. Ties in start time keep the
    directory order.
    """
    start_t, end_t = parse_hhmm(start), parse_hhmm(end)
    result = TimeFilterResult()
    selected: list[tuple[object, int, Path]] = []

    for index, path in sorted(files.items()):
        record = records.get(path.as_posix())
        if record is None or not is_record_current(record, path):
            result.without_metadata.append(path)
            continue

        local_start = record.start_datetime.astimezone()
        if in_time_window(local_start.time(), start_t, end_t):
            selected.append((local_start, index, path))
        else:
            result.outside_window += 1

    selected.sort(key=lambda item: (item[0], item[1]))
    result.files = {position: path for position, (_, _, path) in enumerate(selected, start=1)}
    return result
