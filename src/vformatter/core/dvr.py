"""264DV DVR recordings: header parsing and demuxing to elementary streams.

Cheap DVR/NVR recorders (Xiongmai/XMeye firmware family) save footage as
``*.h264`` / ``*.h265`` files that are *not* raw Annex B streams: a 1 KiB
``264DV`` header is followed by proprietary frames that wrap the H.264/HEVC
NAL units and interleave G.711 audio and info records. FFmpeg has no demuxer
for it: probed as raw ``h264``/``hevc`` (score 1 of 100) it treats the frame
headers and the audio as broken NAL units, starts on P-frames without
parameter sets and guesses 25 fps. Format notes: ``docs/DVR_264DV.md``.

Layout (little endian)::

    0x000  b"264DV\\0\\0\\0"
    0x008  u32  recording start, packed DVR date-time (see decode_dvr_datetime)
    0x00C  u32  recording end, packed DVR date-time
    ...    unknown fields, zero padding
    0x400  frames: 00 00 01 <type> <type header> <payload>
           FC  video key frame  16 B: codec u8, fps u8, width/8 u8, height/8 u8,
                                       date-time u32, length u32
           FD  video frame       8 B: length u32
           FA  audio frame       8 B: codec u8, rate code u8, length u16
           F9  info record       8 B: subtype u8, ? u8, length u16
           FE  auxiliary frame  16 B like FC (payload skipped)

Between frames there may be junk (a partial frame at the start of a file,
0xFF padding): the parser resynchronizes on the next frame marker.
"""

from __future__ import annotations

import mmap
import struct
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from loguru import logger

DVR_MAGIC = b"264DV"
DVR_HEADER_SIZE = 0x400

FRAME_START = b"\x00\x00\x01"
FRAME_KEY = 0xFC
FRAME_VIDEO = 0xFD
FRAME_AUDIO = 0xFA
FRAME_INFO = 0xF9
FRAME_AUX = 0xFE
FRAME_TYPES = frozenset({FRAME_KEY, FRAME_VIDEO, FRAME_AUDIO, FRAME_INFO, FRAME_AUX})

# Video codec byte of a key frame -> ffmpeg raw demuxer name.
VIDEO_CODECS: dict[int, str] = {
    0x02: "h264",
    0x03: "hevc",
}

# Audio codec byte -> (ffmpeg raw demuxer name, silence byte). G.711 is 8 kHz
# mono by definition; other codecs are dropped with a warning.
AUDIO_CODECS: dict[int, tuple[str, int]] = {
    0x0E: ("alaw", 0xD5),
}
AUDIO_SAMPLE_RATE = 8000

# A frame longer than this is treated as a corrupted header.
MAX_FRAME_LENGTH = 32 * 1024 * 1024


class DvrError(Exception):
    """A 264DV recording cannot be demuxed."""


class DvrDemuxCancelled(DvrError):
    """Demuxing was stopped on request."""


def decode_dvr_datetime(value: int) -> datetime | None:
    """Decode a packed DVR date-time into a naive wall-clock ``datetime``.

    Bit fields, low to high: second 6, minute 6, hour 5, day 5, month 4,
    year-2000 6. It is *not* a unix timestamp: read as one it jumps by four
    extra seconds on every minute boundary. The value carries no time zone:
    it is the recorder's local clock. Returns None for an invalid value.
    """
    second = value & 0x3F
    minute = (value >> 6) & 0x3F
    hour = (value >> 12) & 0x1F
    day = (value >> 17) & 0x1F
    month = (value >> 22) & 0x0F
    year = 2000 + (value >> 26)

    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class DvrHeader:
    start: datetime | None
    end: datetime | None


