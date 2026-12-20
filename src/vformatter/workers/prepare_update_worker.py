from typing import Protocol

from loguru import logger
from PySide6.QtCore import QThread, Signal

from vformatter.core.models import VersionsInfoModel


class UpdaterProtocol(Protocol):
    """Updater interface of the UI: ReleaseUpdater and DevelopmentUpdater."""

    @property
    def versions_data(self) -> VersionsInfoModel: ...

    def startup(self) -> VersionsInfoModel: ...

    def prepare_update(self, target_tag: str) -> None: ...

    def cleanup(self) -> bool: ...

    def launch_updater(self, target_tag: str) -> None: ...

    def confirm_startup(self) -> None: ...


class PrepareUpdateWorker(QThread):
    # Not ``finished``: QThread.finished fires whenever run() returns, errors included.
    prepared = Signal()
    failed = Signal(str)

    def __init__(
        self,
        updater: UpdaterProtocol,
        version_tag: str,
    ) -> None:
        super().__init__()

        self.updater = updater

        self.version = version_tag

    def run(self) -> None:
        try:
            self.updater.prepare_update(self.version)
        except Exception as e:
            logger.exception("Prepare update to {} failed", self.version)
            self.updater.cleanup()
            self.failed.emit(str(e))
            return

        self.updater.cleanup()
        self.prepared.emit()
