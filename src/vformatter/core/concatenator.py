import os
import re
from collections import Counter
from pathlib import Path
from re import compile as re_compile
from re import escape as re_escape
from uuid import uuid4

from loguru import logger

from vformatter.core.dvr import DVR_OUTPUT_SUFFIX, is_dvr_file
from vformatter.core.models import VideoDestinationInfoModel, VideosStructureModel
from vformatter.processes import ProcessResult
from vformatter.workers.process import ConcatProcess, DvrConcatProcess, FFProcess

# Raw elementary streams (genuine Annex B `.h264`/`.h265` files): the output
# extension is not a container ffmpeg can guess a muxer from, and there is no
# `h265` muxer at all (the raw HEVC muxer is named `hevc`). 264DV DVR
# recordings use the same extensions but are a container: see `core.dvr`.
RAW_MUXERS: dict[str, str] = {
    "h264": "h264",
    "h265": "hevc",
}


DUPLICATE_NAME_SEPARATOR = " - "


def concat_list_quote(path: str) -> str:
    """``path`` quoted for an ffmpeg concat list: a ``'`` inside is written as ``'\\''``.

    Unescaped, "John's trip.mp4" ended the quoted path early and the whole
    directory failed with "Impossible to open '.../Johns'".
    """
    return "'" + path.replace("'", "'\\''") + "'"


def destination_names(source: Path, directories: list[Path]) -> dict[Path, str]:
    """Output folder name per source directory: its own name, unless that is taken twice."""
    counts = Counter(directory.name for directory in directories)
    names: dict[Path, str] = {}

    for directory in sorted(directories):
        if counts[directory.name] == 1:
            names[directory] = directory.name
            continue

        relative = directory.relative_to(source).parts or (source.name,)
        names[directory] = DUPLICATE_NAME_SEPARATOR.join(relative)

    # Pathological leftovers ("a - b/c" vs "a/b - c"): number them.
    seen: Counter[str] = Counter()
    for directory in sorted(directories):
        seen[names[directory]] += 1
        if seen[names[directory]] > 1:
            names[directory] = f"{names[directory]} ({seen[names[directory]]})"

    return names


