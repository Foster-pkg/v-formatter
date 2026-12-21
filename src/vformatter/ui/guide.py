"""The user guide: Markdown pages of ``docs/guide``, shown offline in a window of the app.

A built package carries them as ``vformatter/guide`` (the wheel copies ``docs/guide``
there, see pyproject.toml), so a release shows the guide of its own version without the
network or a browser; a clone reads ``docs/guide`` itself. Each language has its own
folder (``ru_RU/index.md`` and the pages it links to).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from vformatter.core.settings import APP_DIR, PACKAGE_DIR
from vformatter.ui.i18n import I18n

# The package's copy first: in a clone it does not exist, and docs/guide is the source.
GUIDE_DIRS = (PACKAGE_DIR / "guide", APP_DIR / "docs" / "guide")
GUIDE_INDEX = "index.md"
# A language without a guide of its own gets English, then Russian (I18N.md: English is
# the fallback language).
FALLBACK_LANGUAGES = ("en_US", "ru_RU")


def find_guide(language: str, guide_dirs: Iterable[Path] = GUIDE_DIRS) -> Path | None:
    """The first page of the guide in ``language`` or a fallback; None without a guide."""
    languages = dict.fromkeys((language, *FALLBACK_LANGUAGES))
    for guide_dir in guide_dirs:
        for lang in languages:
            index = guide_dir / lang / GUIDE_INDEX
            if index.is_file():
                return index
    return None


class GuideDialog(QDialog):
    """Renders the guide's Markdown: links between pages stay inside, web links open the
    browser."""

    def __init__(self, index: Path, i18n: I18n, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(i18n.t("guide.title"))
        self.resize(860, 720)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        # A .md source is read as Markdown, and so is every .md page a link leads to.
        self.browser.setSource(QUrl.fromLocalFile(index.as_posix()))

        self.back_btn = QPushButton(i18n.t("guide.back"))
        self.back_btn.setEnabled(False)
        self.back_btn.clicked.connect(self.browser.backward)
        self.browser.backwardAvailable.connect(self.back_btn.setEnabled)

        self.home_btn = QPushButton(i18n.t("guide.home"))
        self.home_btn.clicked.connect(self.browser.home)

        buttons = QHBoxLayout()
        buttons.addWidget(self.back_btn)
        buttons.addWidget(self.home_btn)
        buttons.addStretch()

        layout = QVBoxLayout()
        layout.addLayout(buttons)
        layout.addWidget(self.browser)
        self.setLayout(layout)
