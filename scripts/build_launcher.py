"""Build VFormatter.exe, the executable of a version folder.

Usage:
    uv run python scripts/build_launcher.py --version X.Y.Z [--out build/launcher]

A small C program (``packaging/launcher/vformatter.c``) that runs ``python\\python3.dll``
of its folder in its own process as ``python -m vformatter``. ``build_app_zip.py`` builds
it into the version folder; this script alone is for trying it out.

``zig cc`` (``ziglang`` of the dev group in ``uv.lock``) compiles it with a resource
file made here: the application icon (``icon.png`` turned into an ``.ico`` by Qt), the
version in the file properties and ``packaging/launcher/VFormatter.manifest``.

Its messages come from the ``launcher`` sections of ``src/vformatter/locales/*.json``:
this script turns them into ``messages.h`` (docs/I18N.md).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER_DIR = REPO_ROOT / "packaging" / "launcher"
SOURCE = LAUNCHER_DIR / "vformatter.c"
MANIFEST = LAUNCHER_DIR / "VFormatter.manifest"
ICON_PNG = REPO_ROOT / "src" / "vformatter" / "media" / "icons" / "icon.png"
EXECUTABLE_NAME = "VFormatter.exe"
DEFAULT_OUT = REPO_ROOT / "build" / "launcher"

LOCALES_DIR = REPO_ROOT / "src" / "vformatter" / "locales"
# The languages of the launcher; vformatter.c names them UI_RU_RU and UI_EN_US.
LANGUAGES = ("ru_RU", "en_US")
MESSAGES_SECTION = "launcher"
MESSAGES_HEADER = "messages.h"
MESSAGE_KEY_RE = re.compile(r"[a-z][a-z0-9_]*")

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# Run by a Python with PySide6: icon.png scaled to every size, each a PNG image of the
# .ico (Windows reads those since Vista).
ICON_SCRIPT = r"""
import struct, sys
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage

source, target, sizes = QImage(sys.argv[1]), sys.argv[2], [int(s) for s in sys.argv[3:]]
if source.isNull():
    raise SystemExit(f"Qt cannot read {sys.argv[1]}")

images = []
for size in sizes:
    image = source.scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    images.append((image.width(), image.height(), bytes(data)))

header = struct.pack("<HHH", 0, 1, len(images))
offset = len(header) + 16 * len(images)
entries, blobs = b"", b""
for width, height, png in images:
    # A width or height of 256 is written as 0.
    entries += struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(png), offset)
    blobs += png
    offset += len(png)
with open(target, "wb") as fh:
    fh.write(header + entries + blobs)
"""

RC_TEMPLATE = """\
#include <windows.h>

1 ICON "VFormatter.ico"
CREATEPROCESS_MANIFEST_RESOURCE_ID RT_MANIFEST "VFormatter.manifest"

VS_VERSION_INFO VERSIONINFO
FILEVERSION {numbers}
PRODUCTVERSION {numbers}
FILEFLAGSMASK VS_FFI_FILEFLAGSMASK
FILEFLAGS 0
FILEOS VOS_NT_WINDOWS32
FILETYPE VFT_APP
FILESUBTYPE VFT2_UNKNOWN
BEGIN
    BLOCK "StringFileInfo"
    BEGIN
        BLOCK "040904B0"
        BEGIN
            VALUE "FileDescription", "V-Formatter"
            VALUE "FileVersion", "{version}"
            VALUE "InternalName", "VFormatter"
            VALUE "OriginalFilename", "{executable}"
            VALUE "ProductName", "V-Formatter"
            VALUE "ProductVersion", "{version}"
        END
    END
    BLOCK "VarFileInfo"
    BEGIN
        VALUE "Translation", 0x409, 1200
    END
