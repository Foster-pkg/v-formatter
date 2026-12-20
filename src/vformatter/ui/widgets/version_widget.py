from loguru import logger
from packaging.version import InvalidVersion, Version
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QWidget,
)

from vformatter.core.models import UNKNOWN_VERSION, VersionsInfoModel
from vformatter.ui.i18n import I18n
from vformatter.ui.models import VersionStatus
from vformatter.workers.prepare_update_worker import PrepareUpdateWorker, UpdaterProtocol


class VersionWidget(QWidget):
    update_requested = Signal()
    switch_version_requested = Signal(str)

    def __init__(
        self,
        label: str,
        update_button_label: str,
        all_versions_label: str,
        unknown_version_label: str = UNKNOWN_VERSION,
    ) -> None:
        super().__init__()

        self.unknown_version_label = unknown_version_label

        self.label = label
        self.update_button_label = update_button_label
        self.all_versions_label = all_versions_label

        self._model: VersionsInfoModel | None = None

        self._init_ui()

    def _init_ui(self) -> None:
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.version_label = QLabel(f"{self.label}: {self.unknown_version_label}")
        self.update_btn = QPushButton(self.update_button_label)
        self.update_btn.setVisible(False)
        self.update_btn.clicked.connect(self._on_update_clicked)

        self.versions_label = QLabel(self.all_versions_label)
        self.version_combo = QComboBox()
        self.version_combo.currentIndexChanged.connect(self._on_combo_changed)

        layout.addWidget(self.version_label)
        layout.addWidget(self.update_btn)
        layout.addWidget(self.versions_label)
        layout.addWidget(self.version_combo)
        self.setLayout(layout)

    def set_model(self, model: VersionsInfoModel) -> None:
        self.update_btn.blockSignals(True)
        self.refresh(model)
        self._model = model
        self.update_btn.blockSignals(False)

    def refresh(self, model: VersionsInfoModel) -> None:
        current = model.current
        latest = model.latest
        all_versions = model.all

        if latest == UNKNOWN_VERSION:
            status = VersionStatus.cant_check
            update_btn_visible = False
        elif is_up_to_date(current, latest):
            status = VersionStatus.actual
            update_btn_visible = False
        else:
            status = VersionStatus.need_update
            update_btn_visible = True

        self.version_label.setText(f"{self.label} {current} {status}")

        self.update_btn.setVisible(update_btn_visible)

        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        self.version_combo.addItems(all_versions)

        if current in set(all_versions):
            self.version_combo.setCurrentText(current)

        self.version_combo.blockSignals(False)

    def reset_selection(self) -> None:
        """Show the running version again after a declined switch."""
        if not self._model:
            return

        self.version_combo.blockSignals(True)
        self.version_combo.setCurrentText(self._model.current)
        self.version_combo.blockSignals(False)

    def _on_update_clicked(self) -> None:
        if not self._model:
            return

        self.update_requested.emit()

    def _on_combo_changed(self) -> None:
        if not self._model:
            return

        selected = self.version_combo.currentText()
        if selected != self._model.current:
            self.switch_version_requested.emit(selected)


def is_up_to_date(current: str, latest: str) -> bool:
    """``current`` is ``latest`` or newer; a non-release current (commit hash) is outdated."""
    if current == latest:
        return True

    try:
        return Version(current.lstrip("v")) >= Version(latest.lstrip("v"))
    except InvalidVersion:
        return False


