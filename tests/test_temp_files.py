"""Per-run temporary directories and the free-space check of 264DV runs."""

import os
from pathlib import Path

import pytest

from vformatter.core import disk_space
from vformatter.core.disk_space import InsufficientSpaceError, pick_work_root, with_margin
from vformatter.core.run_temp import LOCK_FILE_NAME, RunTempDir, remove_stale_run_dirs

windows_only = pytest.mark.skipif(os.name != "nt", reason="relies on Windows file locking")


class TestRunTempDir:
    def test_each_run_gets_its_own_directory(self, tmp_path):
        first, second = RunTempDir(tmp_path), RunTempDir(tmp_path)
        try:
            assert first.path != second.path
            assert first.path.parent == second.path.parent == tmp_path
        finally:
            first.cleanup()
            second.cleanup()

    def test_cleanup_removes_only_its_own_directory(self, tmp_path):
        mine, other = RunTempDir(tmp_path), RunTempDir(tmp_path)
        (mine.path / "list.txt").write_text("x")

        mine.cleanup()

        assert not mine.path.exists()
        assert other.path.is_dir()
        other.cleanup()

    @windows_only
    def test_cleanup_with_a_file_in_use_logs_instead_of_raising(self, tmp_path):
        run = RunTempDir(tmp_path)
        busy = (run.path / "busy.bin").open("w")
        try:
            run.cleanup()

            assert (run.path / "busy.bin").exists()
        finally:
            busy.close()


@windows_only
class TestRemoveStaleRunDirs:
    def test_running_copy_is_left_alone(self, tmp_path):
        alive = RunTempDir(tmp_path)
        (alive.path / "video.es").write_bytes(b"x")
        try:
            assert remove_stale_run_dirs(tmp_path) == []
            assert (alive.path / "video.es").exists()
        finally:
            alive.cleanup()

    def test_directory_of_a_gone_run_is_removed(self, tmp_path):
        crashed = tmp_path / "run-123-deadbeef"
        crashed.mkdir()
        (crashed / LOCK_FILE_NAME).write_text("")
        (crashed / "video.es").write_bytes(b"x")

        assert remove_stale_run_dirs(tmp_path) == [crashed]
        assert not crashed.exists()

    def test_directory_being_created_and_foreign_ones_are_kept(self, tmp_path):
        creating = tmp_path / "run-1-00000000"  # no lock yet
        creating.mkdir()
        foreign = tmp_path / "something-else"
        foreign.mkdir()
        (foreign / LOCK_FILE_NAME).write_text("")

        assert remove_stale_run_dirs(tmp_path) == []
        assert creating.exists() and foreign.exists()

    def test_keep_and_missing_root(self, tmp_path):
        run = RunTempDir(tmp_path)
        run._lock.close()  # as if it had crashed, but it is ours
        run._lock = None

        assert remove_stale_run_dirs(tmp_path, keep=run.path) == []
        assert remove_stale_run_dirs(tmp_path / "missing") == []
        run.cleanup()


GIB = 1 << 30


@pytest.fixture
def volumes(monkeypatch):
    """Fake disks: {path: (volume id, free bytes)} looked up by the nearest listed parent."""
    layout: dict[Path, tuple[int, int]] = {}

    def lookup(path: Path) -> tuple[int, int]:
        for candidate in (path, *path.parents):
            if candidate in layout:
                return layout[candidate]
        raise AssertionError(f"unexpected path {path}")

    monkeypatch.setattr(disk_space, "volume_of", lambda path: lookup(path)[0])
    monkeypatch.setattr(disk_space, "free_bytes", lambda path: lookup(path)[1])
    return layout


class TestPickWorkRoot:
    def test_first_root_with_room_wins(self, volumes):
        temp, out = Path("C:/temp"), Path("D:/out")
        volumes.update({temp: (1, 10 * GIB), out: (2, 10 * GIB)})

        assert pick_work_root([temp, out], GIB, out, GIB) == temp

    def test_root_sharing_the_result_disk_needs_room_for_both(self, volumes):
        temp, out = Path("D:/temp"), Path("D:/out")
        volumes.update({temp: (1, with_margin(GIB) + 1), out: (1, with_margin(GIB) + 1)})

        with pytest.raises(InsufficientSpaceError, match="temporary files"):
            pick_work_root([temp, out], GIB, out, GIB)

        volumes.update({temp: (1, with_margin(2 * GIB)), out: (1, with_margin(2 * GIB))})
        assert pick_work_root([temp, out], GIB, out, GIB) == temp

    def test_full_system_disk_falls_back_to_the_result_disk(self, volumes):
        temp, out = Path("C:/temp"), Path("D:/out")
        volumes.update({temp: (1, GIB // 2), out: (2, 10 * GIB)})

        assert pick_work_root([temp, out], GIB, out, GIB) == out

    def test_no_room_for_the_result_is_reported_first(self, volumes):
        temp, out = Path("C:/temp"), Path("D:/out")
        volumes.update({temp: (1, 10 * GIB), out: (2, GIB // 2)})

        with pytest.raises(InsufficientSpaceError, match="for the result in D:/out"):
            pick_work_root([temp, out], GIB, out, GIB)

    def test_real_disk(self, tmp_path):
        assert pick_work_root([tmp_path], 1, tmp_path, 1) == tmp_path