END
"""


def file_version(version: str) -> tuple[int, int, int, int]:
    """``X.Y.Z...`` as the four numbers of a Windows file version (the fourth is 0)."""
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise SystemExit(f"Not a version: {version!r} (expected X.Y.Z)")
    major, minor, patch = (int(part) for part in match.groups())
    if max(major, minor, patch) > 0xFFFF:
        raise SystemExit(f"Version {version!r}: a Windows file version takes numbers up to 65535")
    return major, minor, patch, 0


def render_rc(version: str) -> str:
    if '"' in version:
        raise SystemExit(f"Not a version: {version!r}")
    numbers = ",".join(str(part) for part in file_version(version))
    return RC_TEMPLATE.format(numbers=numbers, version=version, executable=EXECUTABLE_NAME)


def load_messages(locales_dir: Path = LOCALES_DIR) -> dict[str, dict[str, str]]:
    """The ``launcher`` section of each language: the same keys, plain one-line texts.

    No parameters: the launcher adds the path and the Windows error itself.
    """
    messages = {}
    for lang in LANGUAGES:
        catalog = json.loads((locales_dir / f"{lang}.json").read_text(encoding="utf-8"))
        section = catalog.get(MESSAGES_SECTION)
        if not isinstance(section, dict) or not section:
            raise SystemExit(f"{lang}.json: no {MESSAGES_SECTION!r} section")
        messages[lang] = section

    keys = list(messages[LANGUAGES[0]])
    for lang, section in messages.items():
        if sorted(section) != sorted(keys):
            raise SystemExit(
                f"{lang}.json: {MESSAGES_SECTION} keys {sorted(section)} differ from "
                f"{LANGUAGES[0]}.json {sorted(keys)}"
            )
        for key, text in section.items():
            where = f"{lang}.json: {MESSAGES_SECTION}.{key}"
            if not MESSAGE_KEY_RE.fullmatch(key):
                raise SystemExit(f"{where}: the key must be lower_snake_case")
            if not isinstance(text, str) or not text.strip():
                raise SystemExit(f"{where}: empty or not a string")
            if "{" in text or "}" in text:
                raise SystemExit(f"{where}: the launcher's texts take no parameters")
            if any(ord(char) < 0x20 or 0x7F <= ord(char) < 0xA0 for char in text):
                raise SystemExit(f"{where}: control characters")
    return messages


def c_wide_literal(text: str) -> str:
    """``text`` as a C wide string literal of ASCII only: ``\\u`` for everything else."""
    # An escaped "?" keeps "??=" and the like from being read as a trigraph.
    escaped = {"\\": "\\\\", '"': '\\"', "?": "\\?"}
    parts = []
    for char in text:
        code = ord(char)
        if char in escaped:
            parts.append(escaped[char])
        elif 0x20 <= code < 0x7F:
            parts.append(char)
        elif code <= 0xFFFF:
            parts.append(f"\\u{code:04x}")
        else:
            parts.append(f"\\U{code:08x}")
    return 'L"' + "".join(parts) + '"'


def render_messages(messages: dict[str, dict[str, str]]) -> str:
    """``messages.h``: ``MESSAGES[language][message]`` and the names of the languages."""
    keys = list(messages[LANGUAGES[0]])
    languages = [f"UI_{lang.upper()}" for lang in LANGUAGES]
    ids = [f"MSG_{key.upper()}" for key in keys]
    lines = [
        "/* Generated by scripts/build_launcher.py from the launcher sections of the",
        " * catalogs in src/vformatter/locales: do not edit. */",
        "",
        f"enum ui_language {{ {', '.join(languages)}, UI_COUNT }};",
        f"enum message {{ {', '.join(ids)}, MSG_COUNT }};",
        "",
        "static const wchar_t *const UI_LANGUAGE_NAMES[UI_COUNT] = {",
        *(f"    {c_wide_literal(lang)}," for lang in LANGUAGES),
        "};",
        "",
        "static const wchar_t *const MESSAGES[UI_COUNT][MSG_COUNT] = {",
    ]
    for lang in LANGUAGES:
        lines.append(f"    {{ /* {lang} */")
        lines += [f"        {c_wide_literal(messages[lang][key])}," for key in keys]
        lines.append("    },")
    lines.append("};")
    return "\n".join(lines) + "\n"


def make_icon(png: Path, ico: Path, python: Path | str) -> None:
    """``png`` as a multi-size ``.ico``; ``python`` must have PySide6."""
    result = subprocess.run(
        [str(python), "-c", ICON_SCRIPT, str(png), str(ico), *map(str, ICON_SIZES)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise SystemExit(f"Cannot make {ico.name} from {png}:\n{result.stderr}")


def zig_command() -> list[str]:
    """``zig``: from this interpreter if it has ziglang, otherwise from the dev group of uv.lock."""
    if importlib.util.find_spec("ziglang") is not None:
        return [sys.executable, "-m", "ziglang"]
    return [
        "uv",
        "run",
        "--project",
        str(REPO_ROOT),
        "--frozen",
        "--only-group",
        "dev",
        "python",
        "-m",
        "ziglang",
    ]


def build_launcher(out_dir: Path, version: str, icon_python: Path | str | None = None) -> Path:
    """Compile ``out_dir/VFormatter.exe`` for ``version``.

    ``icon_python`` makes the icon (needs PySide6): this interpreter if not given.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    executable = out_dir / EXECUTABLE_NAME

    with tempfile.TemporaryDirectory(prefix="vformatter-launcher-") as tmp:
        work = Path(tmp)
        make_icon(ICON_PNG, work / "VFormatter.ico", icon_python or sys.executable)
        shutil.copy2(MANIFEST, work / MANIFEST.name)
        (work / "VFormatter.rc").write_text(render_rc(version), encoding="utf-8")
        (work / MESSAGES_HEADER).write_text(render_messages(load_messages()), encoding="ascii")

        result = subprocess.run(
            [
                *zig_command(),
                "cc",
                "-target",
                "x86_64-windows-gnu",
                "-O2",
                "-s",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-municode",
                "-Wl,--subsystem,windows",
                "-I",
                str(work),
                "-o",
                str(executable),
                str(SOURCE),
                "VFormatter.rc",
                "-luser32",
                "-lshell32",
            ],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=600,
        )
    if result.returncode != 0:
        raise SystemExit(f"zig cc failed:\n{result.stdout}{result.stderr}")

    # Leftovers of the linker next to the executable.
    for extra in out_dir.glob(f"{executable.stem}.pdb"):
        extra.unlink()
    return executable


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", required=True, help="version without the leading 'v'")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    args = parser.parse_args()

    executable = build_launcher(Path(args.out), args.version)
    print(f"Built {executable} ({executable.stat().st_size // 1024} KiB, version {args.version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
