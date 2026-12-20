from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import Callable


class StreamType(StrEnum):
    STDOUT = auto()
    STDERR = auto()


class ProcessState(StrEnum):
    CREATED = auto()
    STARTING = auto()
    RUNNING = auto()
    CANCELED = auto()
    FINISHED = auto()
    TIMEOUT = auto()
    KILLED = auto()
    FAILED = auto()


@dataclass(slots=True, frozen=True)
class ProcessLine:
    text: str
    stream: StreamType


@dataclass(slots=True)
class ProcessResult:
    state: ProcessState = ProcessState.CREATED

    exit_code: int | None = None

    stdout: list[str] = field(default_factory=list)

    stderr: list[str] = field(default_factory=list)

    error_lines: list[str] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return self.state is ProcessState.FINISHED and self.exit_code == 0

    @property
    def failed(self) -> bool:
        return not self.success


@dataclass(slots=True)
class ProcessCallbacks:
    on_started: Callable[[], None] | None = None
    on_finished: Callable[[ProcessResult], None] | None = None
    on_stdout: Callable[[ProcessLine], None] | None = None
    on_stderr: Callable[[ProcessLine], None] | None = None
    on_error_line: Callable[[ProcessLine], None] | None = None
