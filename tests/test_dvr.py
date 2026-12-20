"""264DV DVR recordings: header, demux, ffmpeg args, concat and scan wiring.

Synthetic files follow the layout described in `core/dvr.py`; the end-to-end
test wraps a real H.264/HEVC stream encoded by the vendored ffmpeg into 264DV
frames and checks the MP4 that DvrConcatProcess produces.
"""

import json
import struct
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

from vformatter.core import disk_space  # noqa: E402
from vformatter.core.concatenator import VideoConcatenator  # noqa: E402
from vformatter.core.database import Registry, VideoRegistry  # noqa: E402
from vformatter.core.dvr import (  # noqa: E402
    AUDIO_SAMPLE_RATE,
    DVR_HEADER_SIZE,
    DvrDemuxCancelled,
    DvrError,
    build_dvr_ffmpeg_args,
    decode_dvr_datetime,
    demux_dvr_files,
    is_dvr_file,
    read_dvr_header,
)
from vformatter.core.meta import VideoMetaProcessor  # noqa: E402
from vformatter.processes import ProcessState  # noqa: E402
from vformatter.workers.process import ConcatProcess, DvrConcatProcess  # noqa: E402

FFMPEG = REPO_ROOT / "binaries" / "ffmpeg.exe"
FFPROBE = REPO_ROOT / "binaries" / "ffprobe.exe"

ALAW_SILENCE = b"\xd5"


# --------------------------------------------------------------------------- #
# Synthetic 264DV builders                                                    #
# --------------------------------------------------------------------------- #


def pack_dt(dt: datetime) -> int:
    return (
        (dt.year - 2000) << 26
        | dt.month << 22
        | dt.day << 17
        | dt.hour << 12
        | dt.minute << 6
        | dt.second
    )


