from __future__ import annotations

from pathlib import Path
from shutil import rmtree
from threading import Lock
from typing import Sequence
from uuid import uuid4

from loguru import logger

from vformatter.core.disk_space import pick_work_root
from vformatter.core.dvr import (
    DvrDemuxCancelled,
    DvrError,
    build_dvr_ffmpeg_args,
    demux_dvr_files,
)
from vformatter.processes import ManagedProcess, ProcessResult, ProcessState
from vformatter.processes.models import ProcessLine, StreamType
from vformatter.processes.runner import ProcessRunner
from vformatter.processes.utils import FFMPEG_LOG_LEVELS, split_level_tag, with_level_tags


class FFProcess(ManagedProcess):
    """ffmpeg/ffprobe run. With ``result_file``, an unsuccessful run removes it.

    Stop means cancel: the process is terminated (not asked to finish with ``q``,
    which made ffmpeg exit with 0 and the half-written file look complete) and
    its result state stays KILLED.

    Messages are logged at the level ffmpeg gives them (``with_level_tags``),
    not by the words in them: a path with "error" in it is not an error, and
    ``Conversion failed!`` is tagged info (the exit code tells the failure).
    stdout is data (ffprobe JSON), logged at DEBUG.
    """

    def __init__(
        self,
        title: str,
        command: list,
        *args,
        result_file: Path | None = None,
        **kwargs,
    ) -> None:
        super().__init__(title, with_level_tags(command), *args, **kwargs)
        self.result_file = result_file
        self._ffmpeg_level: str | None = None

    def _classify_line(self, line: ProcessLine) -> tuple[str, str]:
        if line.stream is StreamType.STDOUT:
            return line.text, "DEBUG"

        tag, text = split_level_tag(line.text)

        if tag is not None:
            self._ffmpeg_level = FFMPEG_LOG_LEVELS[tag] or self.log_level
        elif self._ffmpeg_level is None:
            # Nothing tagged yet: the command sets its own log level.
            return super()._classify_line(line)

        # An untagged line continues the message above it.
        return text, self._ffmpeg_level

    def stop(
        self,
        force: bool = False,
        timeout: int | float = 2,
    ) -> None:
        logger.debug("[{}] Stopping FF process", self)
        super().stop(force, timeout)

    def _after_execute(self) -> None:
        self._remove_incomplete_result()

    def _remove_incomplete_result(self) -> None:
        if self.result_file is None or self.result.success:
            return

        try:
            if self.result_file.exists():
                self.result_file.unlink()
                logger.warning(
                    "[{}] Removed incomplete result {} ({})",
                    self.title,
                    self.result_file.as_posix(),
                    self.result.state,
                )
        except OSError as e:
            logger.error(
                "[{}] Cannot remove incomplete result {}: {}",
                self.title,
                self.result_file.as_posix(),
                e,
            )


class ConcatProcess(FFProcess):
    """ffmpeg concat that copies every stream; the audio is re-encoded only when the
    output container refuses it as is (ffmpeg then fails at once, writing the header).

    Copying only the video re-encoded the audio of every run: 8 min of 720p + AAC took
    2.89 s instead of 0.23 s and came out at the encoder's default 70 kbit/s instead of
    128. A container that cannot hold the source audio is e.g. A-law in a QuickTime
    file named ``.mp4``: then ``fallback_command`` (audio re-encoded) runs instead.
    """

    HEADER_ERRORS = ("Could not write header", "not currently supported in container")

    def __init__(self, title: str, command: list, fallback_command: list, **kwargs) -> None:
        super().__init__(title, command, **kwargs)
        self.fallback_command = with_level_tags(fallback_command)

    def _execute(self) -> None:
        super()._execute()

        if not self._copy_refused():
            return

        logger.warning(
            "[{}] The container cannot take the audio as is, re-encoding the audio",
            self.title,
        )
        self.command = self.fallback_command
        self.runner = ProcessRunner(self.command)
        self.result = ProcessResult()
        self._ffmpeg_level = None
        super()._execute()

    def _copy_refused(self) -> bool:
        if self._stop_event.is_set() or self.command is self.fallback_command:
            return False

        if self.result.state is not ProcessState.FINISHED or self.result.exit_code == 0:
            return False

        return any(
            marker in line for line in self.result.error_lines for marker in self.HEADER_ERRORS
        )