def is_dvr_file(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(len(DVR_MAGIC)) == DVR_MAGIC
    except OSError:
        return False


def read_dvr_header(path: Path) -> DvrHeader | None:
    """Return the header of a 264DV file, or None if it is not one."""
    try:
        with path.open("rb") as f:
            head = f.read(16)
    except OSError:
        return None

    if len(head) < 16 or not head.startswith(DVR_MAGIC):
        return None

    start_raw, end_raw = struct.unpack_from("<II", head, 8)

    return DvrHeader(
        start=decode_dvr_datetime(start_raw),
        end=decode_dvr_datetime(end_raw),
    )


@dataclass(slots=True)
class DvrDemuxResult:
    codec: str
    fps: int
    width: int
    height: int
    video_frames: int = 0
    audio_codec: str | None = None
    audio_bytes: int = 0
    dropped_frames: int = 0
    skipped_files: list[Path] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.video_frames / self.fps if self.fps else 0.0

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None and self.audio_bytes > 0


@dataclass(slots=True)
class _FileStats:
    video_frames: int = 0
    dropped_frames: int = 0
    junk_bytes: int = 0
    truncated: bool = False
    rejected: bool = False
    audio: bytearray = field(default_factory=bytearray)


class _DvrDemuxer:
    def __init__(
        self,
        video_out,
        audio_out,
        should_stop: Callable[[], bool],
    ) -> None:
        self.video_out = video_out
        self.audio_out = audio_out
        self.should_stop = should_stop

        self.result: DvrDemuxResult | None = None

        self.audio_codec_byte: int | None = None
        self.audio_silence = b""
        self.unsupported_audio: set[int] = set()

    def demux(self, sources: Sequence[Path]) -> DvrDemuxResult:
        skipped: list[Path] = []

        for source in sources:
            if not self._demux_file(source):
                skipped.append(source)

        if self.result is None or self.result.video_frames == 0:
            raise DvrError("No decodable video (no key frame) in the 264DV files")

        self.result.skipped_files = skipped
        return self.result

    # ------------------------------------------------------------------
    def _demux_file(self, path: Path) -> bool:
        with path.open("rb") as f:
            if f.read(len(DVR_MAGIC)) != DVR_MAGIC:
                logger.warning("Not a 264DV file, skipped: {}", path.as_posix())
                return False

            try:
                mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            except ValueError:  # empty file
                logger.warning("Empty 264DV file, skipped: {}", path.as_posix())
                return False

            with mm:
                stats = self._walk(path, mm)

        if stats.rejected:
            return False

        if stats.video_frames == 0:
            logger.warning("No key frame in 264DV file, skipped: {}", path.as_posix())
            return False

        frames_before = self.result.video_frames
        self.result.video_frames += stats.video_frames
        self.result.dropped_frames += stats.dropped_frames
        self._write_audio(stats.audio, frames_before, self.result.video_frames)

        logger.debug(
            "264DV demuxed {}: frames={}, dropped before key frame={}, junk bytes={}{}",
            path.name,
            stats.video_frames,
            stats.dropped_frames,
            stats.junk_bytes,
            ", truncated last frame" if stats.truncated else "",
        )
        return True

    def _walk(self, path: Path, mm: mmap.mmap) -> _FileStats:
        stats = _FileStats()
        size = len(mm)
        pos = DVR_HEADER_SIZE
        seen_key = False

        while pos + 8 <= size:
            if self.should_stop():
                raise DvrDemuxCancelled()

            frame_type = mm[pos + 3]

            if mm[pos : pos + 3] != FRAME_START or frame_type not in FRAME_TYPES:
                nxt = mm.find(FRAME_START, pos + 1)
                if nxt < 0:
                    stats.junk_bytes += size - pos
                    break
                stats.junk_bytes += nxt - pos
                pos = nxt
                continue

            if frame_type in (FRAME_KEY, FRAME_AUX):
                header_size = 16
                if pos + header_size > size:
                    stats.truncated = True
                    break
                length = struct.unpack_from("<I", mm, pos + 12)[0]
            elif frame_type == FRAME_VIDEO:
                header_size = 8
                length = struct.unpack_from("<I", mm, pos + 4)[0]
            else:
                header_size = 8
                length = struct.unpack_from("<H", mm, pos + 6)[0]

            if length > MAX_FRAME_LENGTH:
                # Corrupted header: resync from the next byte.
                stats.junk_bytes += 1
                pos += 1
                continue

            payload_start = pos + header_size
            end = payload_start + length

            if end > size:
                # Usually the last frame cut off by the recorder; a corrupted
                # length in the middle of the file is resynced past instead.
                stats.truncated = True
                stats.junk_bytes += 1
                pos += 1
                continue

            if frame_type == FRAME_KEY and not seen_key:
                if not self._accept_key_frame(path, mm, pos):
                    # A codec other than the one of the output.
                    return _FileStats(rejected=True)
                seen_key = True

            if frame_type in (FRAME_KEY, FRAME_VIDEO):
                if seen_key:
                    self.video_out.write(mm[payload_start:end])
                    stats.video_frames += 1
                else:
                    # Frames before the first key frame reference pictures
                    # and parameter sets that are not in this file.
                    stats.dropped_frames += 1
            elif frame_type == FRAME_AUDIO and seen_key:
                # Audio before the first key frame is dropped with the video.
                self._take_audio(mm[pos + 4], mm[payload_start:end], stats.audio)

            pos = end

        return stats

    def _take_audio(self, codec: int, payload: bytes, audio: bytearray) -> None:
        if self.audio_codec_byte is None and codec in AUDIO_CODECS:
            self.audio_codec_byte = codec
            name, silence = AUDIO_CODECS[codec]
            self.audio_silence = bytes([silence])
            self.result.audio_codec = name

        if codec == self.audio_codec_byte:
            audio += payload
        elif codec not in self.unsupported_audio:
            self.unsupported_audio.add(codec)
            logger.warning("264DV audio codec {:#04x} is not supported, dropped", codec)

    def _accept_key_frame(self, path: Path, mm: mmap.mmap, pos: int) -> bool:
        codec_byte, fps, width8, height8 = mm[pos + 4 : pos + 8]
        codec = VIDEO_CODECS.get(codec_byte & 0x0F)

        if codec is None:
            raise DvrError(f"Unsupported 264DV video codec {codec_byte:#04x} in {path.name}")

        if fps <= 0 or fps > 120:
            logger.warning("Invalid 264DV frame rate {} in {}, using 25", fps, path.name)
            fps = 25

        if self.result is None:
            self.result = DvrDemuxResult(
                codec=codec,
                fps=fps,
                width=width8 * 8,
                height=height8 * 8,
            )
            return True

        if codec != self.result.codec:
            logger.warning(
                "264DV file {} is {}, the output is {}: skipped",
                path.name,
                codec,
                self.result.codec,
            )
            return False

        if fps != self.result.fps or (width8 * 8, height8 * 8) != (
            self.result.width,
            self.result.height,
        ):
            logger.warning(
                "264DV file {} is {}x{}@{}, the output is {}x{}@{}: playback may be off",
                path.name,
                width8 * 8,
                height8 * 8,
                fps,
                self.result.width,
                self.result.height,
                self.result.fps,
            )

        return True

    # ------------------------------------------------------------------
    def _write_audio(self, audio: bytearray, frames_before: int, frames_after: int) -> None:
        """Write this file's audio aligned to its video duration.

        Each file's audio is padded with silence or trimmed so that audio and
        video stay in sync across file boundaries; files without audio after
        the first one with audio get silence.
        """
        result = self.result
        if result is None or result.audio_codec is None:
            return

        expected_start = round(frames_before / result.fps * AUDIO_SAMPLE_RATE)
        expected_end = round(frames_after / result.fps * AUDIO_SAMPLE_RATE)

        if result.audio_bytes < expected_start:
            # Audio appears for the first time: earlier files get silence.
            self.audio_out.write(self.audio_silence * (expected_start - result.audio_bytes))
            result.audio_bytes = expected_start

        share = expected_end - expected_start
        chunk = bytes(audio[:share])
        if len(chunk) < share:
            chunk += self.audio_silence * (share - len(chunk))

        self.audio_out.write(chunk)
        result.audio_bytes += len(chunk)


def demux_dvr_files(
    sources: Sequence[Path],
    video_out: Path,
    audio_out: Path,
    should_stop: Callable[[], bool] = lambda: False,
) -> DvrDemuxResult:
    """Demux 264DV recordings, in order, into one elementary stream per type.

    ``video_out`` gets Annex B H.264/HEVC starting at the first key frame of
    every file; ``audio_out`` gets raw G.711 aligned to the video (it stays
    empty when the recordings have no supported audio). Raises DvrError if
    there is nothing to output and DvrDemuxCancelled when ``should_stop``
    returns True.
    """
    with (
        video_out.open("wb", buffering=1024 * 1024) as v,
        audio_out.open("wb", buffering=256 * 1024) as a,
    ):
        result = _DvrDemuxer(v, a, should_stop).demux(sources)

    logger.info(
        "264DV demuxed {} file(s): {} {}x{}@{} fps, {} frames ({:.1f} s), audio: {}, "
        "dropped {} frame(s) before key frames",
        len(sources) - len(result.skipped_files),
        result.codec,
        result.width,
        result.height,
        result.fps,
        result.video_frames,
        result.duration,
        result.audio_codec if result.has_audio else "none",
        result.dropped_frames,
    )
    return result


DVR_OUTPUT_SUFFIX = "mp4"
DVR_AUDIO_BITRATE = "32k"


def build_dvr_ffmpeg_args(
    ffmpeg: Path,
    demuxed: DvrDemuxResult,
    video_es: Path,
    audio_raw: Path,
    result_file: Path,
) -> list[str | Path]:
    """ffmpeg command that muxes demuxed 264DV streams into an MP4 file.

    Video is stream-copied. Raw elementary streams carry no timestamps, so
    the frame rate comes from the key frame header (``-r`` on the input) and
    ``setts`` numbers the frames explicitly; DVR streams are I/P only, so
    pts = dts. G.711 is not allowed in MP4 and is encoded to AAC.
    """
    fps = demuxed.fps

    args: list[str | Path] = [
        ffmpeg,
        "-y",
        "-r",
        str(fps),
        "-f",
        demuxed.codec,
        "-i",
        video_es,
    ]

    if demuxed.has_audio:
        args += [
            "-f",
            demuxed.audio_codec,
            "-ar",
            str(AUDIO_SAMPLE_RATE),
            "-ch_layout",
            "mono",
            "-i",
            audio_raw,
        ]

    args += ["-map", "0:v:0"]

    if demuxed.has_audio:
        args += ["-map", "1:a:0"]

    args += ["-c:v", "copy", "-bsf:v", f"setts=ts=N/({fps}*TB)"]

    if demuxed.has_audio:
        args += ["-c:a", "aac", "-b:a", DVR_AUDIO_BITRATE]

    args += ["-movflags", "+faststart", "-f", "mp4", result_file]

    return args
