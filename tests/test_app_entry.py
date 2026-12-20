"""Start of the application: one package, nothing done on import, unhandled errors logged."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget  # noqa: E402

from vformatter.core.settings import PACKAGE_DIR  # noqa: E402
from vformatter.core.utils import parse_args  # noqa: E402
from vformatter.ui.error_dialog import ErrorDialog  # noqa: E402
from vformatter.ui.i18n import I18n  # noqa: E402
from vformatter.ui.models import Lang  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"


def run_python(
    code: str, tmp_path: Path, *args: str, src_dir: Path = SRC_DIR
) -> subprocess.CompletedProcess:
    """A fresh interpreter with ``src_dir`` first on sys.path: a copy wins over the install."""
    script = tmp_path / "probe.py"
    script.write_text(f"import sys\nsys.path.insert(0, {str(src_dir)!r})\n{code}", encoding="utf-8")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=tmp_path,
    )


def test_import_does_nothing(tmp_path: Path) -> None:
    # A copy in an empty folder: logs/ and db/ of the checkout exist and would hide a mkdir.
    app_dir = tmp_path / "app"
    shutil.copytree(
        SRC_DIR / "vformatter",
        app_dir / "src" / "vformatter",
        ignore=shutil.ignore_patterns("__pycache__"),
    )

    probe = run_python(
        """
import importlib, json, os, pathlib, pkgutil

made = []
mkdir = pathlib.Path.mkdir
makedirs = os.makedirs


def spy_mkdir(self, *args, **kwargs):
    made.append(str(self))
    return mkdir(self, *args, **kwargs)


def spy_makedirs(name, *args, **kwargs):
    made.append(str(name))
    return makedirs(name, *args, **kwargs)


pathlib.Path.mkdir = spy_mkdir
os.makedirs = spy_makedirs
hook = sys.excepthook

import vformatter

for module in pkgutil.walk_packages(vformatter.__path__, "vformatter."):
    if module.name != "vformatter.__main__":
        importlib.import_module(module.name)

from PySide6.QtCore import QCoreApplication

print(json.dumps({
    "made": made,
    "excepthook_kept": sys.excepthook is hook,
    "qt_app": QCoreApplication.instance() is not None,
}))
""",
        tmp_path,
        src_dir=app_dir / "src",
    )
    assert probe.returncode == 0, probe.stderr
    result = json.loads(probe.stdout.strip().splitlines()[-1])

    assert result == {"made": [], "excepthook_kept": True, "qt_app": False}
    assert sorted(path.name for path in app_dir.iterdir()) == ["src"]


def test_module_reaches_main(tmp_path: Path) -> None:
    # --help ends in parse_args, before settings, logs or Qt: the import chain is what runs.
    start = subprocess.run(
        [sys.executable, "-m", "vformatter", "--help"],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=tmp_path,
    )

    assert start.returncode == 0, start.stderr
    assert start.stdout.startswith("usage: vformatter")


def test_parse_args_takes_argv() -> None:
    assert parse_args(["-v"]).verbose is True
    assert parse_args([]).verbose is False


def test_unhandled_errors_are_logged(tmp_path: Path) -> None:
    log = tmp_path / "app.log"
    crash = tmp_path / "logs" / "crash.log"
    probe = run_python(
        f"""
import threading
from loguru import logger
from vformatter.core.errors import add_error_reporter, install_error_logging

logger.remove()
logger.add({str(log)!r}, level="DEBUG")
install_error_logging(__import__("pathlib").Path({str(crash)!r}))

reported = []
add_error_reporter(lambda error: reported.append(str(error)))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

app = QApplication([])


def slot():
    raise RuntimeError("slot failed")


QTimer.singleShot(0, slot)
QTimer.singleShot(200, app.quit)
app.exec()

worker = threading.Thread(target=lambda: 1 / 0, name="worker")
worker.start()
worker.join()
print(reported)
""",
        tmp_path,
    )
    assert probe.returncode == 0, probe.stderr

    text = log.read_text(encoding="utf-8")
    assert "Unhandled exception" in text and "RuntimeError: slot failed" in text
    assert "Unhandled exception in thread worker" in text and "ZeroDivisionError" in text
    # Only sys.excepthook reports to the window; plain threads are logged.
    assert probe.stdout.strip().splitlines()[-1] == "['slot failed']"
    assert crash.is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows taskbar identity")
def test_windows_app_id(tmp_path: Path) -> None:
    probe = run_python(
        """
import ctypes
from vformatter.app import APP_USER_MODEL_ID, set_windows_app_id

set_windows_app_id()
value = ctypes.c_wchar_p()
ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(value))
print(value.value == APP_USER_MODEL_ID)
ctypes.windll.ole32.CoTaskMemFree(value)
""",
        tmp_path,
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip().splitlines()[-1] == "True"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_error_dialog_shows_error_of_other_thread(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda parent, title, text: shown.append((title, text))
    )
    parent = QWidget()
    log_file = tmp_path / "VFormatter.log"
    dialog = ErrorDialog(parent, I18n(Lang.ru_RU, PACKAGE_DIR / "locales"), log_file)

    worker = threading.Thread(target=dialog.report, args=(ValueError("bad value"),))
    worker.start()
    worker.join()

    deadline = time.monotonic() + 5
    while not shown and time.monotonic() < deadline:
        qapp.processEvents()

    assert len(shown) == 1
    title, text = shown[0]
    assert title == "Внутренняя ошибка"
    assert "ValueError: bad value" in text and str(log_file) in text
