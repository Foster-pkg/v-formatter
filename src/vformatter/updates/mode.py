"""Installation mode and layout.

- ``packaged`` — a version folder of the release ZIP: one that the launch contract can
  start (``launch_command``). ``ReleaseUpdater`` installs new versions next to it;
- ``development`` — anything else: a git checkout run by uv, a ``v-formatter`` wheel
  installed by pip. Whoever installed it updates it; the application only shows releases.

The version is the one of the installed distribution (``importlib.metadata``), as in a
checkout: the release build installs the application's own wheel into ``src/``.

Layout of a packaged installation (the release ZIP unpacked into ``<root>``)::

    <root>/VFormatter.exe      what the user starts: hands over to the version named by
                               ``current`` (``start_active_version``)
    <root>/python, src, …      the version that came with the ZIP
    <root>/versions/<tag>/     versions installed by ``ReleaseUpdater``
    <root>/current             active version, relative to <root> (absent: <root> itself)
    <root>/update.pending      previous ``current`` until the new version confirms its start
    <root>/db, logs, .env      user data shared by all versions

A version folder (``<root>`` itself or ``<root>/versions/<tag>``, built by
``scripts/build_app_zip.py``)::

    VFormatter.exe             runs python/python3.dll in its process as
                               ``python -m vformatter`` (packaging/launcher)
    python/                    embeddable CPython, dependencies in Lib/site-packages;
                               its ._pth adds ../src to sys.path
    src/vformatter/            the application package, installed from its wheel
    src/v_formatter-<version>.dist-info/
                               its metadata: the version (``read_version``)
    binaries/                  ffmpeg.exe, ffprobe.exe

**Launch contract.** Every installation keeps the root version it was unpacked with, and
with it ``start_active_version`` of that version, and checks new versions with the
``ReleaseUpdater`` of its running version. So how a version folder is started cannot
change: ``VFormatter.exe`` of the folder if it has one, otherwise
``python/pythonw.exe -m vformatter`` (``launch_command``). A later build may drop the
rest; older installations will still start it.

Pure stdlib: ``vformatter.core.settings`` imports it before anything else is configured.
"""

import os
from enum import StrEnum
from importlib import metadata
from pathlib import Path
from subprocess import CREATE_NEW_PROCESS_GROUP, DETACHED_PROCESS, Popen


class InstallMode(StrEnum):
    packaged = "packaged"
    development = "development"


VERSIONS_DIR_NAME = "versions"
CURRENT_POINTER_NAME = "current"
PENDING_POINTER_NAME = "update.pending"
# Launch contract (see the module docstring).
EXECUTABLE_NAME = "VFormatter.exe"
RUNTIME_DIR_NAME = "python"
WINDOWED_PYTHON_NAME = "pythonw.exe"
APP_MODULE = "vformatter"
DISTRIBUTION_NAME = "v-formatter"
# The folder of a version that holds the package and its metadata (on sys.path by ._pth).
PACKAGE_ROOT_NAME = "src"


def detect_install_mode(base_dir: Path) -> InstallMode:
    """``packaged`` if ``base_dir`` (the parent of ``src/``) is a version folder.

    A version folder is one the launch contract can start: it has ``VFormatter.exe`` or
    its own ``python/pythonw.exe``. A checkout or a pip install has neither.
    """
    if launch_command(base_dir) is not None:
        return InstallMode.packaged

    return InstallMode.development


def find_install_root(app_dir: Path) -> Path:
    """Root of the installation that owns ``app_dir`` (the parent of ``src/``).

    ``app_dir`` itself, unless it is ``<root>/versions/<tag>`` installed by the updater:
    the root is a version folder too.
    """
    versions_dir = app_dir.parent
    root = versions_dir.parent
    if versions_dir.name == VERSIONS_DIR_NAME and launch_command(root) is not None:
        return root
    return app_dir


def read_package_version() -> str | None:
    """Version of the running application (``vX.Y.Z`` or a dev version), if known.

    The metadata of the installed distribution, found on sys.path: in a version folder
    ``src/v_formatter-<version>.dist-info``; in a checkout ``uv sync`` installs it with a
    version from git (hatch-vcs). A pre-release may read ``v1.3.1-rc1`` (hatchling keeps
    the version it was given) or ``v1.3.1rc1`` (normalized): compare it with a tag by
    ``release_updater.same_version``, not as a string.
    """
    try:
        text = metadata.version(DISTRIBUTION_NAME)
    except metadata.PackageNotFoundError:
        return None

    return f"v{text}"


def read_version(version_dir: Path) -> str | None:
    """Version of the application installed in ``version_dir`` (another version folder).

    The same metadata as ``read_package_version``, read without importing anything from
    that folder; ``None`` if it has none.
    """
    found = metadata.distributions(
        name=DISTRIBUTION_NAME, path=[str(version_dir / PACKAGE_ROOT_NAME)]
    )
    dist = next(iter(found), None)
    if dist is None or not dist.version:
        return None

    return f"v{dist.version}"


def launch_command(version_dir: Path) -> list[str] | None:
    """The command that starts ``version_dir``; ``None`` if it is not a version folder.

    The launch contract shared with every installed root version: never change it.
    """
    executable = version_dir / EXECUTABLE_NAME
    if executable.is_file():
        return [str(executable)]

    pythonw = version_dir / RUNTIME_DIR_NAME / WINDOWED_PYTHON_NAME
    if pythonw.is_file():
        return [str(pythonw), "-m", APP_MODULE]

    return None


def active_version_dir(app_dir: Path) -> Path:
    """The version the root of an installation starts: ``app_dir`` anywhere else.

    An update that never confirmed its start (``update.pending``) is rolled back first;
    then ``current`` names the version. A pointer to nothing that can be started falls
    back to the root version. Every installation keeps this code of its root version.
    """
    if detect_install_mode(app_dir) is not InstallMode.packaged:
        return app_dir
    if find_install_root(app_dir) != app_dir:
        return app_dir  # a version under versions/, started by the root or the updater

    root = app_dir
    current = root / CURRENT_POINTER_NAME
    pending = root / PENDING_POINTER_NAME
    if pending.is_file():
        try:
            os.replace(pending, current)
        except OSError:
            pass  # still on the unconfirmed version; the next start retries

    try:
        value = current.read_text(encoding="utf-8").strip()
    except OSError:
        return root
    if not value:
        return root

    target = root / value
    try:
        is_root = target.resolve() == root.resolve()
    except OSError:
        return root
    if is_root or launch_command(target) is None:
        return root
    return target


def start_active_version(app_dir: Path, args: list[str]) -> bool:
    """In the root of an installation, start the active version if it is another one.

    ``True``: it was started with ``args`` and this process should exit. ``False``:
    ``app_dir`` is the version to run (also when the other one cannot be started).
    """
    target = active_version_dir(app_dir)
    if target == app_dir:
        return False

    command = launch_command(target)
    if command is None:
        return False
    try:
        Popen(
            [*command, *args],
            cwd=target,
            creationflags=CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
            close_fds=True,
        )
    except OSError:
        return False
    return True
