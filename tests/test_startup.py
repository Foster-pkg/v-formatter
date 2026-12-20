"""Startup of the main window: widgets only from the GUI thread, background results via GuiInvoker."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from loguru import logger  # noqa: E402
from PySide6.QtCore import QThreadPool, qInstallMessageHandler  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vformatter.core.models import VersionsInfoModel, VideoFormat  # noqa: E402
from vformatter.threads.manage import GuiInvoker, Runnable  # noqa: E402
from vformatter.ui.widgets.format_selector_widget import FormatSelectorWidget  # noqa: E402


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def pump_until(app: QApplication, predicate, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return predicate()


def test_gui_invoker_runs_in_gui_thread(qapp: QApplication) -> None:
    invoker = GuiInvoker()
    ran_in: list[int] = []

    worker = threading.Thread(
        target=invoker.call, args=(lambda: ran_in.append(threading.get_ident()),)
    )
    worker.start()
    worker.join()

    assert pump_until(qapp, lambda: ran_in)
    assert ran_in == [threading.get_ident()]


def test_runnable_logs_exceptions() -> None:
    messages: list[str] = []
    sink = logger.add(lambda m: messages.append(str(m)), level="ERROR")
    try:

        def broken() -> None:
            raise RuntimeError("boom")

        Runnable(broken).run()
    finally:
        logger.remove(sink)

    assert any("broken" in m and "boom" in m for m in messages)


def formats(*names: str) -> list[VideoFormat]:
    return [VideoFormat(extension=n, description=n, muxing=True) for n in names]


def test_format_fill_keeps_choice_silently(qapp: QApplication) -> None:
    changes: list[str] = []
    widget = FormatSelectorWidget("format", changes.append)
    widget.fill(formats("mp4", "mkv"))
    widget.set_current_value("mkv")
    changes.clear()

    widget.fill(formats("avi", "mkv", "mp4"))

    assert widget.current_value == "mkv"
    assert changes == []


class StubUpdater:
    def __init__(self) -> None:
        self.versions_data = VersionsInfoModel(current="v1.2.2")
        self.thread: int | None = None

    def startup(self) -> VersionsInfoModel:
        self.thread = threading.get_ident()
        self.versions_data.latest = "v1.2.2"
        self.versions_data.all = ["v1.2.2"]
        return self.versions_data

    def prepare_update(self, target_tag: str) -> None: ...

    def cleanup(self) -> bool:
        return True

    def launch_updater(self, target_tag: str) -> None: ...

    def confirm_startup(self) -> None: ...


@pytest.mark.skipif(
    (REPO_ROOT / "binaries" / "ffmpeg.exe").stat().st_size < 1_000_000,
    reason="ffmpeg.exe is a Git LFS pointer",
)
def test_main_window_startup(qapp: QApplication, tmp_path: Path) -> None:
    from vformatter.core.concatenator import VideoConcatenator
    from vformatter.core.database import FormatRegistry, MetadataRegistry, Registry, VideoRegistry
    from vformatter.core.meta import VideoMetaProcessor
    from vformatter.core.settings import load_settings
    from vformatter.ui.i18n import I18n
    from vformatter.ui.main_window import MainWindow

    settings = load_settings()

    qt_messages: list[str] = []
    qInstallMessageHandler(lambda mode, context, message: qt_messages.append(message))

    registry = Registry(tmp_path / "db.sqlite", VideoRegistry, MetadataRegistry, FormatRegistry)
    registry.init()
    registry.formats.replace_all(formats("stale"))  # a cache from an older ffmpeg build
    updater = StubUpdater()

    window = MainWindow(
        settings.ffmpeg,
        settings.media.icons.main_icon_path,
        settings.media.icons.origin_icon_path,
        I18n(settings.i18n.default_locale, settings.i18n.locales_dir),
        settings.app_info,
        updater,
        VideoConcatenator(tmp_path / "tmp", settings.ffmpeg, "list.txt", "utf-8"),
        VideoMetaProcessor(settings.ffprobe, registry.videos),
        registry,
    )
    try:
        combo = window.format_selector_manager.widget.combo
        assert QThreadPool.globalInstance().waitForDone(30000)
        assert pump_until(qapp, lambda: combo.count() > 100)

        extensions = {combo.itemData(i) for i in range(combo.count())}
        assert {"mp4", "h264", "h265"} <= extensions
        assert "stale" not in extensions
        assert "stale" not in {fmt.extension for fmt in registry.formats.list_all()}

        assert updater.thread not in (None, threading.get_ident())
        assert pump_until(
            qapp, lambda: "v1.2.2" in window.version_manager.widget.version_label.text()
        )
        assert not [m for m in qt_messages if "inconsistent" in m or "thread" in m.lower()]
    finally:
        qInstallMessageHandler(None)
        window.close()
        registry.close()
