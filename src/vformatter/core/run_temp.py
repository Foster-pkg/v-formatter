"""Per-run temporary directory under a root shared by all running copies.

Each run owns ``<root>/run-<pid>-<hex>/`` and keeps ``.lock`` in it open while
alive. Windows refuses to delete a file another process holds open, so a run
directory whose lock can be deleted belongs to a run that is gone (crashed or
killed) and is removed; the directories of running copies are left alone.
"""

import os
from pathlib import Path
from shutil import rmtree
from typing import TextIO
from uuid import uuid4

from loguru import logger

RUN_DIR_PREFIX = "run-"
LOCK_FILE_NAME = ".lock"


class RunTempDir:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / f"{RUN_DIR_PREFIX}{os.getpid()}-{uuid4().hex[:8]}"
        self.path.mkdir(parents=True)
        self._lock: TextIO | None = (self.path / LOCK_FILE_NAME).open("w")

    def cleanup(self) -> None:
        """Remove the directory; a file still in use is left and logged, never raised."""
        if self._lock is not None:
            self._lock.close()
            self._lock = None

        rmtree(self.path, ignore_errors=True)

        if self.path.exists():
            logger.warning("Temporary files are left in {}", self.path.as_posix())


def remove_stale_run_dirs(root: Path, keep: Path | None = None) -> list[Path]:
    """Remove the run directories of runs that are gone; returns what was removed.

    A directory without a lock is being created right now and is skipped.
    Windows only: elsewhere an open file can be deleted and the test means nothing.
    """
    if os.name != "nt" or not root.is_dir():
        return []

    removed: list[Path] = []

    for child in root.iterdir():
        if child == keep or not child.is_dir() or not child.name.startswith(RUN_DIR_PREFIX):
            continue

        lock = child / LOCK_FILE_NAME
        if not lock.exists():
            continue

        try:
            lock.unlink()
        except OSError:
            continue  # a running copy holds it

        rmtree(child, ignore_errors=True)
        removed.append(child)

    return removed
