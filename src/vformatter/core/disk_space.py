"""Where a run that writes large temporary files has the room for them."""

from pathlib import Path
from shutil import disk_usage
from typing import Sequence

from humanize import naturalsize

SPACE_MARGIN_RATIO = 0.05
SPACE_MARGIN_BYTES = 64 * 1024 * 1024


class InsufficientSpaceError(OSError):
    pass


def with_margin(size: int) -> int:
    return int(size * (1 + SPACE_MARGIN_RATIO)) + SPACE_MARGIN_BYTES


def _existing(path: Path) -> Path:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(path)


def volume_of(path: Path) -> int:
    """Volume id (the serial number on Windows) of ``path`` or its nearest existing parent."""
    return _existing(path).stat().st_dev


def free_bytes(path: Path) -> int:
    return disk_usage(_existing(path)).free


def _size(size: int) -> str:
    return naturalsize(size, binary=True)


def pick_work_root(
    candidates: Sequence[Path],
    temp_bytes: int,
    result_dir: Path,
    result_bytes: int,
) -> Path:
    """First of ``candidates`` with room for the temporary files, and for the
    result too when they share its volume; raises if the result or the
    temporary files fit nowhere."""
    result_volume = volume_of(result_dir)
    result_free = free_bytes(result_dir)

    if result_free < with_margin(result_bytes):
        raise InsufficientSpaceError(
            f"not enough free space for the result in {result_dir.as_posix()}: "
            f"needs about {_size(result_bytes)}, free {_size(result_free)}"
        )

    checked: list[str] = []

    for root in candidates:
        needed = temp_bytes
        if volume_of(root) == result_volume:
            needed += result_bytes

        free = free_bytes(root)
        if free >= with_margin(needed):
            return root

        checked.append(f"{root.as_posix()} needs {_size(needed)}, free {_size(free)}")

    raise InsufficientSpaceError(
        "not enough free space for the temporary files: " + "; ".join(checked)
    )
