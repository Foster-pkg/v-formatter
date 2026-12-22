import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QWidget

from vformatter.core.models import AppInfoModel
from vformatter.reporting import ErrorReporting
from vformatter.ui.guide import GuideDialog, find_guide
from vformatter.ui.i18n import I18n

LINK_BUTTON_STYLE = """
    QPushButton {
        color: #4a9eff;
        border: none;
        font-size: 12px;
    }
    QPushButton:hover {
        color: #2a7fff;
        text-decoration: underline;
    }
"""


class RepoOriginWidget(QWidget):
    """Links at the top of the window: the guide, the repository, feedback.

    With error reports in the build, feedback is a menu: the GitHub page and the switch of
    the reports.
    """

    def __init__(
        self,
        app_info: AppInfoModel,
        i18n: I18n,
        origin_icon_path: str | Path | None = None,
        parent: QWidget | None = None,
        guide_index: Path | None = None,
        reporting: ErrorReporting | None = None,
    ) -> None:
        super().__init__(parent)
        self._app_info = app_info
        self._i18n = i18n
        self._origin_icon_path = origin_icon_path
        self._guide_index = guide_index if guide_index is not None else find_guide(i18n.lang)
        self._reporting = reporting
        self.guide_btn: QPushButton | None = None
        self.guide_dialog: GuideDialog | None = None
        self.feedback_btn: QPushButton | None = None

        self._init_ui()

    def _init_ui(self) -> None:
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        buttons: list[QPushButton] = []

        if self._guide_index is not None:
            self.guide_btn = self._link_button("origin.guide", "origin.guide_tooltip")
            self.guide_btn.clicked.connect(self.open_guide)
            buttons.append(self.guide_btn)

        if self._app_info.orign_url:
            btn_github = self._link_button("origin.repo", "origin.repo_tooltip")
            btn_github.clicked.connect(lambda: webbrowser.open(self._app_info.orign_url))

            if self._origin_icon_path:
                icon_path = Path(self._origin_icon_path)
                if icon_path.exists():
                    btn_github.setIcon(QIcon(icon_path.as_posix()))
                    btn_github.setIconSize(
                        btn_github.fontMetrics().size(Qt.TextSingleLine, "X") * 1.5
                    )

            buttons.append(btn_github)

        if self._app_info.feedback_url:
            self.feedback_btn = self._link_button("origin.feedback", "origin.feedback_tooltip")
            if self._reporting is None:
                self.feedback_btn.clicked.connect(self.open_feedback_page)
            else:
                self.feedback_btn.clicked.connect(self.show_feedback_menu)
            buttons.append(self.feedback_btn)

        for position, button in enumerate(buttons):
            if position:
                layout.addWidget(self._separator())
            layout.addWidget(button)

        self.setLayout(layout)

    def _link_button(self, text_key: str, tooltip_key: str) -> QPushButton:
        button = QPushButton(self._i18n.t(text_key))
        button.setFlat(True)
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(LINK_BUTTON_STYLE)
        button.setToolTip(self._i18n.t(tooltip_key))
        return button

    @staticmethod
    def _separator() -> QLabel:
        separator = QLabel("|")
        separator.setStyleSheet("color: #888; font-size: 14px;")
        separator.setFixedWidth(12)
        separator.setAlignment(Qt.AlignCenter)
        return separator

    def open_feedback_page(self) -> None:
        webbrowser.open(self._app_info.feedback_url)

    def feedback_menu(self) -> QMenu:
        """The GitHub page and the switch of error reports, checked as the user decided."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        page = menu.addAction(self._i18n.t("origin.feedback_page"))
        page.triggered.connect(self.open_feedback_page)
        menu.addSeparator()

        reports = menu.addAction(self._i18n.t("origin.reporting"))
        reports.setToolTip(self._i18n.t("origin.reporting_tooltip"))
        reports.setCheckable(True)
        reports.setChecked(self._reporting is not None and self._reporting.consent is True)
        if self._reporting is not None:
            reports.toggled.connect(self._reporting.set_consent)
        return menu

    def show_feedback_menu(self) -> None:
        """Under the feedback button, like a drop-down."""
        menu = self.feedback_menu()
        anchor = self.feedback_btn or self
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()

    def open_guide(self) -> None:
        """One guide window: a second click brings it to the front."""
        if self.guide_dialog is None:
            self.guide_dialog = GuideDialog(self._guide_index, self._i18n, self.window())
        self.guide_dialog.show()
        self.guide_dialog.raise_()
        self.guide_dialog.activateWindow()


class RepoOriginManager:
    def __init__(
        self,
        app_info: AppInfoModel,
        i18n: I18n,
        origin_icon_path: str | Path | None = None,
        parent: QWidget | None = None,
        reporting: ErrorReporting | None = None,
    ) -> None:
        self.widget = RepoOriginWidget(
            app_info, i18n, origin_icon_path, parent, reporting=reporting
        )
