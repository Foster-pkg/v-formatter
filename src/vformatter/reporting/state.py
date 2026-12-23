"""What the user chose and how much of ``crash.log`` was reported, in a small JSON file.

Its own file next to the database (``db/reporting.json``), not a table: the choice is known
before the database opens, and the package needs neither Qt nor SQLite.
"""

from __future__ import annotations

import os
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, ValidationError


class ReportingState(BaseModel):
    # None: the user has not chosen; reports are on, and the window tells about them once.
    enabled: bool | None = None
    # Bytes of crash.log already reported: the file keeps growing, the user may read it.
    crash_log_reported: int = 0


def load_state(path: Path) -> ReportingState:
    """A missing file reads as "not chosen yet"; a broken one as "off".

    A file that cannot be read may hold a "no": sending on a guess would ignore it.
    """
    try:
        return ReportingState.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return ReportingState()
    except (OSError, ValueError, ValidationError) as e:
        logger.warning("Cannot read {}, error reports off: {}", path.name, e)
        return ReportingState(enabled=False)


def save_state(path: Path, state: ReportingState) -> None:
    """Whole or not at all: a temporary file replaces the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(state.model_dump_json(indent=2), encoding="utf-8")
    os.replace(temporary, path)
