"""Application start: everything happens in ``main()``, nothing on import.

Order matters: settings (``.env`` of the installation) → log → unhandled errors into
the log → temporary folder and database → Windows taskbar identity → Qt → window.
"""

from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger
from PySide6.QtWidgets import QApplication

from vformatter.core.concatenator import VideoConcatenator
from vformatter.core.database import FormatRegistry, MetadataRegistry, Registry, VideoRegistry
from vformatter.core.errors import install_error_logging
from vformatter.core.meta import VideoMetaProcessor
from vformatter.core.models import UNKNOWN_VERSION, ArgsModel
from vformatter.core.run_temp import RunTempDir, remove_stale_run_dirs
from vformatter.core.settings import APP_DIR, APP_NAME, INSTALL_ROOT, Settings, load_settings
from vformatter.core.utils import parse_args, startup
from vformatter.ui.error_dialog import install_error_dialog
from vformatter.ui.i18n import I18n, get_windows_ui_language
from vformatter.ui.main_window import MainWindow
from vformatter.ui.qt_messages import install_qt_message_handler
from vformatter.updates.mode import InstallMode, detect_install_mode, read_package_version
from vformatter.updates.release_updater import DevelopmentUpdater, ReleaseUpdater
from vformatter.workers.prepare_update_worker import UpdaterProtocol

# Windows groups taskbar buttons and picks their icon by this id; without it the
# window belongs to pythonw.exe and shows the Python icon.
APP_USER_MODEL_ID = "Foster-pkg.VFormatter"
ORGANIZATION_NAME = "Foster-pkg"
CRASH_LOG_NAME = "crash.log"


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


def run_app(settings: Settings, args: ArgsModel, registry: Registry, tmp_dir: Path) -> int:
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
    install_mode = detect_install_mode(APP_DIR)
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
    )
    install_error_dialog(window, i18n, settings.logging.file_path)
    window.show()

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
    install_error_logging(settings.logging.file_path.parent / CRASH_LOG_NAME)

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
        exit_code = run_app(settings, args, registry, run_temp.path)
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
