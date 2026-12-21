"""The user guide: its pages and links, where the app finds it, the window that shows it."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from vformatter.core.models import AppInfoModel  # noqa: E402
from vformatter.ui import guide as guide_module  # noqa: E402
from vformatter.ui.guide import GuideDialog, find_guide  # noqa: E402
from vformatter.ui.i18n import I18n  # noqa: E402
from vformatter.ui.models import Lang  # noqa: E402
from vformatter.ui.widgets import repo_origin_widget  # noqa: E402
from vformatter.ui.widgets.repo_origin_widget import RepoOriginWidget  # noqa: E402

GUIDE_DIR = REPO_ROOT / "docs" / "guide"
LOCALES_DIR = REPO_ROOT / "src" / "vformatter" / "locales"
LANGUAGES = sorted(path.name for path in GUIDE_DIR.iterdir() if path.is_dir())
PAGES = sorted(GUIDE_DIR.rglob("*.md"))
# [text](target) and ![alt](target); a target ends at a space (an optional title follows).
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)")
EXTERNAL = ("http://", "https://", "mailto:")


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def i18n() -> I18n:
    return I18n(Lang.ru_RU, LOCALES_DIR)


def local_links(page: Path) -> list[str]:
    links = LINK_RE.findall(page.read_text(encoding="utf-8"))
    return [link for link in links if not link.startswith(EXTERNAL)]


def title(page: Path) -> str:
    first = page.read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("# "), f"{page}: a page starts with its # title"
    return first.removeprefix("# ")


# ---------------------------------------------------------------- pages ------------- #


def test_every_language_has_a_first_page() -> None:
    assert "ru_RU" in LANGUAGES
    for language in LANGUAGES:
        assert (GUIDE_DIR / language / "index.md").is_file()


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.relative_to(GUIDE_DIR).as_posix())
def test_links_stay_inside_the_language(page: Path) -> None:
    """The package carries docs/guide only: a link out of it would break in a release."""
    language_dir = GUIDE_DIR / page.relative_to(GUIDE_DIR).parts[0]
    for link in local_links(page):
        assert not link.startswith("#"), f"{page.name}: anchors do not work in the window"
        target = (page.parent / link).resolve()
        assert target.is_file(), f"{page.name}: {link} does not exist"
        assert target.is_relative_to(language_dir), f"{page.name}: {link} leaves {language_dir}"


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_page_is_reachable_from_the_first(language: str) -> None:
    language_dir = GUIDE_DIR / language
    seen: set[Path] = set()
    todo = [language_dir / "index.md"]
    while todo:
        page = todo.pop()
        if page in seen:
            continue
        seen.add(page)
        todo += [
            (page.parent / link).resolve() for link in local_links(page) if link.endswith(".md")
        ]

    assert seen == {page.resolve() for page in language_dir.rglob("*.md")}


def test_languages_have_the_same_pages() -> None:
    """A translation is complete: every language has the pages of the Russian guide."""

    def pages(language: str) -> list[str]:
        language_dir = GUIDE_DIR / language
        return sorted(p.relative_to(language_dir).as_posix() for p in language_dir.rglob("*.md"))

    for language in LANGUAGES:
        assert pages(language) == pages("ru_RU"), language


# ---------------------------------------------------------------- lookup ------------ #


def make_guide(root: Path, *languages: str) -> Path:
    for language in languages:
        (root / language).mkdir(parents=True)
        (root / language / "index.md").write_text(f"# {language}\n", encoding="utf-8")
    return root


def test_find_guide_prefers_the_package_copy(tmp_path: Path) -> None:
    package = make_guide(tmp_path / "package", "ru_RU")
    docs = make_guide(tmp_path / "docs", "ru_RU")

    assert find_guide("ru_RU", [package, docs]) == package / "ru_RU" / "index.md"
    # A clone has no package copy: docs/guide is the source.
    assert find_guide("ru_RU", [tmp_path / "missing", docs]) == docs / "ru_RU" / "index.md"


def test_find_guide_falls_back_to_english_then_russian(tmp_path: Path) -> None:
    russian = make_guide(tmp_path / "ru", "ru_RU")
    both = make_guide(tmp_path / "both", "ru_RU", "en_US")

    assert find_guide("de_DE", [russian]) == russian / "ru_RU" / "index.md"
    assert find_guide("de_DE", [both]) == both / "en_US" / "index.md"
    assert find_guide("ru_RU", [both]) == both / "ru_RU" / "index.md"
    assert find_guide("ru_RU", [tmp_path / "missing"]) is None


def test_the_app_finds_the_guide_of_the_repository() -> None:
    assert find_guide("ru_RU") == GUIDE_DIR / "ru_RU" / "index.md"


# ---------------------------------------------------------------- window ------------ #


@pytest.mark.parametrize("language", LANGUAGES)
def test_dialog_renders_every_page_as_markdown(
    qapp: QApplication, i18n: I18n, language: str
) -> None:
    index = GUIDE_DIR / language / "index.md"
    dialog = GuideDialog(index, i18n)
    browser = dialog.browser

    assert browser.toPlainText().splitlines()[0] == title(index)
    assert not dialog.back_btn.isEnabled()

    for link in local_links(index):
        browser.setSource(browser.source().resolved(QUrl(link)))
        qapp.processEvents()
        # Read as Markdown, not as text: the title has no "# " in front.
        assert browser.toPlainText().splitlines()[0] == title(index.parent / link)
        assert dialog.back_btn.isEnabled()

        browser.home()
        qapp.processEvents()
        assert browser.toPlainText().splitlines()[0] == title(index)

    dialog.deleteLater()


def test_guide_texts_are_in_both_catalogs() -> None:
    for catalog in ("ru_RU.json", "en_US.json"):
        data = json.loads((LOCALES_DIR / catalog).read_text(encoding="utf-8"))
        assert {"guide", "guide_tooltip"} <= data["origin"].keys(), catalog
        assert {"title", "back", "home"} <= data["guide"].keys(), catalog


# ---------------------------------------------------------------- button ------------ #


APP_INFO = AppInfoModel(
    name="V-Formatter",
    orign_url="https://example.invalid/repo",
    feedback_url="https://example.invalid/issues",
)


def test_guide_button_opens_one_window(qapp: QApplication, i18n: I18n) -> None:
    index = GUIDE_DIR / "ru_RU" / "index.md"
    widget = RepoOriginWidget(APP_INFO, i18n, guide_index=index)

    assert widget.guide_btn is not None
    assert widget.guide_btn.text() == i18n.t("origin.guide")
    # Guide | GitHub | Feedback
    assert len([label for label in widget.findChildren(QLabel) if label.text() == "|"]) == 2

    widget.guide_btn.click()
    dialog = widget.guide_dialog
    assert dialog is not None and dialog.isVisible()
    assert dialog.browser.source() == QUrl.fromLocalFile(index.as_posix())

    widget.guide_btn.click()
    assert widget.guide_dialog is dialog

    dialog.close()
    widget.deleteLater()


def test_no_guide_no_button(
    qapp: QApplication, i18n: I18n, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repo_origin_widget, "find_guide", lambda language: None)
    widget = RepoOriginWidget(APP_INFO, i18n)

    assert widget.guide_btn is None
    assert len([label for label in widget.findChildren(QLabel) if label.text() == "|"]) == 1
    widget.deleteLater()


def test_guide_dirs_are_the_package_copy_then_docs() -> None:
    package_dir = Path(guide_module.__file__).resolve().parents[1]
    assert guide_module.GUIDE_DIRS == (package_dir / "guide", REPO_ROOT / "docs" / "guide")
