"""Application start: everything happens in ``main()``, nothing on import.

Order matters: settings (``.env`` of the installation) → log → unhandled errors into
the log → error reports (unless the user turned them off) → temporary folder and database →
Windows taskbar identity → Qt → window → the notice about reports, once.
"""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

import requests
from loguru import logger
from PySide6 import __version__ as PYSIDE_VERSION
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from vformatter.core.concatenator import VideoConcatenator
from vformatter.core.database import FormatRegistry, MetadataRegistry, Registry, VideoRegistry
from vformatter.core.errors import install_error_logging
from vformatter.core.meta import VideoMetaProcessor
from vformatter.core.models import UNKNOWN_VERSION, ArgsModel
from vformatter.core.run_temp import RunTempDir, remove_stale_run_dirs
from vformatter.core.settings import APP_DIR, APP_NAME, INSTALL_ROOT, Settings, load_settings
from vformatter.core.utils import parse_args, startup
from vformatter.reporting import ErrorReporting
from vformatter.ui.error_dialog import install_error_dialog
from vformatter.ui.i18n import I18n, get_windows_ui_language
from vformatter.ui.main_window import MainWindow
from vformatter.ui.qt_messages import install_qt_message_handler
from vformatter.ui.reporting import settle_reporting
from vformatter.updates.mode import (
    DISTRIBUTION_NAME,
    InstallMode,
    detect_install_mode,
    read_package_version,
)
from vformatter.updates.release_updater import DevelopmentUpdater, ReleaseUpdater
from vformatter.workers.prepare_update_worker import UpdaterProtocol

# Windows groups taskbar buttons and picks their icon by this id; without it the
# window belongs to pythonw.exe and shows the Python icon.
APP_USER_MODEL_ID = "Foster-pkg.VFormatter"
ORGANIZATION_NAME = "Foster-pkg"
CRASH_LOG_NAME = "crash.log"
# Where the MSI installs (packaging/msi/vformatter.wxs), under %LOCALAPPDATA%.
MSI_INSTALL_DIR = Path("Programs") / "V-Formatter"
# Errors of an offline computer, not of the application (update checks, downloads).
OFFLINE_ERRORS = (requests.ConnectionError, requests.Timeout)


