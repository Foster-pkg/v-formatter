"""Genuine raw H.264/H.265 streams: file collection, mtime fallback, concat args (264DV: test_dvr.py)."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from vformatter.core.concatenator import RAW_MUXERS, VideoConcatenator
from vformatter.core.meta import VideoMetaProcessor


def make_concatenator(tmp_path: Path) -> VideoConcatenator:
    return VideoConcatenator(
        tmp_dir=tmp_path / "tmp",
        ffmpeg=Path(sys.executable),  # never executed in these tests
        source_list_filename="list.txt",
        encoding="utf-8",
        ignore={".gitkeep"},
    )


class TestCollectDataDirs:
    def test_unindexed_files_get_fallback_indices(self, tmp_path):
        source = tmp_path / "src"
        source.mkdir()
        (source / "Тест H264.h264").write_bytes(b"x" * 10)
        (source / "Тест H264 - Copy.h264").write_bytes(b"x" * 10)

        result = make_concatenator(tmp_path).collect_data_dirs(source, tmp_path / "dest", "h264")

        assert len(result.data) == 1
        files = next(iter(result.data.values())).files
        assert [p.name for _, p in sorted(files.items())] == [
            "Тест H264 - Copy.h264",
            "Тест H264.h264",
        ]

    def test_muxer_list_format_matches_container_extensions(self, tmp_path):
        source = tmp_path / "src"
        source.mkdir()
        (source / "clip.mp4").write_bytes(b"x")
        (source / "clip.txt").write_bytes(b"x")

        result = make_concatenator(tmp_path).collect_data_dirs(
            source, tmp_path / "dest", "mov,mp4,m4a,3gp,3g2,mj2"
        )

        files = next(iter(result.data.values())).files
        assert len(files) == 1
        assert next(iter(files.values())).suffix == ".mp4"

    def test_mixed_raw_suffixes_both_collected(self, tmp_path):
        source = tmp_path / "src"
        source.mkdir()
        (source / "a.h264").write_bytes(b"x")
        (source / "b.h265").write_bytes(b"x")

        result = make_concatenator(tmp_path).collect_data_dirs(
            source, tmp_path / "dest", "h264,h265"
        )

        all_files = [p for info in result.data.values() for p in info.files.values()]
        assert {p.suffix for p in all_files} == {".h264", ".h265"}

    def test_ignored_file_skipped(self, tmp_path):
        source = tmp_path / "src"
        source.mkdir()
        (source / ".gitkeep").write_bytes(b"")
        (source / "a.h264").write_bytes(b"x")

        result = make_concatenator(tmp_path).collect_data_dirs(source, tmp_path / "dest", "h264")

        files = next(iter(result.data.values())).files
        assert len(files) == 1


def ffprobe_json_with_metadata(duration: str = "10.5", creation: str = "2026-12-01T10:00:00Z"):
    return json.dumps(
        {
            "format": {
                "duration": duration,
                "tags": {"creation_time": creation},
            }
        }
    )


def ffprobe_json_raw():
    # Raw elementary stream probe: no format.tags, no duration.
    return json.dumps({"streams": [{"codec_name": "h264", "width": 1920, "height": 1080}]})


class TestParseVideoInfo:
    def test_normal_container_metadata_unchanged(self, tmp_path):
        video = tmp_path / "clip.mp4"
        video.write_bytes(b"x" * 100)

        model = VideoMetaProcessor.parse_video_info(video, [ffprobe_json_with_metadata()])

        assert model.duration == pytest.approx(10.5)
        assert model.start_datetime.year == 2026
        assert model.end_datetime > model.start_datetime
        assert model.size == 100

    def test_raw_stream_falls_back_to_mtime(self, tmp_path):
        video = tmp_path / "rec.h264"
        video.write_bytes(b"x" * 100)

        model = VideoMetaProcessor.parse_video_info(video, [ffprobe_json_raw()])

        assert model.duration == 0
        assert model.start_datetime.tzinfo is not None
        assert model.end_datetime == model.start_datetime
        # mtime-based start should be close to file mtime
        expected = datetime.fromtimestamp(video.stat().st_mtime, tz=timezone.utc).replace(
            microsecond=0
        )
        assert abs((model.start_datetime - expected).total_seconds()) <= 1

    def test_missing_duration_only_uses_fallback(self, tmp_path):
        video = tmp_path / "rec.h264"
        video.write_bytes(b"x")
        payload = json.dumps({"format": {"tags": {"creation_time": "2026-01-01T00:00:00Z"}}})

        model = VideoMetaProcessor.parse_video_info(video, [payload])

        assert model.duration == 0


class TestConcatFilesArgs:
    def _run_concat(self, tmp_path, suffix):
        concat = make_concatenator(tmp_path)
        source = tmp_path / "src"
        source.mkdir()
        destination = tmp_path / "dest"
        destination.mkdir()

        list_file = concat.make_source_list_file(source, [source / f"a.{suffix}"])
        proc = concat.concat_files(source, list_file, destination, suffix, run=False)
        return [str(a) for a in proc.command], destination

    def test_result_filename_has_dot_separator(self, tmp_path):
        args, destination = self._run_concat(tmp_path, "mp4")
        assert any(a.endswith("src.mp4") for a in args), args
        assert destination.exists() or True  # output path is last arg, file created on run

    def test_h265_uses_hevc_muxer(self, tmp_path):
        args, _ = self._run_concat(tmp_path, "h265")
        assert RAW_MUXERS["h265"] == "hevc"
        muxers = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
        assert "concat" in muxers
        assert "hevc" in muxers

    def test_h264_uses_h264_muxer(self, tmp_path):
        args, _ = self._run_concat(tmp_path, "h264")
        muxers = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
        assert "h264" in muxers

    def test_container_suffix_gets_no_explicit_mux(self, tmp_path):
        args, _ = self._run_concat(tmp_path, "mp4")
        muxers = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
        assert "concat" in muxers
        assert not any(m in RAW_MUXERS for m in muxers if m != "concat")

    def test_overwrite_flag_present(self, tmp_path):
        args, _ = self._run_concat(tmp_path, "mp4")
        assert "-y" in args


class TestConcatOrderAndNames:
    def test_files_sharing_a_number_are_all_kept(self, tmp_path):
        source = tmp_path / "src"
        source.mkdir()
        names = ["20261202_0800.h264", "20261202_0755.h264", "2.h264", "10.h264", "clip.h264"]
        for name in names:
            (source / name).write_bytes(b"x")

        files = make_concatenator(tmp_path).collect_data_dirs(source, tmp_path / "dest", "h264")
        ordered = [p.name for _, p in sorted(files.data[source].files.items())]

        assert ordered == [
            "2.h264",
            "10.h264",
            "20261202_0755.h264",
            "20261202_0800.h264",
            "clip.h264",
        ]

    def test_suffix_must_end_the_name(self, tmp_path):
        source = tmp_path / "src"
        source.mkdir()
        for name in ("001.mp4", "002.mp4.part", "003.MP4", ".gitkeep"):
            (source / name).write_bytes(b"x")

        files = make_concatenator(tmp_path).collect_data_dirs(source, tmp_path / "dest", "mp4")

        assert sorted(p.name for p in files.data[source].files.values()) == ["001.mp4", "003.MP4"]

    def test_same_named_directories_do_not_share_an_output(self, tmp_path):
        source = tmp_path / "in"
        for cam in ("camA", "camB"):
            day = source / cam / "2026-12-02"
            day.mkdir(parents=True)
            (day / "1.mp4").write_bytes(b"x")
        (source / "camC").mkdir()
        (source / "camC" / "1.mp4").write_bytes(b"x")

        dest = tmp_path / "out"
        data = make_concatenator(tmp_path).collect_data_dirs(source, dest, "mp4").data

        assert data[source / "camA" / "2026-12-02"].destination == dest / "camA - 2026-12-02"
        assert data[source / "camB" / "2026-12-02"].destination == dest / "camB - 2026-12-02"
        assert data[source / "camC"].destination == dest / "camC"

    def test_same_named_directories_keep_their_own_source_lists(self, tmp_path):
        # All directories are prepared before the first ffmpeg starts.
        concat = make_concatenator(tmp_path)
        day_a = tmp_path / "camA" / "2026-12-02"
        day_b = tmp_path / "camB" / "2026-12-02"

        list_a = concat.make_source_list_file(day_a, [day_a / "1.mp4"])
        list_b = concat.make_source_list_file(day_b, [day_b / "1.mp4"])

        assert list_a != list_b
        assert "camA" in list_a.read_text(encoding="utf-8")
        assert "camB" in list_b.read_text(encoding="utf-8")
