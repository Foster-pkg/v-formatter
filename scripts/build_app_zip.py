"""Build the release application ZIP: a portable installation with its own Python.

Usage:
    python scripts/build_app_zip.py [--version X.Y.Z] [--out dist]

The ZIP is the only release asset users need: they unzip it anywhere and run
``VFormatter.exe``; ``ReleaseUpdater`` unpacks the same layout into ``versions/<tag>/``.
CI passes ``--version`` from the release tag.

Needs uv (the dependencies and zig come from ``uv.lock``), the real ffmpeg/ffprobe in
``binaries/`` (``git lfs pull``) and python.org once for the embeddable Python (cached
in ``build/cache``). Error reports (docs/ERROR_REPORTING.md) are on in a build made with
``VFORMATTER_REPORTING_DSN`` in the environment (CI: a repository secret), with the CA of
the GlitchTip certificate in ``VFORMATTER_REPORTING_CA`` if no public CA issued it. The version folder is staged in ``build/app``: it runs as is
(``build/app/VFormatter.exe``) and is then packed into ``<out>/vformatter-<version>.zip``.

The version folder (layout and launch contract: ``vformatter.updates.mode``)::

    VFormatter.exe             runs python/python3.dll in its process as
                               ``python -m vformatter`` (``build_launcher.py``)
    python/                    embeddable CPython, dependencies in Lib/site-packages
                               (PySide6 trimmed to what the window uses: PYSIDE_KEEP)
    src/vformatter/            the application package, locales, icons and the user
                               guide (docs/guide, as vformatter/guide) included,
    src/vformatter/build.env   only with error reports: the DSN of the GlitchTip project
    src/vformatter/reporting-ca.pem
                               only with a CA given: the CA of the GlitchTip certificate
    src/v_formatter-<version>.dist-info/
                               installed from the application's wheel: its metadata is
                               where the application reads its version
    binaries/                  ffmpeg.exe, ffprobe.exe
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.request
import zipfile
from collections.abc import Mapping
from fnmatch import fnmatch
from pathlib import Path

from build_launcher import EXECUTABLE_NAME, build_launcher
from build_package import DIST_NAME, build_env
from packaging.version import InvalidVersion, Version

REPO_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build"
CACHE_DIR = BUILD_DIR / "cache"
STAGE_DIR = BUILD_DIR / "app"
# The user guide: the wheel copies it into the package (pyproject.toml), the window shows it.
GUIDE_SOURCE = REPO_ROOT / "docs" / "guide"

# 3.14 gets Windows binaries with its bugfix releases, until October 2027; .python-version
# keeps development on the same minor version.
PYTHON_VERSION = "3.14.11"
PYTHON_EMBED_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
)
# As python.org publishes it (sha256_sum of the release file).
PYTHON_EMBED_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"

# The folder of a version with the package and its metadata; the ._pth puts it on sys.path.
PACKAGE_ROOT_NAME = "src"
APP_MODULE = "vformatter"
BINARIES = ("ffmpeg.exe", "ffprobe.exe")

# sys.path of the embedded interpreter: its stdlib, its own folder, the dependencies and
# the application package. A ._pth also turns off PYTHONPATH, user site and the current
# folder, so nothing outside the version folder gets imported.
PYTHON_TAG = "".join(PYTHON_VERSION.split(".")[:2])  # 314: python314.zip, python314._pth
PTH_LINES = (
    f"python{PYTHON_TAG}.zip",
    ".",
    r"Lib\site-packages",
    rf"..\{PACKAGE_ROOT_NAME}",
    "import site",
)

# PySide6-Essentials also brings Qt Quick and QML, Designer, Linguist, their tools,
# translations, headers and type stubs: half of its 207 MiB. The window needs QtCore, QtGui
# and QtWidgets with the Windows platform and its native styles (offscreen serves headless
# runs). Paths relative to PySide6/; everything else goes, __pycache__ included.
PYSIDE_KEEP = (
    "__init__.py",
    "_config.py",
    "_git_pyside_version.py",
    "support/*",
    "pyside6.abi3.dll",
    "QtCore.pyd",
    "QtGui.pyd",
    "QtWidgets.pyd",
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Widgets.dll",
    "*140*.dll",  # the MSVC runtime of the Qt build
    "plugins/platforms/qwindows.dll",
    "plugins/platforms/qoffscreen.dll",
    "plugins/styles/qmodernwindowsstyle.dll",
    "plugins/imageformats/qgif.dll",
    "plugins/imageformats/qico.dll",
    "plugins/imageformats/qjpeg.dll",
)

# Run by the staged interpreter: every library left loads (a missing dependency fails here,
# not on a user's machine), and Qt starts on the Windows platform with the native styles.
QT_CHECK = r"""
import ctypes, json, os
from pathlib import Path

