from enum import StrEnum, auto
from pathlib import Path
from threading import Lock
from typing import Protocol

from loguru import logger
from PySide6.QtCore import QCoreApplication, QObject

from vformatter.core.concatenator import VideoConcatenator
from vformatter.core.context import AppContext
from vformatter.core.database import VideoRegistry
from vformatter.core.meta import ProbeProcess, VideoMetaProcessor
from vformatter.core.mixins import ReprMixin
from vformatter.core.time_filter import select_by_time_of_day
from vformatter.processes import ProcessState
from vformatter.threads.executor import (
    ProcessFinishedEvent,
    ProcessPoolExecutorThread,
    ProcessQueueExecutorThread,
)
from vformatter.ui.models import VideoDirStatus


class VideoProcessingAction(StrEnum):
    concat = auto()
    scan = auto()


class ItemScan(StrEnum):
    scanned = auto()
    current = auto()  # the record was up to date, nothing was run
    failed = auto()
    stopped = auto()


def scan_status(outcomes: dict[Path, "ItemScan"]) -> VideoDirStatus:
    values = set(outcomes.values())
    if ItemScan.stopped in values:
        return VideoDirStatus.stopped
    if ItemScan.failed in values:
        return VideoDirStatus.error
    return VideoDirStatus.done


class VideoProcessingWorkerProtocol[E](Protocol):
    @property
    def executor(self) -> E: ...

    @property
    def running(self) -> bool: ...

    def start(self, target_dir: Path) -> None | VideoDirStatus: ...
    def stop(self) -> None: ...


class ScanWorker(VideoProcessingWorkerProtocol[ProcessPoolExecutorThread], ReprMixin):
    def __init__(
        self,
        context: AppContext,
        gui_receiver: QObject,
        *,
        meta_processor: VideoMetaProcessor,
    ) -> None:
        self.__context = context
        self.__gui_receiver = gui_receiver

        self.__meta_processor = meta_processor
        # Written from the pool threads: the lock makes "last file of the directory"
        # happen exactly once (a second "done" event started two directories at once).
        self.__progress_lock = Lock()
        self.__indexed_structure: dict[Path, dict[Path, ItemScan]] = {}

    @property
    def executor(self) -> ProcessPoolExecutorThread:
        executor = self.__context.processes.pool_executor

        if executor is None:
            msg = ("[{}] Executor({}) is None", self, ProcessPoolExecutorThread)
            logger.error(*msg)
            raise RuntimeError(msg[0].format(*msg[1:]))

        return executor

    @property
    def running(self) -> bool:
        return self.executor.running

    def stop(self) -> None:
        # Not only RUNNING ones: queued and starting processes must not run either.
        self.executor.stop_all_processes()

    def start(self, target_dir: Path) -> None | VideoDirStatus:
        with self.__progress_lock:
            self.__indexed_structure.clear()

        if not self.__context.concat_structure.data[target_dir].process_it:
            return VideoDirStatus.empty

        self.__kiq_scan(target_dir)
        return None

    def __on_item_scan_finished(self, process: ProbeProcess) -> None:
        item: Path = process.metadata["item"]
        result = process.result
        outcome = ItemScan.failed

        if result.state in {ProcessState.KILLED, ProcessState.CANCELED}:
            outcome = ItemScan.stopped
        else:
            try:
                # 264DV recordings: read from the header, ffprobe was not run.
                model = process.header_model

                if model is None and result.stdout:
                    model = self.__meta_processor.parse_video_info(item, result.stdout)

                if model is not None:
                    self.__meta_processor.update(model)
                    outcome = ItemScan.scanned
            except Exception as e:
                logger.exception("[{}] Error: {}", self, str(e))

        logger.debug("[{}] Item scan finished: {}", process, outcome)

        self.__record(item.parent, item, outcome)

    def __record(self, target_dir: Path, item: Path, outcome: ItemScan) -> None:
        total = len(self.__context.concat_structure.data[target_dir].files)

        with self.__progress_lock:
            outcomes = self.__indexed_structure.setdefault(target_dir, {})
            before = len(outcomes)
            outcomes[item] = outcome

            if not before < total <= len(outcomes):
                return

            finished = dict(outcomes)

        self.__finish_directory(target_dir, finished)

    def __finish_directory(self, target_dir: Path, outcomes: dict[Path, ItemScan]) -> None:
        status = scan_status(outcomes)
        counts = {kind: 0 for kind in ItemScan}
        for outcome in outcomes.values():
            counts[outcome] += 1

        logger.info(
            "[{}] {}: {} file(s) scanned, {} up to date, {} failed, {} stopped",
            self,
            target_dir.as_posix(),
            counts[ItemScan.scanned],
            counts[ItemScan.current],
            counts[ItemScan.failed],
            counts[ItemScan.stopped],
        )

        meta = {
            "processed_dir": target_dir,
            "is_success": status is VideoDirStatus.done,
            "status": status,
            "action": VideoProcessingAction.scan,
        }
        QCoreApplication.postEvent(self.__gui_receiver, ProcessFinishedEvent(None, None, meta))

    def __kiq_scan(self, target_dir: Path) -> None:
        files = list(self.__context.concat_structure.data[target_dir].files.values())
        # One query for the whole directory instead of one per file on the GUI thread.
        outdated = set(self.__meta_processor.files_to_scan(files))

        for file in files:
            if file not in outdated:
                self.__record(target_dir, file, ItemScan.current)
                continue

            p = self.__meta_processor.probe_process(file)

            p.metadata["action"] = VideoProcessingAction.scan
            p.metadata["item"] = file

            self.executor.put(
                p,
                self.__on_item_scan_finished,
            )