class VersionManager:
    def __init__(
        self,
        parent: QWidget,
        updater: UpdaterProtocol,
        i18n: I18n,
        label: str,
        update_button_label: str,
        all_versions_label: str,
        unknown_version_label: str = UNKNOWN_VERSION,
    ) -> None:
        self.__parent = parent
        self.__updater = updater
        self._i18n = i18n
        self._prepare_worker: PrepareUpdateWorker | None = None
        self._progress_dialog: QProgressDialog | None = None
        self._update_cancelled = False

        self.widget = VersionWidget(
            label,
            update_button_label,
            all_versions_label,
            unknown_version_label,
        )
        self.widget.update_requested.connect(self._on_update_requested)
        self.widget.switch_version_requested.connect(self._on_switch_version_requested)

    def load_versions(self) -> VersionsInfoModel:
        """Query versions (network); any thread."""
        return self.__updater.startup()

    def show_versions(self, model: VersionsInfoModel) -> None:
        """GUI thread only."""
        self.widget.set_model(model)

    def _on_update_requested(self) -> None:
        latest = self.__updater.versions_data.latest

        if latest == UNKNOWN_VERSION:
            logger.warning(self._i18n.t("version.log.update_not_found"))
            QMessageBox.warning(
                self.__parent,
                self._i18n.t("version.error.title"),
                self._i18n.t("version.error.update_not_found"),
            )
            return

        self._launch_updater(latest)

    def _on_switch_version_requested(self, version_tag: str) -> None:
        reply = QMessageBox.question(
            self.__parent,
            self._i18n.t("version.switch.title"),
            self._i18n.t("version.switch.message", version_tag),
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self._launch_updater(version_tag)
        else:
            self.widget.reset_selection()

    def _close_progress_dialog(self) -> None:
        if self._progress_dialog is None:
            return

        # QProgressDialog emits ``canceled`` on close(): detach first.
        self._progress_dialog.canceled.disconnect(self._cancel_update_preparation)
        self._progress_dialog.close()
        self._progress_dialog = None

    def _on_update_prepared(self) -> None:
        if self._update_cancelled:
            logger.info(self._i18n.t("version.log.cancelled"))
            return

        self._close_progress_dialog()
        version_tag = self._prepare_worker.version

        try:
            self.__updater.launch_updater(version_tag)
        except Exception as e:
            logger.exception(self._i18n.t("version.log.launch_error", str(e)))
            self.widget.reset_selection()
            QMessageBox.critical(
                self.__parent,
                self._i18n.t("version.error.title"),
                self._i18n.t("version.error.launch_failed", str(e)),
            )
            return

        self.__parent.close()

    def _on_update_prepare_error(self, error_msg: str) -> None:
        if self._update_cancelled:
            return

        self._close_progress_dialog()
        self.widget.reset_selection()
        logger.error(self._i18n.t("version.log.prepare_error", error_msg))
        QMessageBox.critical(
            self.__parent,
            self._i18n.t("version.error.title"),
            self._i18n.t("version.error.prepare_failed", error_msg),
        )

    def _cancel_update_preparation(self) -> None:
        # The download keeps running in the worker; its result is ignored.
        self._update_cancelled = True
        self._close_progress_dialog()
        self.widget.reset_selection()

    def _launch_updater(self, version_tag: str) -> None:
        if self._prepare_worker is not None and self._prepare_worker.isRunning():
            logger.warning(self._i18n.t("version.log.busy"))
            return

        self._update_cancelled = False
        self._progress_dialog = QProgressDialog(
            self._i18n.t("version.progress.preparing_update"),
            self._i18n.t("version.progress.cancel"),
            0,
            0,
            self.__parent,
        )
        self._progress_dialog.setWindowTitle(self._i18n.t("version.progress.title"))
        self._progress_dialog.setWindowModality(Qt.WindowModal)
        self._progress_dialog.setMinimumDuration(0)
        self._progress_dialog.setValue(0)
        self._progress_dialog.canceled.connect(self._cancel_update_preparation)
        self._progress_dialog.show()

        self._prepare_worker = PrepareUpdateWorker(self.__updater, version_tag)
        self._prepare_worker.prepared.connect(self._on_update_prepared)
        self._prepare_worker.failed.connect(self._on_update_prepare_error)

        self._prepare_worker.start()

        QApplication.processEvents()
