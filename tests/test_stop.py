"""Stopping processes: the child really ends, a stopped concat is not reported as done."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

from vformatter.processes import ManagedProcess, ProcessResult, ProcessState  # noqa: E402
from vformatter.processes.models import ProcessCallbacks  # noqa: E402
from vformatter.ui.main_window import concat_status  # noqa: E402
from vformatter.ui.models import VideoDirStatus  # noqa: E402
from vformatter.workers.process import FFProcess  # noqa: E402

FFMPEG = REPO_ROOT / "binaries" / "ffmpeg.exe"
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def track(process: ManagedProcess) -> list[subprocess.Popen]:
    """Keep the Popen: the runner forgets it after the run."""
    spawned: list[subprocess.Popen] = []
    process.callbacks = ProcessCallbacks(on_started=lambda: spawned.append(process.runner.process))
    return spawned


def run_in_thread(process: ManagedProcess) -> threading.Thread:
    thread = threading.Thread(target=process.run)
    thread.start()
    return thread


def wait_for(predicate, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.02)
    return predicate()


def test_timeout_ends_the_child() -> None:
    process = ManagedProcess("sleeper", SLEEPER, timeout=0.5, error_flags=frozenset())
    spawned = track(process)

    result = process.run()

    assert result.state is ProcessState.TIMEOUT
    assert spawned and spawned[0].poll() is not None


def test_stop_ends_the_child_and_removes_the_result(tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"
    command = [
        sys.executable,
        "-c",
        f"open(r'{out}', 'w').write('partial'); import time; time.sleep(60)",
    ]
    process = FFProcess("ff", command, error_flags=frozenset(), result_file=out)
    spawned = track(process)

    thread = run_in_thread(process)
    assert wait_for(out.exists)
    process.stop()
    thread.join(15)

    assert not thread.is_alive()
    assert process.result.state is ProcessState.KILLED
    assert spawned[0].poll() is not None
    assert not out.exists()
    assert concat_status(process.result) is VideoDirStatus.stopped


def test_stop_before_start_never_spawns() -> None:
    process = FFProcess("ff", SLEEPER, error_flags=frozenset())
    spawned = track(process)

    process.stop()
    result = process.run()

    assert result.state is ProcessState.CANCELED
    assert spawned == []


def test_successful_result_is_kept(tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"
    command = [sys.executable, "-c", f"open(r'{out}', 'w').write('done')"]
    process = FFProcess("ff", command, error_flags=frozenset(), result_file=out)

    result = process.run()

    assert result.success
    assert out.read_text() == "done"
    assert concat_status(result) is VideoDirStatus.done


def test_concat_status() -> None:
    assert concat_status(ProcessResult(state=ProcessState.FINISHED, exit_code=0)) is (
        VideoDirStatus.done
    )
    # ffmpeg answers "q" with exit code 0: the state decides.
    assert concat_status(ProcessResult(state=ProcessState.KILLED, exit_code=0)) is (
        VideoDirStatus.stopped
    )
    assert concat_status(ProcessResult(state=ProcessState.FINISHED, exit_code=1)) is (
        VideoDirStatus.error
    )
    assert concat_status(RuntimeError("boom")) is VideoDirStatus.error


@pytest.mark.skipif(
    not FFMPEG.is_file() or FFMPEG.stat().st_size < 1_000_000, reason="no real ffmpeg"
)
def test_stopping_real_ffmpeg(tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"
    command = [
        str(FFMPEG), "-hide_banner", "-y", "-re",
        "-f", "lavfi", "-i", "testsrc2=duration=60:size=320x240:rate=25",
        "-c:v", "libx264", "-preset", "ultrafast", str(out),
    ]  # fmt: skip
    process = FFProcess("ffmpeg", command, error_flags=frozenset(), result_file=out)
    spawned = track(process)

    thread = run_in_thread(process)
    assert wait_for(lambda: out.exists() and out.stat().st_size > 0)
    process.stop()
    thread.join(15)

    assert process.result.state is ProcessState.KILLED
    assert spawned[0].poll() is not None
    assert not out.exists()