class DvrConcatProcess(FFProcess):
    """Concatenate 264DV DVR recordings (see ``core.dvr``) into an MP4 file.

    ``run()`` has two phases in the executor thread: demux the recordings
    into elementary streams in ``work_dir`` (pure Python, takes as long as
    reading the files), then mux them with ffmpeg. The process is RUNNING
    during both, so the regular stop button works in either; the temporary
    streams are removed at the end.

    The streams are about as large as the recordings: ``work_dir`` is made in
    the first of ``work_roots`` with room for them (and for the result, when
    it is on the same disk); no room anywhere fails the run before demuxing.
    """

    VIDEO_ES_NAME = "video.es"
    AUDIO_RAW_NAME = "audio.raw"
    WORK_DIR_SUFFIX = ".vformatter-tmp"

    def __init__(
        self,
        title: str,
        ffmpeg: Path,
        sources: Sequence[Path],
        work_roots: Sequence[Path],
        result_file: Path,
        *,
        metadata: dict | None = None,
    ) -> None:
        # The ffmpeg command is known only after demuxing.
        super().__init__(title, [ffmpeg], metadata=metadata, result_file=result_file)

        self.ffmpeg = ffmpeg
        self.sources = list(sources)
        self.work_roots = list(work_roots)
        self.work_dir: Path | None = None

        self._phase_lock = Lock()
        self._ffmpeg_phase = False

    def run(self) -> ProcessResult:
        with self._lock:
            if self.result.state is ProcessState.CANCELED:
                logger.debug("[{}] Is canceled, skip execution", self.title)
                return self.result

            if self.result.state is not ProcessState.CREATED:
                msg = "[{}] Process already executed", self.title
                raise RuntimeError(msg[0].format(*msg[1:]))

            self.result.state = ProcessState.RUNNING

        try:
            self._run_phases()
        finally:
            if self.work_dir is not None:
                rmtree(self.work_dir, ignore_errors=True)

        self._after_execute()

        if self.callbacks.on_finished:
            self.callbacks.on_finished(self.result)

        return self.result

    def _run_phases(self) -> None:
        if self._stop_event.is_set():
            logger.warning("[{}] Stopped before demuxing", self.title)
            self._finish_without_ffmpeg(ProcessState.KILLED)
            return

        sources_size = sum(f.stat().st_size for f in self.sources if f.is_file())
        try:
            work_root = pick_work_root(
                self.work_roots,
                sources_size,
                self.result_file.parent,
                sources_size,
            )
        except OSError as e:
            message = f"Cannot start: {e}"
            logger.error("[{}] {}", self.title, message)
            self.result.error_lines.append(message)
            self._finish_without_ffmpeg(ProcessState.FAILED)
            return

        self.work_dir = (
            work_root / f"{self.result_file.stem}-{uuid4().hex[:8]}{self.WORK_DIR_SUFFIX}"
        )
        self.work_dir.mkdir(parents=True)
        video_es = self.work_dir / self.VIDEO_ES_NAME
        audio_raw = self.work_dir / self.AUDIO_RAW_NAME

        logger.info(
            "[{}] Demuxing {} 264DV file(s) into {}",
            self.title,
            len(self.sources),
            self.work_dir.as_posix(),
        )

        try:
            demuxed = demux_dvr_files(
                self.sources,
                video_es,
                audio_raw,
                should_stop=self._stop_event.is_set,
            )
        except DvrDemuxCancelled:
            logger.warning("[{}] Stopped while demuxing", self.title)
            self._finish_without_ffmpeg(ProcessState.KILLED)
            return
        except (DvrError, OSError) as e:
            logger.error("[{}] 264DV demux failed: {}", self.title, e)
            self._finish_without_ffmpeg(ProcessState.FAILED)
            return

        for skipped in demuxed.skipped_files:
            logger.warning("[{}] Skipped: {}", self.title, skipped.as_posix())

        self.command = with_level_tags(
            build_dvr_ffmpeg_args(
                self.ffmpeg,
                demuxed,
                video_es,
                audio_raw,
                self.result_file,
            )
        )
        self.runner = ProcessRunner(self.command)

        with self._phase_lock:
            if self._stop_event.is_set():
                self._finish_without_ffmpeg(ProcessState.KILLED)
                return

            self._ffmpeg_phase = True

        self._execute()

    def _finish_without_ffmpeg(self, state: ProcessState) -> None:
        self.result.state = state

    def stop(
        self,
        force: bool = False,
        timeout: int | float = 2,
    ) -> None:
        with self._phase_lock:
            if not self._ffmpeg_phase:
                logger.debug("[{}] Stop requested while demuxing", self)
                self._stop_event.set()
                return

        try:
            super().stop(force, timeout)
        except RuntimeError as e:
            # ffmpeg is being spawned right now: fall back to the stop flag.
            logger.debug("[{}] Stop before ffmpeg started: {}", self, e)
            self._stop_event.set()
