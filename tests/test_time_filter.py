"""Time-of-day filter of the concat (core.time_filter) and its DB lookup.

History: the first version compared raw UTC `strftime('%H:%M')` against UTC
bounds and inverted the window east of UTC (2026-12-19); the second selected
files from the DB with `LIKE '<dir>/%'`, which pulled in subdirectories and
deleted files and silently dropped unscanned ones (2026-12-20).
"""

import os
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from vformatter.core.database import Registry, VideoRegistry
from vformatter.core.models import VideoMetaModel
from vformatter.core.time_filter import in_time_window, select_by_time_of_day

LOCAL_TZ = datetime.now().astimezone().tzinfo


@pytest.fixture()
def registry(tmp_path: Path) -> VideoRegistry:
    reg = Registry(tmp_path / "test.db", VideoRegistry)
    reg.init()
    yield reg.videos
    reg.close()


def make_file(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"x" * 10)
    return path


def record(path: Path, start: datetime, duration: float = 60) -> VideoMetaModel:
    stat = path.stat()
    return VideoMetaModel(
        file_path=path,
        mtime=stat.st_mtime,
        size=stat.st_size,
        start_datetime=start,
        end_datetime=start + timedelta(seconds=duration),
        duration=duration,
    )


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 2, hour, minute, tzinfo=LOCAL_TZ)


def records_by_path(*items: VideoMetaModel) -> dict[str, VideoMetaModel]:
    return {item.file_path.as_posix(): item for item in items}


class TestInTimeWindow:
    def test_full_day(self):
        assert in_time_window(time(0, 0), time(0, 0), time(23, 59))
        assert in_time_window(time(23, 59, 59), time(0, 0), time(23, 59))

    def test_inclusive_minutes(self):
        assert in_time_window(time(12, 0, 59), time(10, 0), time(12, 0))
        assert not in_time_window(time(12, 1), time(10, 0), time(12, 0))

    def test_across_midnight(self):
        assert in_time_window(time(23, 30), time(22, 0), time(2, 0))
        assert in_time_window(time(1, 30), time(22, 0), time(2, 0))
        assert not in_time_window(time(12, 0), time(22, 0), time(2, 0))

    def test_zero_length_is_all_day(self):
        assert in_time_window(time(5, 0), time(12, 0), time(12, 0))


class TestSelectByTimeOfDay:
    def test_orders_by_start_and_renumbers(self, tmp_path: Path):
        a, b, c = (make_file(tmp_path, n) for n in ("a.mp4", "b.mp4", "c.mp4"))
        records = records_by_path(record(a, at(9)), record(b, at(8)), record(c, at(13)))

        result = select_by_time_of_day({1: a, 2: b, 3: c}, records, "07:00", "12:00")

        assert result.files == {1: b, 2: a}
        assert result.outside_window == 1
        assert result.without_metadata == []

    def test_equal_start_keeps_directory_order(self, tmp_path: Path):
        a, b = make_file(tmp_path, "a.h264"), make_file(tmp_path, "b.h264")
        records = records_by_path(record(b, at(8), 0), record(a, at(8), 0))

        assert select_by_time_of_day({1: a, 2: b}, records, "00:00", "23:59").files == {
            1: a,
            2: b,
        }

    def test_unscanned_and_changed_files_are_reported(self, tmp_path: Path):
        scanned, unscanned, changed = (make_file(tmp_path, n) for n in ("s.mp4", "u.mp4", "c.mp4"))
        records = records_by_path(record(scanned, at(8)), record(changed, at(8)))
        changed.write_bytes(b"y" * 99)  # re-recorded after the scan

        result = select_by_time_of_day(
            {1: scanned, 2: unscanned, 3: changed}, records, "00:00", "23:59"
        )

        assert result.files == {1: scanned}
        assert result.without_metadata == [unscanned, changed]

    def test_utc_records_compare_in_local_time(self, tmp_path: Path):
        """The 2026-12-19 regression: records stored in UTC, the window is local time."""
        path = make_file(tmp_path, "a.mp4")
        utc_record = record(path, at(10).astimezone(timezone.utc))  # ffprobe creation_time

        result = select_by_time_of_day({1: path}, records_by_path(utc_record), "09:59", "10:00")

        assert result.files == {1: path}


class TestRegistryLookup:
    def test_get_many_is_exact(self, registry: VideoRegistry, tmp_path: Path):
        folder = tmp_path / "cam_1"  # "_" was a LIKE wildcard
        own = make_file(folder, "a.mp4")
        nested = make_file(folder / "sub", "b.mp4")
        sibling = make_file(tmp_path / "camX1", "c.mp4")
        for path in (own, nested, sibling):
            registry.upsert(record(path, at(8)))

        found = registry.get_many([own])

        assert list(found) == [own.as_posix()]

    def test_get_many_chunks(self, registry: VideoRegistry, tmp_path: Path):
        paths = [make_file(tmp_path, f"{i:04d}.mp4") for i in range(1200)]
        for path in paths:
            registry.upsert(record(path, at(8)))

        assert len(registry.get_many(paths)) == 1200


def test_processed_at_is_per_record(tmp_path: Path) -> None:
    first = record(make_file(tmp_path, "a.mp4"), at(8))
    os.utime(tmp_path / "a.mp4")
    second = record(make_file(tmp_path, "b.mp4"), at(8))
    assert second.processed_at >= first.processed_at
    assert VideoMetaModel.model_fields["processed_at"].default_factory is not None