def set_windows_app_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Must run before the first window is created."""
    if sys.platform != "win32":
        return

    import ctypes

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except (AttributeError, OSError) as e:
        logger.warning("Cannot set the AppUserModelID: {}", e)


def create_updater(settings: Settings, install_mode: InstallMode) -> UpdaterProtocol:
    """ReleaseUpdater for a release installation; a development copy only shows releases."""
    updater_class = ReleaseUpdater if install_mode is InstallMode.packaged else DevelopmentUpdater
    # Both from the package metadata: the wheel in a version folder, uv sync in a checkout.
    current_version = read_package_version()

    return updater_class(
        github_owner=settings.origin.owner,
        github_repo=settings.origin.repo,
        app_dir=APP_DIR,
        install_root=INSTALL_ROOT,
        download_dir=settings.updates.updater_dir,
        current_version=current_version or UNKNOWN_VERSION,
        allow_unverified=settings.updates.insecure,
        github_token=settings.updates.github_token_value,
    )


def install_kind(install_mode: InstallMode, install_root: Path = INSTALL_ROOT) -> str:
    """``msi``, ``zip`` or ``development``: update problems differ between them."""
    if install_mode is InstallMode.development:
        return "development"
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data and os.path.normcase(install_root) == os.path.normcase(
        Path(local_app_data) / MSI_INSTALL_DIR
    ):
        return "msi"
    return "zip"


def create_reporting(
    settings: Settings, install_mode: InstallMode, language: str
) -> ErrorReporting | None:
    """The error reports client, if this build has a DSN and ``.env`` does not turn it off.

    Reports are on until the user turns them off (``ErrorReporting.set_enabled``).
    """
    dsn = settings.reporting.dsn_value
    if not settings.reporting.enabled or dsn is None:
        return None

    version = (read_package_version() or UNKNOWN_VERSION).removeprefix("v")
    return ErrorReporting(
        dsn,
        release=f"{DISTRIBUTION_NAME}@{version}",
        environment="production" if install_mode is InstallMode.packaged else "development",
        state_file=settings.reporting.state_file,
        # The version folder, the data of the installation, temporary files: their paths name
        # the user; in events they read <app>\src\..., the rest of a path is <path>.
        roots={"<app>": APP_DIR, "<data>": INSTALL_ROOT, "<temp>": settings.tmp_root},
        tags={"install": install_kind(install_mode), "ui.language": language},
        contexts={
            "os": {"name": platform.system(), "version": platform.version()},
            "qt": {"pyside6": PYSIDE_VERSION},
        },
        ca_certs=settings.reporting.ca_certs,
        ignore_errors=OFFLINE_ERRORS,
    )


def start_reporting(reporting: ErrorReporting | None) -> int | None:
    """Errors of the log go to ``reporting``; the SDK starts unless reports are off.

    The id of the loguru handler, None without reports.
    """
    if reporting is None:
        logger.info("Error reports: not in this build")
        return None

    # The sink decides by itself: only records with an exception, only while reports are on.
    handler = logger.add(
        reporting.log_sink,
        level="ERROR",
        format="{message}",
        filter=lambda record: record["exception"] is not None,
        backtrace=False,
        diagnose=False,
        catch=True,
    )
    reporting.start()
    if not reporting.enabled:
        state = "off"
    elif reporting.chosen:
        state = "on"
    else:
        state = "on, the notice is not shown yet"
    logger.info("Error reports: {}", state)
    return handler


def run_app(
    settings: Settings,
    args: ArgsModel,
    registry: Registry,
    tmp_dir: Path,
    install_mode: InstallMode,
    reporting: ErrorReporting | None = None,
    crash_log: Path | None = None,
) -> int:
    meta_processor = VideoMetaProcessor(
        settings.ffprobe,
        getattr(
            registry,
            VideoRegistry.__table_name__,
        ),
    )
    video_concatenator = VideoConcatenator(
        tmp_dir / "concat",
        settings.ffmpeg,
        settings.source_list_filename,
        settings.default_encoding,
        settings.ignore,
    )
    logger.info("Install mode: {} ({}, data in {})", install_mode, APP_DIR, INSTALL_ROOT)

    updater = create_updater(settings, install_mode)
    i18n = I18n(
        get_windows_ui_language(settings.i18n.default_locale),
        settings.i18n.locales_dir,
    )

    set_windows_app_id()
    install_qt_message_handler()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORGANIZATION_NAME)

    window = MainWindow(
        settings.ffmpeg,
        settings.media.icons.main_icon_path,
        settings.media.icons.origin_icon_path,
        i18n,
        settings.app_info,
        updater,
        video_concatenator,
        meta_processor,
        registry,
        log_level="DEBUG" if args.verbose else "INFO",
        reporting=reporting,
    )
    install_error_dialog(window, i18n, settings.logging.file_path)
    window.show()

    if reporting is not None and crash_log is not None:
        # Once the window is on the screen: the notice has a parent to stand on.
        QTimer.singleShot(0, lambda: settle_reporting(window, i18n, reporting, crash_log))

    try:
        updater.confirm_startup()
    except Exception as e:
        logger.exception("Update confirmation failed: {}", e)

    return app.exec()


def main(argv: list[str] | None = None) -> int:
    """Entry point of ``python -m vformatter`` and of the ``v-formatter`` GUI script."""
    args = parse_args(argv)
    settings = load_settings()

    startup(
        settings.i18n.default_locale,
        rotation=settings.logging.rotation,
        retention=settings.logging.retention,
        compression=settings.logging.compression,
        file_format=settings.logging.file_format,
        encoding=settings.default_encoding,
        console_format=settings.logging.console_format,
        verbose=args.verbose,
        log_file=settings.logging.file_path,
    )
    crash_log = settings.logging.file_path.parent / CRASH_LOG_NAME
    install_error_logging(crash_log)

    install_mode = detect_install_mode(APP_DIR)
    reporting = create_reporting(
        settings, install_mode, get_windows_ui_language(settings.i18n.default_locale)
    )
    start_reporting(reporting)

    # Another running copy keeps its own directory; ones of crashed runs are removed.
    run_temp = RunTempDir(settings.tmp_root)
    stale = remove_stale_run_dirs(settings.tmp_root, keep=run_temp.path)
    if stale:
        logger.info("Removed temporary files of {} finished run(s)", len(stale))

    registry = Registry(
        settings.db.path,
        VideoRegistry,
        MetadataRegistry,
        FormatRegistry,
    )

    exit_code = 1
    try:
        registry.init()
        exit_code = run_app(
            settings, args, registry, run_temp.path, install_mode, reporting, crash_log
        )
    except Exception as e:
        logger.exception("Application failed: {}", e)
    finally:
        registry.close()
        run_temp.cleanup()

    if exit_code != 0:
        logger.error("Application exited with code {}", exit_code)
    else:
        logger.info("Application exited successfully")

    return exit_code
