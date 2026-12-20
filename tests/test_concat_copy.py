"""Concat copies every stream; the audio is re-encoded only when the container refuses it."""

import json
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

from vformatter.core.concatenator import VideoConcatenator  # noqa: E402
from vformatter.workers.process import ConcatProcess  # noqa: E402

FFMPEG = REPO_ROOT / "binaries" / "ffmpeg.exe"
FFPROBE = REPO_ROOT / "binaries" / "ffprobe.exe"

needs_ffmpeg = pytest.mark.skipif(
    not FFMPEG.is_file() or FFMPEG.stat().st_size < 1024 * 1024,
    reason="ffmpeg is a Git LFS pointer",
)


def concat(tmp_path: Path, sources: list[Path], suffix: str) -> ConcatProcess:
    concatenator = VideoConcatenator(tmp_path / "tmp", FFMPEG, "list.txt", "utf-8")
    source_dir = sources[0].parent
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    list_file = concatenator.make_source_list_file(source_dir, sources)
    return concatenator.concat_files(source_dir, list_file, out, suffix, run=False)


def make_clip(path: Path, audio: list[str], fmt: list[str] = (), rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [FFMPEG, "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10:duration=1",
         "-f", "lavfi", "-i", f"sine=sample_rate={rate}:duration=1",
         "-c:v", "libx264", "-preset", "ultrafast", *audio, *fmt, "-shortest", path],
        check=True,
    )  # fmt: skip
    return path


def audio_stream(path: Path) -> dict:
    probe = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=codec_name,bit_rate", "-of", "json", path],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    return json.loads(probe.stdout)["streams"][0]


def test_every_stream_is_copied_with_a_video_only_fallback(tmp_path):
    p = concat(tmp_path, [tmp_path / "src" / "a.mp4"], "mp4")
    args = [str(a) for a in p.command]
    fallback = [str(a) for a in p.fallback_command]

    assert args[args.index("-c") + 1] == "copy"
    assert "-c:v" in fallback and "-c" not in fallback
    assert args[-1] == fallback[-1]


@needs_ffmpeg
def test_aac_is_copied_not_re_encoded(tmp_path):
    clips = [
        make_clip(tmp_path / "src" / f"{n}.mp4", ["-c:a", "aac", "-b:a", "128k"], rate=48000)
        for n in (1, 2)
    ]
    p = concat(tmp_path, clips, "mp4")

    res = p.run()

    assert res.success, res.error_lines
    assert p.command is not p.fallback_command
    source, result = audio_stream(clips[0]), audio_stream(p.result_file)
    assert result["codec_name"] == "aac"
    # Copied: the bit rate of the source, not the encoder default (~70k here).
    assert abs(int(result["bit_rate"]) - int(source["bit_rate"])) < int(source["bit_rate"]) * 0.1


@needs_ffmpeg
def test_audio_the_container_refuses_is_re_encoded(tmp_path):
    # A-law in a QuickTime file named .mp4, as some recorders write it.
    clips = [
        make_clip(tmp_path / "src" / f"{n}.mp4", ["-c:a", "pcm_alaw"], ["-f", "mov"])
        for n in (1, 2)
    ]
    p = concat(tmp_path, clips, "mp4")

    res = p.run()

    assert res.success, res.error_lines
    assert p.command is p.fallback_command
    assert audio_stream(p.result_file)["codec_name"] == "aac"


def test_apostrophe_in_a_path_is_escaped_for_the_concat_list():
    from vformatter.core.concatenator import concat_list_quote

    assert concat_list_quote("D:/v/John's trip.mp4") == "'D:/v/John'\\''s trip.mp4'"
    assert concat_list_quote("D:/v/plain.mp4") == "'D:/v/plain.mp4'"


@needs_ffmpeg
def test_files_with_an_apostrophe_are_concatenated(tmp_path):
    clips = [
        make_clip(tmp_path / "John's camera" / f"John's {n}.mp4", ["-c:a", "aac"]) for n in (1, 2)
    ]
    p = concat(tmp_path, clips, "mp4")

    res = p.run()

    assert res.success, res.error_lines
    assert p.result_file.stat().st_size > 0