class ConcatWorker(VideoProcessingWorkerProtocol[ProcessQueueExecutorThread], ReprMixin):
    def __init__(
        self,
        context: AppContext,
        gui_receiver: QObject,
        *,
        video_concatenator: VideoConcatenator,
        video_registry: VideoRegistry,
    ) -> None:
        self.__context = context
        self.__gui_receiver = gui_receiver

        self.__video_concatenator = video_concatenator
        self.__video_registry = video_registry

    @property
    def executor(self) -> ProcessQueueExecutorThread:
        executor = self.__context.processes.sequential_executor

        if executor is None:
            msg = ("[{}] Executor({}) is None", self, ProcessQueueExecutorThread)
            logger.error(*msg)
            raise RuntimeError(msg[0].format(*msg[1:]))

        return executor

    @property
    def running(self) -> bool:
        return self.executor.running

    def stop(self) -> None:
        # Also a process that is still starting: the executor checks the state itself.
        self.executor.stop_current_process()

    def start(
        self,
        target_dir: Path,
    ) -> VideoDirStatus | None:
        time_filter = self.__context.metadata.filters.time

        if not time_filter.enabled:
            time_interval = None
        else:
            start_at = time_filter.time_from
            end_at = time_filter.time_to

            time_interval = (start_at, end_at) if start_at and end_at else None

        if not self.__context.concat_structure.data[target_dir].process_it:
            return VideoDirStatus.empty

        return self.__kiq_concat(target_dir, time_interval)

    def _get_target_files(
        self,
        target_dir: Path,
        time_interval: tuple[str, str] | None = None,
    ) -> dict[int, Path]:
        if not self.__context.concat_structure.data[target_dir].process_it:
            return {}

        files = self.__context.concat_structure.data[target_dir].files

        if not time_interval:
            return files

        selected = select_by_time_of_day(
            files,
            self.__video_registry.get_many(files.values()),
            *time_interval,
        )

        if selected.without_metadata:
            logger.warning(
                "[{}] {}: {} file(s) have no scan data and are left out by the time filter, "
                "run the scan first: {}",
                self,
                target_dir.as_posix(),
                len(selected.without_metadata),
                ", ".join(path.name for path in selected.without_metadata[:10]),
            )

        logger.info(
            "[{}] {}: {} of {} file(s) recorded within {}-{}",
            self,
            target_dir.as_posix(),
            len(selected.files),
            len(files),
            *time_interval,
        )

        return selected.files

    def __kiq_concat(
        self,
        target_dir: Path,
        time_interval: tuple[str, str] | None = None,
    ) -> VideoDirStatus | None:
        target_files = self._get_target_files(target_dir, time_interval)

        if not target_files:
            return VideoDirStatus.empty

        p = self.__video_concatenator.prepare_run(
            target_dir,
            target_files,
            self.__context.concat_structure.data[target_dir].destination,
        )

        if p is None:
            return VideoDirStatus.empty

        p.metadata["action"] = VideoProcessingAction.concat

        self.executor.put(p)

        return None
