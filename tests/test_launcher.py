"""VFormatter.exe (packaging/launcher): its resources, that it runs its folder's Python,
and its messages in the user's language (docs/I18N.md)."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest

from vformatter.updates.mode import EXECUTABLE_NAME, RUNTIME_DIR_NAME

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import build_launcher  # noqa: E402

VERSION = "1.2.3-rc1"
IMAGE_SUBSYSTEM_WINDOWS_GUI = 2
RT_GROUP_ICON = 14
RT_MANIFEST = 24
LOAD_LIBRARY_AS_DATAFILE = 0x2

LANGUAGE_VARIABLE = "app.i18n__language"
LANG_RUSSIAN = 0x19
ERROR_MOD_NOT_FOUND = 126
DIALOG_CLASS = "#32770"
MESSAGE_TEXT_ID = 0xFFFF  # the static control with the text of a message box
WM_CLOSE = 0x0010  # closes a box with only OK (a posted IDOK command does not)

# The package of the fake version: reports how it was started.
FAKE_MAIN = """\
import json, sys
from pathlib import Path

report = {"argv": sys.argv[1:], "executable": sys.executable, "path": sys.path}
(Path(__file__).resolve().parents[2] / "run.json").write_text(json.dumps(report), "utf-8")
print("started")
raise SystemExit(7)
"""


@pytest.fixture(scope="module")
def launcher(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_launcher.build_launcher(tmp_path_factory.mktemp("launcher"), VERSION)


def test_file_version() -> None:
    assert build_launcher.file_version("1.3.0") == (1, 3, 0, 0)
    assert build_launcher.file_version("1.3.0-rc1") == (1, 3, 0, 0)
    assert build_launcher.file_version("1.2.2.dev54+g0123abc") == (1, 2, 2, 0)
    for bad in ("v1.3.0", "1.3", "1.70000.0"):
        with pytest.raises(SystemExit):
            build_launcher.file_version(bad)


def subsystem(executable: Path) -> int:
    data = executable.read_bytes()
    pe_header = struct.unpack_from("<I", data, 0x3C)[0]
    optional_header = pe_header + 24
    return struct.unpack_from("<H", data, optional_header + 68)[0]


def version_string(executable: Path, key: str) -> str | None:
    version = ctypes.windll.version
    size = version.GetFileVersionInfoSizeW(str(executable), None)
    data = ctypes.create_string_buffer(size)
    assert version.GetFileVersionInfoW(str(executable), 0, size, data)
    value, length = ctypes.c_void_p(), wintypes.UINT()
    found = version.VerQueryValueW(
        data, f"\\StringFileInfo\\040904B0\\{key}", ctypes.byref(value), ctypes.byref(length)
    )
    return ctypes.wstring_at(value.value, length.value - 1) if found and value.value else None


def has_resource(executable: Path, kind: int) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LoadLibraryExW.restype = ctypes.c_void_p
    kernel32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD]
    kernel32.FindResourceW.restype = ctypes.c_void_p
    kernel32.FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.FreeLibrary.argtypes = [ctypes.c_void_p]
    module = kernel32.LoadLibraryExW(str(executable), None, LOAD_LIBRARY_AS_DATAFILE)
    assert module
    try:
        return bool(kernel32.FindResourceW(module, 1, kind))
    finally:
        kernel32.FreeLibrary(module)


def test_launcher_is_a_windowed_program_with_icon_and_version(launcher: Path) -> None:
    assert launcher.name == EXECUTABLE_NAME
    assert subsystem(launcher) == IMAGE_SUBSYSTEM_WINDOWS_GUI  # no console window
    assert version_string(launcher, "ProductName") == "V-Formatter"
    assert version_string(launcher, "FileDescription") == "V-Formatter"  # Task Manager
    assert version_string(launcher, "FileVersion") == VERSION
    assert has_resource(launcher, RT_GROUP_ICON)
    assert has_resource(launcher, RT_MANIFEST)


def make_version_folder(folder: Path, launcher: Path) -> Path:
    """A version folder around this test's Python: its DLLs, its stdlib through a ._pth."""
    base = Path(sys.base_prefix)
    dll = f"python{sys.version_info.major}{sys.version_info.minor}"
    if not (base / "python3.dll").is_file():
        pytest.skip(f"no python3.dll in {base}")

    runtime = folder / RUNTIME_DIR_NAME
    runtime.mkdir(parents=True)
    for name in ("python3.dll", f"{dll}.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        if (base / name).is_file():
            shutil.copy2(base / name, runtime / name)
    pth_lines = [str(base / "Lib"), str(base / "DLLs"), r"..\src"]
    (runtime / f"{dll}._pth").write_text("\n".join(pth_lines) + "\n", encoding="utf-8")

    package = folder / "src" / "vformatter"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text(FAKE_MAIN, encoding="utf-8")

    shutil.copy2(launcher, folder / EXECUTABLE_NAME)
    return folder / EXECUTABLE_NAME


def test_launcher_runs_python_of_its_folder(launcher: Path, tmp_path: Path) -> None:
    folder = tmp_path / "версия 1"  # spaces and Cyrillic in the path
    executable = make_version_folder(folder, launcher)

    args = ["--verbose", "a b", "файл.mp4", 'quote"d']
    result = subprocess.run(
        [str(executable), *args], capture_output=True, text=True, cwd=tmp_path, timeout=60
    )

    assert result.returncode == 7, result.stderr  # the exit code of the application
    assert result.stdout == "started\n"  # a windowed program, yet the pipe gets the output
    report = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert report["argv"] == args
    assert Path(report["executable"]).resolve() == executable.resolve()
    assert str(folder / "src") in report["path"]


# --------------------------------------------------------------------- #
# messages                                                              #
# --------------------------------------------------------------------- #


def test_every_message_of_the_launcher_is_in_both_catalogs() -> None:
    messages = build_launcher.load_messages()
    assert list(messages) == ["ru_RU", "en_US"]
    assert messages["ru_RU"].keys() == messages["en_US"].keys()

    source = build_launcher.SOURCE.read_text(encoding="utf-8")
    used = set(re.findall(r"\bMSG_([A-Z0-9_]+)\b", source)) - {"COUNT"}
    assert used and used <= {key.upper() for key in messages["ru_RU"]}
    # English texts are English: a Russian copy left untranslated would pass the rest.
    assert not any(re.search("[а-яё]", text, re.I) for text in messages["en_US"].values())


def write_catalogs(folder: Path, ru: dict, en: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for lang, section in (("ru_RU", ru), ("en_US", en)):
        (folder / f"{lang}.json").write_text(
            json.dumps({"other": "x", "launcher": section}, ensure_ascii=False), encoding="utf-8"
        )
    return folder


@pytest.mark.parametrize(
    ("ru", "en", "error"),
    [
        ({"a": "А"}, {"b": "B"}, "differ"),
        ({"a": "Путь {path}"}, {"a": "Path {path}"}, "no parameters"),
        ({"a": " "}, {"a": "A"}, "empty"),
        ({"A-b": "А"}, {"A-b": "A"}, "lower_snake_case"),
        ({"a": "А\tБ"}, {"a": "A"}, "control characters"),
        ({}, {}, "no 'launcher' section"),
    ],
)
def test_load_messages_rejects(tmp_path: Path, ru: dict, en: dict, error: str) -> None:
    with pytest.raises(SystemExit, match=error):
        build_launcher.load_messages(write_catalogs(tmp_path, ru, en))


def test_messages_header() -> None:
    assert build_launcher.c_wide_literal('Путь "C:\\x"??=') == (
        'L"\\u041f\\u0443\\u0442\\u044c \\"C:\\\\x\\"\\?\\?="'
    )
    header = build_launcher.render_messages(
        {
            "ru_RU": {"no_python": "Нет", "windows_error": "Ошибка"},
            "en_US": {"no_python": "None", "windows_error": "Error"},
        }
    )
    assert "enum ui_language { UI_RU_RU, UI_EN_US, UI_COUNT };" in header
    assert "enum message { MSG_NO_PYTHON, MSG_WINDOWS_ERROR, MSG_COUNT };" in header
    assert header.isascii()


user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetDlgItemTextW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def take_message_box(pid: int, timeout: float = 20) -> tuple[str, str]:
    """Title and text of the message box of process ``pid``, then close it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        boxes = []

        def collect(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            if owner.value == pid and name.value == DIALOG_CLASS and user32.IsWindowVisible(hwnd):
                boxes.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(collect), 0)
        if boxes:
            title, text = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(4096)
            user32.GetWindowTextW(boxes[0], title, 256)
            user32.GetDlgItemTextW(boxes[0], MESSAGE_TEXT_ID, text, 4096)
            user32.PostMessageW(boxes[0], WM_CLOSE, 0, 0)
            return title.value, text.value
        time.sleep(0.05)
    raise AssertionError(f"no message box of process {pid} in {timeout} s")


def windows_language() -> str:
    primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    return "ru_RU" if primary == LANG_RUSSIAN else "en_US"


@pytest.mark.parametrize(
    ("setting", "expected"),
    [("ru_RU", "ru_RU"), ("en_us", "en_US"), ("de_DE", None), (None, None)],
)
def test_launcher_speaks_the_language_of_the_application(
    launcher: Path, tmp_path: Path, setting: str | None, expected: str | None
) -> None:
    """Without python\\ of its folder: the box names what failed, the path and the reason."""
    expected = expected or windows_language()  # unknown or unset: the Windows language
    folder = tmp_path / "версия"
    folder.mkdir()
    executable = folder / EXECUTABLE_NAME
    shutil.copy2(launcher, executable)
    env = {k: v for k, v in os.environ.items() if k.lower() != LANGUAGE_VARIABLE}
    if setting is not None:
        env[LANGUAGE_VARIABLE] = setting

    process = subprocess.Popen([str(executable)], env=env)
    try:
        title, text = take_message_box(process.pid)
        assert process.wait(timeout=20) == 1
    finally:
        process.kill()

    messages = build_launcher.load_messages()[expected]
    what, path, _, reason = text.split("\n")
    assert title == "V-Formatter"
    assert what == messages["no_python"]
    assert Path(path) == folder / RUNTIME_DIR_NAME / "python3.dll"
    assert reason.startswith(f"{messages['windows_error']} {ERROR_MOD_NOT_FOUND}: ")
