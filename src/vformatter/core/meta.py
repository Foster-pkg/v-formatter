from datetime import datetime, timedelta, timezone
from json import loads
from pathlib import Path
from typing import Iterable

from loguru import logger

from vformatter.core.database import VideoRegistry
from vformatter.core.dvr import is_dvr_file, read_dvr_header
from vformatter.core.mixins import ReprMixin
from vformatter.core.models import VideoMetaModel
from vformatter.core.time_filter import is_record_current
from vformatter.processes import ProcessState
from vformatter.workers.process import FFProcess


class VideoMetaProcessor(ReprMixin):
    def __init__(
        self,
        ffprobe: Path,
        registry: VideoRegistry,
        timeout: int = 30,
    ) -> None:
        self.ffprobe = ffprobe
        self.registry = registry

        self.timeout = timeout

    def update(self, meta_model: VideoMetaModel) -> VideoMetaModel:
        self.registry.upsert(meta_model)
        return meta_model

    def need_update(self, item: Path) -> bool:
        return self._is_outdated(item, self.registry.get_by_path(item))

    def files_to_scan(self, files: Iterable[Path]) -> list[Path]:
        """Files of ``files`` without an up-to-date record, in their order (one query)."""
        files = list(files)
        records = self.registry.get_many(files)
        return [f for f in files if self._is_outdated(f, records.get(f.as_posix()))]

    @staticmethod
    def _is_outdated(item: Path, record: VideoMetaModel | None) -> bool:
        if record is None:
            return True

        if not record.duration and is_dvr_file(item):
            # A 264DV record made before headers were read (start time taken from
            # the file mtime). Raw streams have no duration at all: probing them
            # again would only give the same answer.
            return True

        return not is_record_current(record, item)

    @staticmethod
    def parse_dvr_header(video_path: Path) -> VideoMetaModel | None:
        """Metadata of a 264DV recording from its header, None if not one.

        The header times are the recorder's wall clock without a time zone;
        they are taken as local time of this computer, which is what the
        time-of-day filter compares against.
        """
        header = read_dvr_header(video_path)

        if header is None or header.start is None:
            return None

        start_datetime = header.start.astimezone()
        end_datetime = header.end.astimezone() if header.end else start_datetime

        if end_datetime < start_datetime:
            end_datetime = start_datetime

        video_path_stat = video_path.stat()

        return VideoMetaModel(
            file_path=video_path,
            mtime=video_path_stat.st_mtime,
            size=video_path_stat.st_size,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            duration=(end_datetime - start_datetime).total_seconds(),
        )

    @staticmethod
    def parse_video_info(video_path: Path, output: list[str]) -> VideoMetaModel:
        data = loads(" ".join(output))

        video_path_stat = video_path.stat()

        fmt = data.get("format") or {}
        tags = fmt.get("tags") or {}

        duration_raw = fmt.get("duration")
        creation_time = tags.get("creation_time")

        if duration_raw is None or creation_time is None:
            # Raw elementary streams (genuine `.h264`/`.h265`) carry no
            # container metadata, some containers lack one of the two. Fall back
            # to the file timestamp so the record stays usable for time
            # filtering; a duration ffprobe did report is kept.
            logger.debug(
                "No container metadata for {}, using file mtime as start time",
                video_path,
            )
            start_datetime = datetime.fromtimestamp(
                video_path_stat.st_mtime,
                tz=timezone.utc,
            ).replace(microsecond=0)
            duration = float(duration_raw) if duration_raw is not None else 0

            return VideoMetaModel(
                file_path=video_path,
                mtime=video_path_stat.st_mtime,
                size=video_path_stat.st_size,
                start_datetime=start_datetime,
                end_datetime=start_datetime + timedelta(seconds=duration),
                duration=duration,
            )

        duration = float(duration_raw)
        start_datetime = datetime.fromisoformat(creation_time.replace("Z", "+00:00"))

        return VideoMetaModel(
            file_path=video_path,
            mtime=video_path_stat.st_mtime,
            size=video_path_stat.st_size,
            start_datetime=start_datetime,
            end_datetime=start_datetime + timedelta(seconds=duration),
            duration=duration,
        )

    def probe_process(self, video_path: Path) -> "ProbeProcess":
        """Scan process of one file (run it in a worker thread)."""
        args = [
            self.ffprobe,
            "-v",
            "quiet",
            "-show_entries",
            "format=duration:format_tags=creation_time",
            "-of",
            "json",
            video_path,
        ]

        return ProbeProcess(
            f"FFProbe:{video_path.name}",
            args,
            video_path,
            timeout=self.timeout,
            capture_output=True,
            log_level="DEBUG",
            metadata={"processed_dir": video_path.parent},
        )


class ProbeProcess(FFProcess):
    """ffprobe of one file for the scan; a 264DV recording is answered from its header.

    ffprobe reads such a file as a raw stream: 0.2-5 s a file on real recordings, and
    the scan uses the header times anyway (0.04 ms). ``header_model`` holds them;
    the process then finishes without spawning anything.
    """

    def __init__(self, title: str, command: list, video_path: Path, **kwargs) -> None:
        super().__init__(title, command, **kwargs)
        self.video_path = video_path
        self.header_model: VideoMetaModel | None = None

    def _execute(self) -> None:
        try:
            self.header_model = VideoMetaProcessor.parse_dvr_header(self.video_path)
        except OSError as e:
            logger.debug("[{}] Header not read: {}", self.title, e)

        if self.header_model is None:
            super()._execute()
            return

        self.result.exit_code = 0
        self.result.state = ProcessState.FINISHED
        logger.debug("[{}] 264DV: times from the header, ffprobe skipped", self.title)
