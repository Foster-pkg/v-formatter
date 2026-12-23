"""Paths out of report events: no user folders, file names, user or computer name.

Every string of an event goes through ``PathScrubber.text``. The application's own folders
become placeholders (``<app>\\src\\vformatter\\core\\meta.py`` keeps the place in the code);
any other absolute path becomes ``<path>`` up to the closing quote or the end of the line,
so a name with spaces stays out as a whole. A bare file name cannot be told apart in free
text: that is why events carry no log messages (``client.ErrorReporting``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any

PATH_PLACEHOLDER = "<path>"

# A drive (C:\, C:/) or a UNC share (\\server\share), with the doubled backslashes of a repr
# as well ('C:\\Users\\…'); up to a quote, a line break or a character no path can hold.
# A drive not right after a letter or a placeholder already put in; a share not after ':'
# (the // of a URL) and from the first of its slashes.
_ABSOLUTE_PATH = re.compile(
    r"""(?:(?<![\w<>])[A-Za-z]:[\\/]|(?<![\w<>:\\/])[\\/]{2,}[^\\/\s"'<>|?*]+[\\/])"""
    r"""[^\r\n"'<>|?*]*"""
)
# What may follow the end of a known folder: a separator, a quote, a space or nothing.
_ROOT_END = r"""(?=[\\/\s"',;)]|$)"""

# Keys an event never needs: the computer name, a user, an HTTP request, the log.
DROPPED_KEYS = ("server_name", "user", "request", "breadcrumbs")


def _root_pattern(path: str) -> re.Pattern[str]:
    """``path`` with any separators between its parts, ``\\``, ``/`` or a doubled ``\\\\``."""
    parts = PureWindowsPath(path).parts
    drive, rest = parts[0].rstrip("\\/"), parts[1:]
    body = re.escape(drive) + "".join(r"[\\/]+" + re.escape(part) for part in rest)
    return re.compile(body + _ROOT_END, re.IGNORECASE)


class PathScrubber:
    """Replaces known folders with their names, other absolute paths with ``<path>``."""

    def __init__(self, roots: Mapping[str, Any]) -> None:
        # Longest first: a version folder installed by an update lies inside the root.
        unique: dict[str, str] = {}
        for name, path in roots.items():
            unique.setdefault(str(path).lower(), name)
        ordered = sorted(unique.items(), key=lambda item: len(item[0]), reverse=True)
        self._roots = [(_root_pattern(path), name) for path, name in ordered]

    def text(self, value: str) -> str:
        for pattern, name in self._roots:
            value = pattern.sub(lambda _, name=name: name, value)
        return _ABSOLUTE_PATH.sub(PATH_PLACEHOLDER, value)

    def value(self, value: Any) -> Any:
        """Strings of nested dicts and lists; stack frame variables are dropped."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items() if key != "vars"}
        if isinstance(value, (list, tuple)):
            return [self.value(item) for item in value]
        return value


def scrub_event(event: dict[str, Any], scrubber: PathScrubber) -> dict[str, Any]:
    """The event as it may leave the computer (``before_send`` of the SDK)."""
    for key in DROPPED_KEYS:
        event.pop(key, None)
    return scrubber.value(event)