class VideoConcatenator:
    def __init__(
        self,
        tmp_dir: Path,
        ffmpeg: Path,
        source_list_filename: str,
        encoding: str,
        ignore: set[str] | None = None,
    ) -> None:
        self.tmp_dir = tmp_dir / uuid4().hex
        self.ffmpeg = ffmpeg
        self.source_list_filename = source_list_filename
        self.encoding = encoding
        self.ignore = ignore or set()

    def collect_data_dirs(
        self,
        source: Path,
        destination: Path,
        target_suffix: str,
    ) -> VideosStructureModel:
        """Video files of ``source`` grouped by directory, in concat order.

        Order: files whose name starts with a number by that number, then the rest;
        the name breaks ties, so "001_a"/"001_b" or "20261202_0755"/"20261202_0800"
        are all kept (one numeric key per file used to drop all but the last).
        Each directory concatenates into ``destination/<its name>``; directories
        sharing a name get their path below ``source`` instead, so they do not
        overwrite each other's result.
        """
        # `video_format` may be a muxer list ("mov,mp4,m4a,..."), in which case
        # source files are matched by their container extensions.
        suffixes = sorted(
            {part.strip().lstrip(".").lower() for part in target_suffix.split(",") if part.strip()}
        )
        # Grouped alternation: an ungrouped `a|b` would bind below the `$`
        # anchor and silently match the wrong things.
        target_suffix_parts = f"({'|'.join(re_escape(s) for s in suffixes)})"
        suffix_pattern = re_compile(rf"\.{target_suffix_parts}$", re.IGNORECASE)
        index_pattern = re_compile(r"^(\d+)")

        entries: dict[Path, list[tuple[tuple[int, int, str], Path]]] = {}

        # os.walk takes the entry type from the directory listing; rglob + is_file()
        # made one stat per file on the GUI thread (20 000 files: 508 -> ~40 ms).
        for dirpath, _, filenames in os.walk(source):
            parent = Path(dirpath)

            for name in filenames:
                if name in self.ignore or not suffix_pattern.search(name):
                    logger.debug("Skipping: {}", (parent / name).as_posix())
                    continue

                match = index_pattern.match(name)
                if match:
                    key = (0, int(match.group(1)), name.casefold())
                else:
                    key = (1, 0, name.casefold())

                entries.setdefault(parent, []).append((key, parent / name))

        names = destination_names(source, list(entries))
        videos_structure = VideosStructureModel()

        for parent in sorted(entries):
            ordered = [item for _, item in sorted(entries[parent])]
            videos_structure.data[parent] = VideoDestinationInfoModel(
                destination=destination / names[parent],
                files={position: item for position, item in enumerate(ordered, start=1)},
            )

        return videos_structure

    def make_source_list_file(
        self,
        source: Path,
        source_files: list[Path],
    ) -> Path:
        # Every directory is prepared before the first ffmpeg starts: same-named
        # directories must not share (and overwrite) one list.
        source_list_dir = self.tmp_dir / f"{source.name}-{uuid4().hex[:8]}"
        source_list_dir.mkdir(parents=True, exist_ok=True)
        source_list_path = source_list_dir / self.source_list_filename

        with source_list_path.open(mode="w", encoding=self.encoding) as f:
            f.writelines(
                [f"file {concat_list_quote(f.absolute().as_posix())}\n" for f in source_files]
            )

        logger.info(
            "Written source list file: {}",
            source_list_path.absolute().as_posix(),
        )
        return source_list_path

    def concat_files(
        self,
        source: Path,
        source_list_file: Path,
        destination: Path,
        target_suffix: str,
        *,
        run: bool = True,
    ) -> FFProcess | ProcessResult:
        result_filename = f"{source.name}.{target_suffix}"
        result_file = destination / result_filename
        result_file.unlink(missing_ok=True)

        inputs = [
            self.ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            source_list_file,
        ]
        output: list = []

        # Raw H.265 outputs must use ffmpeg's `hevc` muxer; there is no
        # `h265` muxer, so pass the explicit format instead of letting
        # ffmpeg guess from the extension.
        raw_mux = RAW_MUXERS.get(target_suffix)
        if raw_mux:
            output.extend(["-f", raw_mux])

        output.append(result_file)

        title = f"FFMpeg|Current: {source.name}"
        p = ConcatProcess(
            title,
            [*inputs, "-c", "copy", *output],
            [*inputs, "-c:v", "copy", *output],
            metadata={
                "processed_dir": source,
            },
            result_file=result_file,
        )

        if run:
            return p.run()

        return p

    def make_dvr_concat_process(
        self,
        source: Path,
        source_files: list[Path],
        destination: Path,
    ) -> DvrConcatProcess:
        """264DV recordings are demuxed and muxed into `<dir>.mp4`.

        ffmpeg cannot read them as raw streams: the result would carry the
        DVR frame headers and the audio inside the video stream, start on
        undecodable frames and play at a guessed 25 fps. The demuxed streams
        go to the temporary directory, or next to the result when the system
        disk has no room for them.
        """
        result_file = destination / f"{source.name}.{DVR_OUTPUT_SUFFIX}"
        result_file.unlink(missing_ok=True)

        return DvrConcatProcess(
            f"FFMpeg|Current: {source.name}",
            self.ffmpeg,
            source_files,
            [self.tmp_dir, result_file.parent],
            result_file,
            metadata={
                "processed_dir": source,
            },
        )

    def __prepare_dir_proc(
        self,
        source: Path,
        source_files: dict[int, Path],
        destination: Path,
    ) -> FFProcess | ProcessResult | None:
        if not source_files:
            return None

        sorted_indices = sorted(source_files.keys())
        sorted_files = [source_files[idx] for idx in sorted_indices]
        target_suffix = sorted_files[0].suffix.lstrip(".")

        # One small read on the GUI thread; the demuxer checks every file.
        if is_dvr_file(sorted_files[0]):
            return self.make_dvr_concat_process(source, sorted_files, destination)

        list_file = self.make_source_list_file(source, sorted_files)
        return self.concat_files(
            source,
            list_file,
            destination,
            target_suffix,
            run=False,
        )

    def prepare_run(
        self,
        source: Path,
        source_files: dict[int, Path],
        destination: Path,
    ) -> FFProcess | None:
        if not source.is_dir():
            raise NotADirectoryError(source)

        destination.mkdir(parents=True, exist_ok=True)

        return self.__prepare_dir_proc(  # type: ignore
            source,
            source_files,
            destination,
        )