import PySide6, shiboken6

pyside = Path(PySide6.__file__).parent
dll_dirs = [os.add_dll_directory(d) for d in (pyside, Path(shiboken6.__file__).parent)]
for library in sorted([*pyside.rglob("*.dll"), *pyside.rglob("*.pyd")]):
    ctypes.WinDLL(str(library))

from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import QApplication, QStyleFactory

app = QApplication([])
print(json.dumps({
    "platform": app.platformName(),
    "styles": QStyleFactory.keys(),
    "formats": sorted(bytes(f).decode() for f in QImageReader.supportedImageFormats()),
}))
"""
QT_EXPECTED_STYLES = {"windows11", "windowsvista"}
QT_EXPECTED_FORMATS = {"png", "ico", "jpg"}

# Error reports. Only from the environment, never from the command line: CI masks secrets in
# its log, a command line is seen in the process list. The names in the package are those
# vformatter.core.settings reads (BUILD_ENV_FILE; ca_certs relative to the package).
REPORTING_DSN_ENV = "VFORMATTER_REPORTING_DSN"
REPORTING_CA_ENV = "VFORMATTER_REPORTING_CA"
BUILD_ENV_NAME = "build.env"
REPORTING_CA_NAME = "reporting-ca.pem"
# https://<key>@<host>[:port][/<prefix>]/<project id>: GlitchTip takes events over TLS only.
DSN_PATTERN = re.compile(r"https://[^@/\s:]+@[^/\s]+/(?:[^\s]+/)?\d+")
PEM_CERTIFICATE = "-----BEGIN CERTIFICATE-----"

# Run by the staged interpreter: the SDK loads, and the application finds build.env where
# the build put it (python-dotenv is what pydantic-settings reads it with).
REPORTING_CHECK = r"""
import json, sentry_sdk
from dotenv import dotenv_values
from vformatter.core.settings import BUILD_ENV_FILE
print(json.dumps({
    "sdk": sentry_sdk.VERSION,
    "dsn": bool(dotenv_values(BUILD_ENV_FILE).get("app.reporting__dsn")),
}))
"""

LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/"
LFS_POINTER_MAX_SIZE = 1024
CHUNK_SIZE = 256 * 1024
# What the installer notes about the machine that installed the wheel: its path, the time.
INSTALL_NOTES = ("direct_url.json", "uv_cache.json")


def git_describe_tag() -> str | None:
    try:
        out = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    tag = out.stdout.strip()
    match = re.fullmatch(r"v(?P<v>\d+\.\d+\.\d+(?:[.\-+][^+]*)?)", tag)
    return match.group("v") if match else None


def find_lfs_pointers(files: list[Path]) -> list[Path]:
    """Files that are Git LFS pointers instead of content (checkout without ``git lfs pull``)."""
    pointers = []
    for path in files:
        if path.stat().st_size > LFS_POINTER_MAX_SIZE:
            continue
        with open(path, "rb") as fh:
            if fh.read(len(LFS_POINTER_PREFIX)) == LFS_POINTER_PREFIX:
                pointers.append(path)
    return pointers


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_embedded_python(cache_dir: Path = CACHE_DIR) -> Path:
    """The embeddable Python archive: downloaded once, checked against the pinned hash."""
    archive = cache_dir / PYTHON_EMBED_URL.rsplit("/", 1)[1]
    if archive.is_file() and sha256_of(archive) == PYTHON_EMBED_SHA256:
        return archive

    cache_dir.mkdir(parents=True, exist_ok=True)
    partial = archive.with_name(archive.name + ".partial")
    print(f"Downloading {PYTHON_EMBED_URL}")
    with urllib.request.urlopen(PYTHON_EMBED_URL, timeout=60) as resp, open(partial, "wb") as fh:
        shutil.copyfileobj(resp, fh, CHUNK_SIZE)

    actual = sha256_of(partial)
    if actual != PYTHON_EMBED_SHA256:
        partial.unlink()
        raise SystemExit(f"{PYTHON_EMBED_URL}: sha256 {actual}, expected {PYTHON_EMBED_SHA256}")
    os.replace(partial, archive)
    return archive


def write_pth(python_dir: Path) -> Path:
    """Replace the ``python3XY._pth`` of the embeddable distribution."""
    pth = python_dir / f"python{PYTHON_TAG}._pth"
    if not pth.is_file():
        raise SystemExit(f"No {pth.name} in {python_dir}: PYTHON_VERSION and the archive differ")
    pth.write_bytes(("\r\n".join(PTH_LINES) + "\r\n").encode("ascii"))
    return pth


def install_dependencies(python_dir: Path, work_dir: Path) -> None:
    """The runtime dependencies pinned in uv.lock, hashes checked."""
    site_packages = python_dir / "Lib" / "site-packages"
    requirements = work_dir / "requirements-runtime.txt"
    subprocess.run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            "--no-header",
            "--format",
            "requirements-txt",
            "--output-file",
            str(requirements),
        ],
        cwd=REPO_ROOT,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python_dir / "python.exe"),
            "--target",
            str(site_packages),
            "--require-hashes",
            "--no-deps",
            "--link-mode",
            "copy",
            "--requirements",
            str(requirements),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    # Console-script launchers of the dependencies, bound to the build machine's paths.
    shutil.rmtree(site_packages / "bin", ignore_errors=True)


def prune_pyside6(pyside_dir: Path) -> int:
    """Remove from PySide6 what the window does not use (``PYSIDE_KEEP``); bytes removed."""
    removed = 0
    # Reversed: the files of a folder come before the folder itself.
    for path in sorted(pyside_dir.rglob("*"), reverse=True):
        relative = path.relative_to(pyside_dir)
        if path.is_dir():
            if not any(path.iterdir()):
                path.rmdir()
            continue

        keep = "__pycache__" not in relative.parts and any(
            fnmatch(relative.as_posix(), pattern) for pattern in PYSIDE_KEEP
        )
        if not keep:
            removed += path.stat().st_size
            path.unlink()

    return removed


def build_wheel(version: str, work_dir: Path) -> Path:
    """The application's wheel with ``version``: the package and the metadata pip installs."""
    out_dir = work_dir / "wheel"
    shutil.rmtree(out_dir, ignore_errors=True)
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out_dir)],
        cwd=REPO_ROOT,
        env=build_env(version),
        check=True,
    )
    wheels = list(out_dir.glob(f"{DIST_NAME}-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"Expected one {DIST_NAME} wheel in {out_dir}, found {wheels}")
    return wheels[0]


def same_release(reported: str, version: str) -> bool:
    """``reported`` (``vX.Y.Z...``) names the release ``version`` (PEP 440).

    The wheel's file name is normalized (``1.3.1rc1``), its metadata keeps the version as
    the build was given it (``1.3.1-rc1``): compare versions, not strings.
    """
    try:
        return Version(reported.removeprefix("v")) == Version(version)
    except InvalidVersion:
        return False


def install_package(stage: Path, wheel: Path) -> None:
    """The package with its ``.dist-info`` into ``src/``, as pip installs any wheel."""
    target = stage / PACKAGE_ROOT_NAME
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(stage / "python" / "python.exe"),
            "--target",
            str(target),
            "--no-deps",
            "--link-mode",
            "copy",
            str(wheel),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    # The gui-script launcher of the wheel, bound to the build machine's paths.
    shutil.rmtree(target / "bin", ignore_errors=True)
    for dist_info in target.glob(f"{DIST_NAME}-*.dist-info"):
        drop_install_notes(dist_info)


def drop_install_notes(dist_info: Path) -> None:
    """Remove ``INSTALL_NOTES`` and their lines in RECORD: every build gets the same metadata."""
    for name in INSTALL_NOTES:
        (dist_info / name).unlink(missing_ok=True)
    record = dist_info / "RECORD"
    dropped = {f"{dist_info.name}/{name}" for name in INSTALL_NOTES}
    lines = record.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if line.split(",", 1)[0] not in dropped]
    record.write_text("\n".join(kept) + "\n", encoding="utf-8")


def write_build_env(stage: Path, environ: Mapping[str, str] = os.environ) -> bool:
    """The DSN of the GlitchTip project (and its CA) into the package; False without a DSN.

    The values are not printed: the DSN names the GlitchTip host, the key lets anyone send
    events into the project.
    """
    dsn = environ.get(REPORTING_DSN_ENV, "").strip()
    ca = environ.get(REPORTING_CA_ENV, "").strip()
    package = stage / PACKAGE_ROOT_NAME / APP_MODULE
    if not dsn:
        if ca:
            raise SystemExit(f"{REPORTING_CA_ENV} is set, {REPORTING_DSN_ENV} is not")
        print(f"Error reports: off ({REPORTING_DSN_ENV} is not set)")
        return False
    if not DSN_PATTERN.fullmatch(dsn):
        raise SystemExit(
            f"{REPORTING_DSN_ENV} is not a DSN: https://<key>@<host>[:port]/<project id>"
        )

    lines = [f"app.reporting__dsn={dsn}"]
    if ca:
        if PEM_CERTIFICATE not in ca:
            raise SystemExit(f"{REPORTING_CA_ENV} holds no PEM certificate")
        (package / REPORTING_CA_NAME).write_text(ca + "\n", encoding="ascii")
        lines.append(f"app.reporting__ca_certs={REPORTING_CA_NAME}")
    (package / BUILD_ENV_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Error reports: on (DSN of {REPORTING_DSN_ENV}, CA: {'given' if ca else 'certifi'})")
    return True


def check_reporting(stage: Path, expected: bool) -> None:
    """The staged runtime has the SDK and reads the DSN of build.env, if one was given."""
    result = subprocess.run(
        [str(stage / "python" / "python.exe"), "-c", REPORTING_CHECK],
        capture_output=True,
        text=True,
        cwd=stage,
        timeout=60,
    )
    if result.returncode != 0:
        raise SystemExit(f"Error reports do not load in the staged runtime:\n{result.stderr}")
    report = json.loads(result.stdout.strip().splitlines()[-1])
    if report["dsn"] is not expected:
        raise SystemExit(f"The staged application reads no DSN of {BUILD_ENV_NAME}: {report}")


def copy_binaries(stage: Path) -> None:
    sources = [REPO_ROOT / "binaries" / name for name in BINARIES]
    missing = [path for path in sources if not path.is_file()]
    if missing:
        raise SystemExit(f"Missing: {', '.join(str(path) for path in missing)}")

    pointers = find_lfs_pointers(sources)
    if pointers:
        names = "\n  ".join(p.relative_to(REPO_ROOT).as_posix() for p in pointers)
        raise SystemExit(f"Git LFS pointers instead of files (run `git lfs pull`):\n  {names}")

    (stage / "binaries").mkdir()
    for path in sources:
        shutil.copy2(path, stage / "binaries" / path.name)


def compile_bytecode(stage: Path) -> None:
    """Precompile with hash-checked .pyc: unpacking resets file times, hashes stay valid."""
    python = stage / "python" / "python.exe"
    targets = [stage / "python" / "Lib" / "site-packages", stage / "src"]
    result = subprocess.run(
        [str(python), "-m", "compileall", "-q", "--invalidation-mode", "checked-hash"]
        + [str(target) for target in targets],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"compileall failed:\n{result.stdout}{result.stderr}")


def check_qt(stage: Path) -> None:
    """What is left of PySide6 loads and starts like on a user's desktop."""
    # The platform Qt picks by itself, as on a desktop (no window is shown).
    env = {key: value for key, value in os.environ.items() if key != "QT_QPA_PLATFORM"}
    result = subprocess.run(
        [str(stage / "python" / "python.exe"), "-c", QT_CHECK],
        capture_output=True,
        text=True,
        cwd=stage,
        env=env,
        timeout=120,
    )
    if result.returncode != 0:
        raise SystemExit(f"Qt of the staged runtime does not load:\n{result.stderr}")

    report = json.loads(result.stdout.strip().splitlines()[-1])
    missing_styles = QT_EXPECTED_STYLES - set(report["styles"])
    missing_formats = QT_EXPECTED_FORMATS - set(report["formats"])
    if report["platform"] != "windows" or missing_styles or missing_formats:
        raise SystemExit(f"Qt of the staged runtime is incomplete: {report}")


def check_runtime(stage: Path) -> None:
    """The application starts in its own runtime: Qt DLLs load, arguments parse.

    Through python.exe and through VFormatter.exe: a GUI program, but the output of
    ``--help`` reaches the pipe it was given.
    """
    # vformatter.app imports Qt and the whole application before parse_args() handles --help.
    for command in (
        [str(stage / "python" / "python.exe"), "-m", APP_MODULE, "--help"],
        [str(stage / EXECUTABLE_NAME), "--help"],
    ):
        result = subprocess.run(command, capture_output=True, text=True, cwd=stage, timeout=120)
        if result.returncode != 0 or not result.stdout.startswith("usage: vformatter"):
            raise SystemExit(
                f"The staged application does not start ({Path(command[0]).name}):\n"
                f"{result.stdout}{result.stderr}"
            )


def check_guide(stage: Path, source: Path = GUIDE_SOURCE) -> None:
    """The package carries the whole user guide of ``source``: the window shows it offline."""
    packaged = stage / PACKAGE_ROOT_NAME / APP_MODULE / "guide"

    def files(root: Path) -> list[str]:
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    expected = files(source)
    found = files(packaged) if packaged.is_dir() else []
    if not expected or found != expected:
        raise SystemExit(
            f"The staged package does not carry the user guide of {source}:\n"
            f"expected {expected}\nfound {found}"
        )


def check_version(stage: Path, expected: str) -> None:
    """The staged application reads ``expected`` from its own metadata, as at run time."""
    code = "from vformatter.updates.mode import read_package_version as v; print(v())"
    result = subprocess.run(
        [str(stage / "python" / "python.exe"), "-c", code],
        capture_output=True,
        text=True,
        cwd=stage,
        timeout=60,
    )
    actual = result.stdout.strip()
    if result.returncode != 0 or not same_release(actual, expected):
        raise SystemExit(
            f"The staged application reports version {actual!r}, expected v{expected}:\n"
            f"{result.stderr}"
        )


def build_stage(version: str, stage: Path = STAGE_DIR) -> Path:
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    wheel = build_wheel(version, stage.parent)

    python_dir = stage / "python"
    with zipfile.ZipFile(fetch_embedded_python()) as zf:
        zf.extractall(python_dir)
    write_pth(python_dir)
    install_dependencies(python_dir, stage.parent)
    pruned = prune_pyside6(python_dir / "Lib" / "site-packages" / "PySide6")
    print(f"PySide6: {pruned / (1024 * 1024):.1f} MiB the window does not use removed")

    install_package(stage, wheel)
    check_guide(stage)
    reporting = write_build_env(stage)
    copy_binaries(stage)
    # The staged runtime has Qt for the icon.
    build_launcher(stage, version, icon_python=python_dir / "python.exe")

    compile_bytecode(stage)
    check_version(stage, version)
    check_reporting(stage, reporting)
    check_qt(stage)
    check_runtime(stage)
    return stage


def pack(stage: Path, zip_path: Path) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(stage).as_posix())
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", help="version without the leading 'v'")
    parser.add_argument("--out", default=str(DIST_DIR), help="output directory")
    args = parser.parse_args()

    version = args.version or git_describe_tag()
    if not version:
        raise SystemExit("No vX.Y.Z tag in the history: pass --version")

    stage = build_stage(version)
    zip_path = pack(stage, Path(args.out) / f"vformatter-{version}.zip")

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"Built {zip_path} ({size_mb:.1f} MiB, version {version}); staged in {stage}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