def key_frame(payload: bytes, codec: int = 0x02, fps: int = 20, w: int = 640, h: int = 360):
    return (
        b"\x00\x00\x01\xfc"
        + bytes([codec, fps, w // 8, h // 8])
        + struct.pack("<II", 0, len(payload))
        + payload
    )


def p_frame(payload: bytes) -> bytes:
    return b"\x00\x00\x01\xfd" + struct.pack("<I", len(payload)) + payload


def audio_frame(payload: bytes, codec: int = 0x0E) -> bytes:
    return b"\x00\x00\x01\xfa" + bytes([codec, 0x02]) + struct.pack("<H", len(payload)) + payload


def info_frame() -> bytes:
    return b"\x00\x00\x01\xf9" + bytes([0x06, 0x14]) + struct.pack("<H", 16) + b"\x00" * 16


def write_dvr(
    path: Path,
    frames: list[bytes],
    start: datetime = datetime(2026, 12, 2, 7, 55, 22),
    end: datetime = datetime(2026, 12, 2, 7, 57, 3),
) -> Path:
    header = b"264DV\x00\x00\x00" + struct.pack("<II", pack_dt(start), pack_dt(end))
    path.write_bytes(header.ljust(DVR_HEADER_SIZE, b"\x00") + b"".join(frames))
    return path


def demux(tmp_path: Path, sources: list[Path], **kwargs):
    video, audio = tmp_path / "v.es", tmp_path / "a.raw"
    result = demux_dvr_files(sources, video, audio, **kwargs)
    return result, video.read_bytes(), audio.read_bytes()


# --------------------------------------------------------------------------- #
# Header                                                                      #
# --------------------------------------------------------------------------- #


class TestHeader:
    def test_packed_datetime_of_real_samples(self):
        # Values from real recordings; the on-screen clock shows 07:55:20 on
        # the first frame. Read as unix time they gave 2026-11-23 17:54:30.
        assert decode_dvr_datetime(0x6B047DD6) == datetime(2026, 12, 2, 7, 55, 22)
        assert decode_dvr_datetime(0x6B048EF8) == datetime(2026, 12, 2, 8, 59, 56)

    def test_minute_boundary_is_one_second(self):
        a = datetime(2026, 12, 2, 8, 59, 59)
        b = datetime(2026, 12, 2, 9, 0, 0)
        assert (decode_dvr_datetime(pack_dt(b)) - decode_dvr_datetime(pack_dt(a))).seconds == 1

    def test_invalid_value_is_none(self):
        assert decode_dvr_datetime(0) is None  # month 0, day 0

    def test_read_header(self, tmp_path):
        f = write_dvr(tmp_path / "a.h264", [])
        header = read_dvr_header(f)
        assert is_dvr_file(f)
        assert header.start == datetime(2026, 12, 2, 7, 55, 22)
        assert header.end == datetime(2026, 12, 2, 7, 57, 3)

    def test_not_dvr(self, tmp_path):
        raw = tmp_path / "raw.h264"
        raw.write_bytes(b"\x00\x00\x00\x01\x67" + b"\x00" * 64)
        assert not is_dvr_file(raw)
        assert read_dvr_header(raw) is None
        assert read_dvr_header(tmp_path / "missing.h264") is None


# --------------------------------------------------------------------------- #
# Demux                                                                       #
# --------------------------------------------------------------------------- #


class TestDemux:
    def test_video_starts_at_key_frame_and_skips_junk(self, tmp_path):
        f = write_dvr(
            tmp_path / "a.h264",
            [
                b"\x12\x34partial frame tail",  # junk at the start of a file
                p_frame(b"LEAD1"),
                audio_frame(b"\x01" * 100),  # before the key frame: dropped
                p_frame(b"LEAD2"),
                key_frame(b"KEY"),
                info_frame(),
                p_frame(b"P1"),
                b"\xff" * 300,  # padding in the middle of a file
                p_frame(b"P2"),
                p_frame(b"CUT")[:-2],  # last frame cut off by the recorder
            ],
        )

        result, video, audio = demux(tmp_path, [f])

        assert video == b"KEY" + b"P1" + b"P2"
        assert (result.codec, result.fps, result.width, result.height) == ("h264", 20, 640, 360)
        assert result.video_frames == 3
        assert result.dropped_frames == 2
        assert not result.has_audio
        assert audio == b""

    def test_hevc_codec(self, tmp_path):
        f = write_dvr(tmp_path / "a.h265", [key_frame(b"K", codec=0x03, fps=25)])
        result, _, _ = demux(tmp_path, [f])
        assert (result.codec, result.fps) == ("hevc", 25)

    def test_audio_is_aligned_to_video_per_file(self, tmp_path):
        # 20 fps: 4 frames = 0.2 s = 1600 G.711 samples per file.
        long_audio = write_dvr(
            tmp_path / "1.h265",
            [key_frame(b"K")] + [p_frame(b"P")] * 3 + [audio_frame(b"\x01" * 1024)] * 2,
        )
        short_audio = write_dvr(
            tmp_path / "2.h265",
            [key_frame(b"K"), audio_frame(b"\x02" * 1000)] + [p_frame(b"P")] * 3,
        )
        no_audio = write_dvr(tmp_path / "3.h265", [key_frame(b"K")] + [p_frame(b"P")] * 3)

        result, _, audio = demux(tmp_path, [long_audio, short_audio, no_audio])

        per_file = round(4 / 20 * AUDIO_SAMPLE_RATE)
        assert result.audio_codec == "alaw"
        assert result.audio_bytes == len(audio) == 3 * per_file
        assert audio[:per_file] == b"\x01" * per_file  # trimmed
        assert audio[per_file : 2 * per_file] == b"\x02" * 1000 + ALAW_SILENCE * (per_file - 1000)
        assert audio[2 * per_file :] == ALAW_SILENCE * per_file  # no audio: silence

    def test_audio_appearing_later_gets_leading_silence(self, tmp_path):
        silent = write_dvr(tmp_path / "1.h265", [key_frame(b"K")] + [p_frame(b"P")] * 3)
        loud = write_dvr(
            tmp_path / "2.h265",
            [key_frame(b"K")] + [p_frame(b"P")] * 3 + [audio_frame(b"\x03" * 1600)],
        )

        _, _, audio = demux(tmp_path, [silent, loud])

        assert audio == ALAW_SILENCE * 1600 + b"\x03" * 1600

    def test_unsupported_audio_codec_dropped(self, tmp_path):
        f = write_dvr(tmp_path / "a.h265", [key_frame(b"K"), audio_frame(b"\x01" * 10, codec=0x7)])
        result, _, audio = demux(tmp_path, [f])
        assert not result.has_audio
        assert audio == b""

    def test_codec_mismatch_and_foreign_files_skipped(self, tmp_path):
        h264 = write_dvr(tmp_path / "1.h264", [key_frame(b"A", codec=0x02)])
        hevc = write_dvr(tmp_path / "2.h264", [key_frame(b"B", codec=0x03)])
        no_key = write_dvr(tmp_path / "3.h264", [p_frame(b"C")])
        raw = tmp_path / "4.h264"
        raw.write_bytes(b"\x00\x00\x00\x01\x67raw")

        result, video, _ = demux(tmp_path, [h264, hevc, no_key, raw])

        assert video == b"A"
        assert result.skipped_files == [hevc, no_key, raw]

    def test_nothing_to_output_raises(self, tmp_path):
        f = write_dvr(tmp_path / "a.h264", [p_frame(b"P")])
        with pytest.raises(DvrError):
            demux(tmp_path, [f])

    def test_stop_request_cancels(self, tmp_path):
        f = write_dvr(tmp_path / "a.h264", [key_frame(b"K")])
        with pytest.raises(DvrDemuxCancelled):
            demux(tmp_path, [f], should_stop=lambda: True)


# --------------------------------------------------------------------------- #
# ffmpeg command, concatenator and process wiring                             #
# --------------------------------------------------------------------------- #


def _demuxed(tmp_path: Path, with_audio: bool):
    frames = [key_frame(b"K", codec=0x03, fps=25)]
    if with_audio:
        frames.append(audio_frame(b"\x01" * 320))
    result, _, _ = demux(tmp_path, [write_dvr(tmp_path / "a.h265", frames)])
    return result


class TestFfmpegArgs:
    def test_with_audio(self, tmp_path):
        args = [
            str(a)
            for a in build_dvr_ffmpeg_args(
                Path("ffmpeg"), _demuxed(tmp_path, True), Path("v.es"), Path("a.raw"), Path("o.mp4")
            )
        ]

        assert args[:8] == ["ffmpeg", "-y", "-r", "25", "-f", "hevc", "-i", "v.es"]
        assert ["-f", "alaw", "-ar", "8000"] == args[8:12]
        assert "a.raw" in args and "1:a:0" in args
        assert args[args.index("-c:v") + 1] == "copy"
        assert args[args.index("-bsf:v") + 1] == "setts=ts=N/(25*TB)"
        assert args[args.index("-c:a") + 1] == "aac"
        assert args[-3:] == ["-f", "mp4", "o.mp4"]

    def test_without_audio(self, tmp_path):
        args = [
            str(a)
            for a in build_dvr_ffmpeg_args(
                Path("ffmpeg"),
                _demuxed(tmp_path, False),
                Path("v.es"),
                Path("a.raw"),
                Path("o.mp4"),
            )
        ]

        assert "a.raw" not in args
        assert "-c:a" not in args
        assert args.count("-i") == 1


def make_concatenator(tmp_path: Path) -> VideoConcatenator:
    return VideoConcatenator(
        tmp_dir=tmp_path / "tmp",
        ffmpeg=FFMPEG,
        source_list_filename="list.txt",
        encoding="utf-8",
    )


class TestConcatenator:
    def test_dvr_folder_gets_dvr_process_and_mp4_output(self, tmp_path):
        source = tmp_path / "cam1"
        source.mkdir()
        write_dvr(source / "Файл H264.h264", [key_frame(b"K")])
        write_dvr(source / "Файл H264 - Copy.h264", [key_frame(b"K")])

        concat = make_concatenator(tmp_path)
        structure = concat.collect_data_dirs(source, tmp_path / "out", "h264")
        info = structure.data[source]

        p = concat.prepare_run(source, info.files, info.destination)

        assert isinstance(p, DvrConcatProcess)
        assert p.result_file == tmp_path / "out" / "cam1" / "cam1.mp4"
        assert len(p.sources) == 2
        assert p.metadata["processed_dir"] == source

    def test_raw_stream_keeps_ffmpeg_concat(self, tmp_path):
        source = tmp_path / "raw"
        source.mkdir()
        (source / "a.h264").write_bytes(b"\x00\x00\x00\x01\x67raw")

        concat = make_concatenator(tmp_path)
        info = concat.collect_data_dirs(source, tmp_path / "out", "h264").data[source]
        p = concat.prepare_run(source, info.files, info.destination)

        assert isinstance(p, ConcatProcess)
        assert "concat" in [str(a) for a in p.command]


class TestDvrConcatProcess:
    def _process(self, tmp_path: Path, frames: list[bytes]) -> DvrConcatProcess:
        f = write_dvr(tmp_path / "a.h264", frames)
        return DvrConcatProcess(
            "test",
            FFMPEG,
            [f],
            [tmp_path / "work"],
            tmp_path / "out.mp4",
        )

    def test_stop_before_or_during_demux_kills_without_ffmpeg(self, tmp_path):
        p = self._process(tmp_path, [key_frame(b"K")])
        p.stop()

        res = p.run()

        assert res.state is ProcessState.KILLED
        assert res.exit_code is None
        assert p.work_dir is None  # nothing was written
        assert not (tmp_path / "out.mp4").exists()

    def test_demux_failure_is_failed_state(self, tmp_path):
        p = self._process(tmp_path, [p_frame(b"no key frame")])

        res = p.run()

        assert res.state is ProcessState.FAILED
        assert not res.success
        assert p.work_dir.parent == tmp_path / "work"
        assert list((tmp_path / "work").iterdir()) == []

    def test_no_room_anywhere_fails_before_demuxing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(disk_space, "free_bytes", lambda path: 0)
        p = self._process(tmp_path, [key_frame(b"K")])

        res = p.run()

        assert res.state is ProcessState.FAILED
        assert "not enough free space" in res.error_lines[0]
        assert p.work_dir is None
        assert not (tmp_path / "work").exists()

    def test_streams_go_next_to_the_result_when_temp_is_full(self, tmp_path, monkeypatch):
        temp_root = tmp_path / "temp"
        temp_root.mkdir()
        roomy = 1 << 40
        monkeypatch.setattr(
            disk_space,
            "free_bytes",
            lambda path: 0 if temp_root in (path, *path.parents) else roomy,
        )
        monkeypatch.setattr(disk_space, "volume_of", lambda path: 1)
        f = write_dvr(tmp_path / "a.h264", [p_frame(b"no key frame")])
        out = tmp_path / "out"
        out.mkdir()
        p = DvrConcatProcess("test", FFMPEG, [f], [temp_root, out], out / "a.mp4")

        p.run()

        assert p.work_dir.parent == out
        assert p.work_dir.name.endswith(DvrConcatProcess.WORK_DIR_SUFFIX)
        assert not p.work_dir.exists()


# --------------------------------------------------------------------------- #
# Scan metadata                                                               #
# --------------------------------------------------------------------------- #


class TestMeta:
    def test_header_times_as_local_wall_clock(self, tmp_path):
        f = write_dvr(tmp_path / "a.h264", [key_frame(b"K")])

        model = VideoMetaProcessor.parse_dvr_header(f)

        assert model.start_datetime.tzinfo is not None
        assert model.start_datetime.replace(tzinfo=None) == datetime(2026, 12, 2, 7, 55, 22)
        assert model.duration == 101

    def test_not_dvr_returns_none(self, tmp_path):
        raw = tmp_path / "a.h264"
        raw.write_bytes(b"\x00\x00\x00\x01\x67")
        assert VideoMetaProcessor.parse_dvr_header(raw) is None

    def test_records_without_duration_are_rescanned(self, tmp_path):
        reg = Registry(tmp_path / "t.db", VideoRegistry)
        reg.init()
        try:
            f = write_dvr(tmp_path / "a.h264", [key_frame(b"K")])
            meta = VideoMetaProcessor(FFPROBE, reg.videos)
            fresh = VideoMetaProcessor.parse_dvr_header(f)
            # What the mtime fallback stored before headers were read.
            stale = fresh.model_copy(update={"duration": 0, "end_datetime": fresh.start_datetime})
            meta.update(stale)

            assert meta.need_update(f)

            meta.update(VideoMetaProcessor.parse_dvr_header(f))

            assert not meta.need_update(f)
        finally:
            reg.close()


# --------------------------------------------------------------------------- #
# End to end with the vendored ffmpeg                                         #
# --------------------------------------------------------------------------- #


def _ffmpeg_available() -> bool:
    # A Git LFS pointer instead of the binary is a few hundred bytes.
    return FFMPEG.is_file() and FFMPEG.stat().st_size > 1024 * 1024 and FFPROBE.is_file()


def _split_access_units(es: bytes, codec: str) -> list[tuple[bool, bytes]]:
    """Split an Annex B stream into (is_key, access unit) by its slices."""
    starts = []
    i = es.find(b"\x00\x00\x01")
    while i >= 0:
        starts.append(i + 3)
        i = es.find(b"\x00\x00\x01", i + 3)

    units: list[tuple[bool, bytes]] = []
    prefix = b""
    for n, s in enumerate(starts):
        end = starts[n + 1] - 3 if n + 1 < len(starts) else len(es)
        nal = b"\x00\x00\x00\x01" + es[s:end].rstrip(b"\x00")
        if codec == "h264":
            nal_type = es[s] & 0x1F
            is_slice, is_key = nal_type in (1, 5), nal_type == 5
        else:
            nal_type = (es[s] >> 1) & 0x3F
            is_slice, is_key = nal_type < 32, 16 <= nal_type <= 21
        prefix += nal
        if is_slice:
            units.append((is_key, prefix))
            prefix = b""
    return units


@pytest.mark.skipif(not _ffmpeg_available(), reason="binaries/ffmpeg.exe is not available")
@pytest.mark.parametrize(
    ("codec", "encoder", "codec_byte", "suffix"),
    [("h264", "libx264", 0x02, "h264"), ("hevc", "libx265", 0x03, "h265")],
)
def test_end_to_end_mp4(tmp_path, codec, encoder, codec_byte, suffix):
    fps, seconds, files = 10, 2, 2
    es_path = tmp_path / f"src.{codec}"
    alaw_path = tmp_path / "src.alaw"
    params = ["-x265-params", "log-level=error:bframes=0"] if encoder == "libx265" else ["-bf", "0"]
    subprocess.run(
        [FFMPEG, "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate={fps}:duration={seconds}",
         "-c:v", encoder, "-g", str(fps), *params, "-f", codec, es_path],
        check=True,
    )  # fmt: skip
    subprocess.run(
        [FFMPEG, "-v", "error", "-y",
         "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=8000:duration={seconds}",
         "-ac", "1", "-f", "alaw", alaw_path],
        check=True,
    )  # fmt: skip

    units = _split_access_units(es_path.read_bytes(), codec)
    alaw = alaw_path.read_bytes()
    assert len(units) == fps * seconds and units[0][0]

    frames: list[bytes] = [p_frame(b"\x00\x00\x00\x01\x41orphan")]  # dropped: before key frame
    for n, (is_key, unit) in enumerate(units):
        frames.append(key_frame(unit, codec_byte, fps, 320, 240) if is_key else p_frame(unit))
        if n % (fps // 2) == 0:
            chunk = alaw[n * 800 : n * 800 + 4000]  # 0.5 s of audio
            if chunk:
                frames.append(audio_frame(chunk))

    source = tmp_path / "cam"
    source.mkdir()
    for k in range(files):
        write_dvr(source / f"{k:04d} rec.{suffix}", frames)

    concat = VideoConcatenator(tmp_path / "tmp", FFMPEG, "list.txt", "utf-8")
    info = concat.collect_data_dirs(source, tmp_path / "out", suffix).data[source]
    p = concat.prepare_run(source, info.files, info.destination)

    res = p.run()

    assert res.success, res.error_lines
    assert not p.work_dir.exists()

    probe = json.loads(
        subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,r_frame_rate,nb_frames:format=duration",
             "-of", "json", p.result_file],
            check=True, capture_output=True, text=True,
        ).stdout
    )  # fmt: skip
    streams = {s["codec_type"]: s for s in probe["streams"]}

    assert streams["video"]["codec_name"] == codec
    assert streams["video"]["r_frame_rate"] == f"{fps}/1"
    assert int(streams["video"]["nb_frames"]) == files * fps * seconds
    assert streams["audio"]["codec_name"] == "aac"
    assert float(probe["format"]["duration"]) == pytest.approx(files * seconds, abs=0.2)

    decode = subprocess.run(
        [FFMPEG, "-v", "error", "-i", p.result_file, "-f", "null", "-"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert decode.returncode == 0
    assert decode.stderr.strip() == ""
