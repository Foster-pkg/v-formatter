"""Hot paths of a scan: the per-file database commit and the wait for a process to exit."""

import sys
import time
from threading import Event, Timer

from vformatter.core.database import Registry, VideoRegistry
from vformatter.processes import ManagedProcess, ProcessState, StreamType
from vformatter.processes.reader import ProcessOutputReader
from vformatter.processes.runner import ProcessRunner

SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]


def test_connections_use_wal_without_waiting_for_the_disk(tmp_path):
    registry = Registry(tmp_path / "t.db", VideoRegistry)
    registry.init()
    try:
        con = registry.connection

        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert con.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    finally:
        registry.close()


def test_wait_for_exit_returns_as_soon_as_the_process_ends():
    runner = ProcessRunner(SLEEPER)
    runner.start()
    try:
        assert runner.wait_for_exit(0.05) is False

        runner.terminate()
        started = time.monotonic()

        assert runner.wait_for_exit(10) is True
        assert time.monotonic() - started < 5
    finally:
        runner.stop()
        runner.dispose()


def test_stop_and_timeout_still_end_a_waiting_process():
    process = ManagedProcess("sleeper", SLEEPER, timeout=0.3, error_flags=frozenset())

    started = time.monotonic()
    result = process.run()

    assert result.state is ProcessState.TIMEOUT
    assert time.monotonic() - started < 5
    assert result.exit_code is not None  # the child was ended, not left running


def slow_output(release: Event):
    """Output whose end comes only after ``release`` is set."""
    release.wait(10)
    yield "last line\n"


def started_reader(stream) -> ProcessOutputReader:
    reader = ProcessOutputReader(stream, StreamType.STDOUT, lambda line: None)
    reader.start()
    return reader


def test_wait_readers_returns_once_the_output_ends():
    """A reader still reading when the process exits is waited for, not for the full timeout."""
    release = Event()
    process = ManagedProcess("p", ["unused"])
    process._stdout_reader = started_reader(slow_output(release))
    process._stderr_reader = started_reader(iter(()))

    Timer(0.2, release.set).start()  # the output ends while _wait_readers is waiting
    started = time.monotonic()
    process._wait_readers(timeout=5)

    assert time.monotonic() - started < 2
    assert process._stdout_reader.finished and process._stderr_reader.finished


def test_wait_readers_gives_up_after_the_timeout():
    release = Event()
    process = ManagedProcess("p", ["unused"])
    process._stdout_reader = started_reader(slow_output(release))
    try:
        started = time.monotonic()
        process._wait_readers(timeout=0.2)

        assert time.monotonic() - started < 2
        assert not process._stdout_reader.finished
    finally:
        release.set()
