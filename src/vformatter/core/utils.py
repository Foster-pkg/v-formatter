from argparse import ArgumentParser
from pathlib import Path

import humanize

from vformatter.core.logs import setup_logging
from vformatter.core.models import ArgsModel, VideoFormat
from vformatter.processes import ManagedProcess
from vformatter.ui.i18n import get_windows_ui_language
from vformatter.ui.models import Lang

# File extensions of DVR recordings. `h264` is an ffmpeg demuxer name too, but
# `h265` is not (the raw HEVC format is `hevc`), so both are appended to the
# parsed list explicitly. 264DV DVR files (`core.dvr`) are joined into MP4;
# genuine raw streams are joined into the same raw format.
_EXTRA_FORMATS = [
    VideoFormat(
        extension="h264",
        description="H.264: DVR 264DV recordings -> MP4, raw streams -> h264",
        demuxing=True,
        muxing=True,
        device=False,
    ),
    VideoFormat(
        extension="h265",
        description="H.265/HEVC: DVR 264DV recordings -> MP4, raw streams -> hevc",
        demuxing=True,
        muxing=True,
        device=False,
    ),
]


def get_supported_formats(ffmpeg: Path) -> list[VideoFormat]:
    res = ManagedProcess(
        "FFMpeg",
        [ffmpeg, "-formats"],
        error_flags=frozenset(),
        log_level="DEBUG",
        capture_output=True,
    ).run()

    formats_list = []

    start_parsing = False

    for line in res.stdout:
        if "---" in line:
            start_parsing = True
            continue

        if not start_parsing or not line.strip():
            continue

        flags = set(line.strip().split(maxsplit=1)[0])

        content = line[4:].strip().split(maxsplit=1)

        if content:
            fmt_name = content[0]
            description = content[1] if len(content) > 1 else ""

            formats_list.append(
                VideoFormat(
                    extension=fmt_name,
                    description=description,
                    demuxing="D" in flags,
                    muxing="E" in flags,
                    device="d" in flags,
                )
            )

    # `ffmpeg -formats` lists only the underlying demuxer names (h264/hevc);
    # the user-facing h265 extension is added on top.
    for extra in _EXTRA_FORMATS:
        if not any(fmt.extension == extra.extension for fmt in formats_list):
            formats_list.append(extra)

    return formats_list


def parse_args(argv: list[str] | None = None) -> ArgsModel:
    parser = ArgumentParser(prog="vformatter")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    return ArgsModel.model_validate(vars(args))


def startup(
    default_locale: Lang,
    rotation: str,
    retention: str,
    compression: str,
    file_format: str,
    encoding: str,
    console_format: str,
    verbose: bool = False,
    log_file: str | None = None,
) -> None:
    humanize.i18n.activate(get_windows_ui_language(default_locale))

    setup_logging(
        rotation,
        retention,
        compression,
        file_format,
        encoding,
        console_format,
        verbose,
        log_file,
    )
