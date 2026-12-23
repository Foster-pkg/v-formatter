"""Error reports: on by default, what leaves the computer, limits, crash.log, the window.

The SDK runs for real with a transport that keeps the envelopes: nothing goes to a network.
"""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

import pytest
import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import sentry_sdk  # noqa: E402
from loguru import logger  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from sentry_sdk.transport import Transport  # noqa: E402

from vformatter import app as app_module  # noqa: E402
from vformatter.core.models import AppInfoModel  # noqa: E402
from vformatter.core.settings import PACKAGE_DIR, ReportingSettings, Settings  # noqa: E402
from vformatter.reporting import ErrorReporting, PathScrubber, scrub_event  # noqa: E402
from vformatter.reporting.client import MAX_EVENTS_PER_RUN, crash_summary  # noqa: E402
from vformatter.ui import reporting as ui_reporting  # noqa: E402
from vformatter.ui.i18n import I18n  # noqa: E402
from vformatter.ui.models import Lang  # noqa: E402
from vformatter.ui.widgets import repo_origin_widget  # noqa: E402
from vformatter.ui.widgets.repo_origin_widget import RepoOriginWidget  # noqa: E402
from vformatter.updates.mode import InstallMode  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DSN = "https://0123456789abcdef@glitchtip.invalid:9443/7"

# An installation in a user's profile, with a version installed by an update inside it.
USER_ROOT = Path(r"C:\Users\ivan.petrov\AppData\Local\Programs\V-Formatter")
ROOTS = {
    "<app>": USER_ROOT / "versions" / "v1.3.0",
    "<data>": USER_ROOT,
    "<temp>": Path(r"C:\Users\ivan.petrov\AppData\Local\Temp\VFormatter"),
}


class KeepTransport(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Any] = []

    def capture_envelope(self, envelope: Any) -> None:
        self.envelopes.append(envelope)

    @property
    def events(self) -> list[dict[str, Any]]:
        found = (envelope.get_event() for envelope in self.envelopes)
        return [event for event in found if event is not None]


@pytest.fixture
def transport() -> Any:
    keep = KeepTransport()
    yield keep
    # The SDK is global: the next test starts from a client that sends nothing.
    sentry_sdk.get_client().close(timeout=0)
    sentry_sdk.get_global_scope().clear()
    sentry_sdk.init(dsn=None, default_integrations=False, auto_enabling_integrations=False)


def make_reporting(tmp_path: Path, transport: Transport, **kwargs: Any) -> ErrorReporting:
    options: dict[str, Any] = {
        "release": "v-formatter@1.3.0",
        "environment": "production",
        "state_file": tmp_path / "db" / "reporting.json",
        "roots": {"<app>": REPO_ROOT, "<data>": tmp_path},
        "tags": {"install": "zip", "ui.language": "ru_RU"},
        "ignore_errors": app_module.OFFLINE_ERRORS,
        "transport": transport,
    }
    options.update(kwargs)
    return ErrorReporting(DSN, **options)


def exc_info_of(error: BaseException) -> tuple[type[BaseException], BaseException, Any]:
    try:
        raise error
    except BaseException as e:  # noqa: BLE001 - the test hands it over
        return type(e), e, e.__traceback__


# ----------------------------------------------------------------------------- scrubbing


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The application's own folders keep the place in the code.
        (
            str(ROOTS["<app>"] / "src" / "vformatter" / "core" / "meta.py"),
            r"<app>\src\vformatter\core\meta.py",
        ),
        (
            "c:/users/IVAN.PETROV/appdata/local/programs/v-formatter/logs/VFormatter.log",
            "<data>/logs/VFormatter.log",
        ),
        (
            r"'C:\\Users\\ivan.petrov\\AppData\\Local\\Programs\\V-Formatter\\db\\local.db'",
            r"'<data>\\db\\local.db'",
        ),
        (
            r"C:\Users\ivan.petrov\AppData\Local\Temp\VFormatter\run-12-ab\list.txt",
            r"<temp>\run-12-ab\list.txt",
        ),
        # Another folder that only starts like a known one.
        (r"C:\Users\ivan.petrov\AppData\Local\Programs\V-Formatter2\x.py", "<path>"),
        # The user's folders and files, with spaces and Cyrillic, as a whole.
        (
            "[WinError 2] Не найден файл: 'D:\\Видео\\Камера 1\\001.mp4'",
            "[WinError 2] Не найден файл: '<path>'",
        ),
        (
            "Concat failed: E:\\Записи\\Дача 2026\\cam 1.mp4 (code 1)\nnext line",
            "Concat failed: <path>\nnext line",
        ),
        (r"open \\nas\video\cam1\a.mp4", "open <path>"),
        (r"'\\\\nas\\video\\a.mp4'", "'<path>'"),
        # Not paths.
        ("https://api.github.com/repos/Foster-pkg/v-formatter", None),
        ("vformatter/core/meta.py", None),
        ("division by zero", None),
        (r"<app>\\src\\vformatter\\app.py", None),
    ],
)
def test_scrubber(text: str, expected: str | None) -> None:
    assert PathScrubber(ROOTS).text(text) == (text if expected is None else expected)


def test_scrub_event_drops_identity_and_frame_variables() -> None:
    event = {
        "server_name": "DESKTOP-IVAN",
        "user": {"ip_address": "{{auto}}"},
        "request": {"url": "file:///D:/x"},
        "breadcrumbs": {"values": [{"message": "Concat [Камера 1]"}]},
        "exception": {
            "values": [
                {
                    "type": "FileNotFoundError",
                    "value": "No such file: 'D:\\Личное\\a.mp4'",
                    "stacktrace": {
                        "frames": [
                            {
                                "abs_path": str(ROOTS["<app>"] / "src" / "vformatter" / "app.py"),
                                "vars": {"token": "ghp_secret"},
                            }
                        ]
                    },
                }
            ]
        },
        "tags": {"install": "zip"},
    }

    scrubbed = scrub_event(event, PathScrubber(ROOTS))

    assert not {"server_name", "user", "request", "breadcrumbs"} & scrubbed.keys()
    value = scrubbed["exception"]["values"][0]
    assert value["value"] == "No such file: '<path>'"
    assert value["stacktrace"]["frames"] == [{"abs_path": r"<app>\src\vformatter\app.py"}]
    assert scrubbed["tags"] == {"install": "zip"}


# ------------------------------------------------------------------------ on by default


def write_state(tmp_path: Path, text: str) -> None:
    state_file = tmp_path / "db" / "reporting.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(text, encoding="utf-8")


def test_reports_are_on_until_turned_off(tmp_path: Path, transport: KeepTransport) -> None:
    reporting = make_reporting(tmp_path, transport)

    assert reporting.enabled and not reporting.chosen
    assert reporting.start() is True
    assert reporting.capture_exception(exc_info_of(RuntimeError("boom"))) is not None
    assert len(transport.events) == 1
    # Nothing is written until the user chooses: the notice is still to be shown.
    assert not (tmp_path / "db" / "reporting.json").exists()


def test_nothing_is_sent_when_turned_off(tmp_path: Path, transport: KeepTransport) -> None:
    write_state(tmp_path, '{"enabled": false}')
    reporting = make_reporting(tmp_path, transport)

    assert not reporting.enabled and reporting.chosen
    assert reporting.start() is False
    assert reporting.capture_exception(exc_info_of(RuntimeError("boom"))) is None
    assert not reporting.active
    assert transport.envelopes == []


def test_choice_is_remembered_and_can_be_changed(tmp_path: Path, transport: KeepTransport) -> None:
    reporting = make_reporting(tmp_path, transport)
    reporting.start()
    reporting.set_enabled(False)

    state = json.loads((tmp_path / "db" / "reporting.json").read_text(encoding="utf-8"))
    assert state["enabled"] is False
    assert not make_reporting(tmp_path, transport).enabled
    assert reporting.capture_exception(exc_info_of(RuntimeError("one"))) is None
    # Turned off after the start: whatever reaches the SDK is dropped too.
    sentry_sdk.capture_message("not sent")
    assert transport.envelopes == []

    reporting.set_enabled(True)
    assert make_reporting(tmp_path, transport).enabled
    assert reporting.capture_exception(exc_info_of(ValueError("two"))) is not None
    assert len(transport.events) == 1


def test_unwritable_state_keeps_the_choice_for_this_run(
    tmp_path: Path, transport: KeepTransport
) -> None:
    # A file where the folder of the state should be: the choice cannot be saved.
    (tmp_path / "db").write_text("", encoding="utf-8")
    reporting = make_reporting(tmp_path, transport)
    reporting.start()

    reporting.set_enabled(False)

    assert not reporting.enabled
    assert reporting.capture_exception(exc_info_of(RuntimeError("not sent"))) is None
    assert transport.envelopes == []


def test_broken_state_file_means_off(tmp_path: Path, transport: KeepTransport) -> None:
    # It may have held a "no": sending on a guess would ignore it.
    write_state(tmp_path, "{not json")
    reporting = make_reporting(tmp_path, transport)

    assert not reporting.enabled
    assert reporting.start() is False


# ------------------------------------------------------------------ what leaves the computer


def fail_with_secret_local() -> None:
    # A frame variable that must not be sent; built at run time, so that the source lines
    # of the frame (which are sent: the application's own code) do not hold it.
    token = "_".join(["ghp", "secret", "value"])  # noqa: F841
    raise FileNotFoundError(2, "No such file", "D:\\Видео\\Камера 1\\001.mp4")


def test_unhandled_error_is_sent_without_user_data(
    tmp_path: Path, transport: KeepTransport
) -> None:
    reporting = make_reporting(tmp_path, transport)
    handler = app_module.start_reporting(reporting)
    try:
        try:
            fail_with_secret_local()
        except FileNotFoundError as e:
            # As core.errors.log_unhandled logs it; the message names the user's folder.
            logger.opt(exception=e).critical("Unhandled exception in [Камера 1]")
    finally:
        logger.remove(handler)

    [event] = transport.events
    [value] = event["exception"]["values"]
    assert value["type"] == "FileNotFoundError"
    assert value["value"] == "[Errno 2] No such file: '<path>'"
    assert value["mechanism"]["type"] == "excepthook"
    assert value["mechanism"]["handled"] is False
    assert event["level"] == "fatal"
    assert event["release"] == "v-formatter@1.3.0"
    assert event["environment"] == "production"
    assert event["tags"]["install"] == "zip"
    assert event["tags"]["logged_at"].startswith(
        f"{__name__}:test_unhandled_error_is_sent_without_user_data:"
    )
    assert "server_name" not in event and "user" not in event and "breadcrumbs" not in event
    # The command line (the argv integration of the SDK) may name the user's folders.
    assert "sys.argv" not in event.get("extra", {})

    frames = value["stacktrace"]["frames"]
    assert frames[-1]["function"] == "fail_with_secret_local"
    assert frames[-1]["abs_path"] == r"<app>\tests\test_reporting.py"
    assert "token = " in frames[-1]["context_line"] or "raise" in frames[-1]["context_line"]
    assert all("vars" not in frame for frame in frames)

    # The source lines go as they are: the application's own code (here: this test's).
    for frame in frames:
        for key in ("pre_context", "context_line", "post_context"):
            frame.pop(key, None)
    sent = json.dumps(event, ensure_ascii=False)
    home = str(Path.home())
    for private in (
        "ghp_secret_value",
        "Видео",
        "Камера",
        socket.gethostname(),
        home,
        home.replace("\\", "/"),
        home.replace("\\", "\\\\"),
    ):
        assert private.lower() not in sent.lower(), private


def test_each_error_once_and_at_most_a_limit_per_run(
    tmp_path: Path, transport: KeepTransport
) -> None:
    reporting = make_reporting(tmp_path, transport)
    reporting.start()

    error = exc_info_of(RuntimeError("same place"))
    assert reporting.capture_exception(error) is not None
    assert reporting.capture_exception(error) is None

    kinds = [type(f"Error{i}", (Exception,), {}) for i in range(MAX_EVENTS_PER_RUN + 5)]
    for kind in kinds:
        reporting.capture_exception(exc_info_of(kind("x")))

    assert len(transport.events) == MAX_EVENTS_PER_RUN


def test_offline_errors_and_plain_records_are_not_sent(
    tmp_path: Path, transport: KeepTransport
) -> None:
    reporting = make_reporting(tmp_path, transport)
    handler = app_module.start_reporting(reporting)
    try:
        logger.error("ffmpeg [error] Failed to parse header of NALU")  # no exception attached
        try:
            raise requests.ConnectionError("offline")
        except requests.ConnectionError:
            logger.exception("Prepare update failed")
        try:
            raise KeyError("bug")
        except KeyError:
            logger.warning("A warning with a traceback", exc_info=True)  # below ERROR
    finally:
        logger.remove(handler)

    assert transport.events == []


# ----------------------------------------------------------------------------- crash.log

FAULTHANDLER_REPORT = """Windows fatal exception: access violation

Current thread 0x00002a1c (most recent call first):
  File "{root}\\src\\vformatter\\ui\\main_window.py", line 212 in event
  File "D:\\Видео\\script.py", line 1 in <module>
"""


def test_crash_log_is_sent_once_and_its_growth_later(
    tmp_path: Path, transport: KeepTransport
) -> None:
    reporting = make_reporting(tmp_path, transport, roots={"<app>": tmp_path / "app"})
    crash_log = tmp_path / "logs" / "crash.log"
    crash_log.parent.mkdir()
    crash_log.write_text(FAULTHANDLER_REPORT.format(root=tmp_path / "app"), encoding="utf-8")

    reporting.start()
    reporting.set_enabled(False)
    assert reporting.report_crash_log(crash_log) is None  # off
    reporting.set_enabled(True)
    assert reporting.report_crash_log(crash_log) is not None
    assert reporting.report_crash_log(crash_log) is None  # nothing new

    with crash_log.open("a", encoding="utf-8") as f:
        f.write("Fatal Python error: Aborted\n")
    assert reporting.report_crash_log(crash_log) is not None

    crash_log.write_text("Fatal Python error: Segmentation fault\n", encoding="utf-8")
    assert reporting.report_crash_log(crash_log) is not None  # replaced: shorter, read anew

    first, grown, replaced = transport.events
    assert first["level"] == "fatal"
    assert "threads" not in first  # not the stack of the code that sends the report
    assert first["message"] == "Windows fatal exception: access violation"
    assert first["fingerprint"] == [
        "faulthandler",
        "Windows fatal exception: access violation",
        r'File "<app>\src\vformatter\ui\main_window.py", line 212 in event',
    ]
    assert r'"<path>", line 1' in first["extra"]["crash_log"]
    assert "Видео" not in first["extra"]["crash_log"]
    assert grown["extra"]["crash_log"] == "Fatal Python error: Aborted"
    assert replaced["message"] == "Fatal Python error: Segmentation fault"
    assert crash_log.read_text(encoding="utf-8")  # the user's file stays


def test_crash_summary_of_an_empty_report() -> None:
    assert crash_summary("") == ("Crash", "")


# ------------------------------------------------------------------------------ settings


def test_dsn_of_build_env_and_dot_env_over_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in list(os.environ):
        if name.lower().startswith("app.reporting__"):
            monkeypatch.delenv(name)
    build_env = tmp_path / "build.env"
    build_env.write_text(
        f"app.reporting__dsn={DSN}\napp.reporting__ca_certs=reporting-ca.pem\n", encoding="utf-8"
    )
    dot_env = tmp_path / ".env"

    built = Settings(_env_file=(build_env, dot_env)).reporting
    assert built.dsn_value == DSN
    assert built.enabled is True
    assert built.ca_certs == PACKAGE_DIR / "reporting-ca.pem"
    assert DSN not in repr(built)  # the key stays out of a logged repr

    dot_env.write_text("app.reporting__enabled=false\n", encoding="utf-8")
    assert Settings(_env_file=(build_env, dot_env)).reporting.enabled is False

    dot_env.write_text("app.reporting__dsn=\n", encoding="utf-8")
    assert Settings(_env_file=(build_env, dot_env)).reporting.dsn is None


def test_create_reporting_needs_a_dsn_and_no_veto(tmp_path: Path) -> None:
    def settings(**reporting: Any) -> Settings:
        return Settings(
            _env_file=None,
            reporting=ReportingSettings(state_file=tmp_path / "reporting.json", **reporting),
        )

    assert app_module.create_reporting(settings(), InstallMode.development, "ru_RU") is None
    assert (
        app_module.create_reporting(settings(dsn=DSN, enabled=False), InstallMode.packaged, "ru_RU")
        is None
    )

    reporting = app_module.create_reporting(settings(dsn=DSN), InstallMode.development, "ru_RU")
    assert isinstance(reporting, ErrorReporting)
    assert reporting.enabled and not reporting.chosen
    assert reporting._release.startswith("v-formatter@")
    assert reporting._environment == "development"
    assert reporting._tags == {"install": "development", "ui.language": "ru_RU"}


def test_install_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    msi_root = tmp_path / "Programs" / "V-Formatter"

    assert app_module.install_kind(InstallMode.development, msi_root) == "development"
    assert app_module.install_kind(InstallMode.packaged, msi_root) == "msi"
    assert app_module.install_kind(InstallMode.packaged, tmp_path / "V-Formatter") == "zip"


# -------------------------------------------------------------------------------- window


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


APP_INFO = AppInfoModel(
    name="VFormatter",
    orign_url="https://example.invalid/repo",
    feedback_url="https://example.invalid/issues",
)


def test_feedback_menu_switches_reports(
    qapp: QApplication, tmp_path: Path, transport: KeepTransport
) -> None:
    i18n = I18n(Lang.ru_RU, PACKAGE_DIR / "locales")
    reporting = make_reporting(tmp_path, transport)
    widget = RepoOriginWidget(APP_INFO, i18n, reporting=reporting)

    menu = widget.feedback_menu()
    page, _, switch = menu.actions()
    assert page.text() == i18n.t("origin.feedback_page")
    assert switch.text() == i18n.t("origin.reporting")
    assert switch.isCheckable() and switch.isChecked()  # on by default

    switch.trigger()
    assert not reporting.enabled and reporting.chosen
    assert not widget.feedback_menu().actions()[2].isChecked()

    switch.trigger()
    assert reporting.enabled


def test_feedback_without_reports_opens_the_page(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(repo_origin_widget.webbrowser, "open", opened.append)
    widget = RepoOriginWidget(APP_INFO, I18n(Lang.ru_RU, PACKAGE_DIR / "locales"))

    assert widget.feedback_btn is not None
    widget.feedback_btn.click()
    assert opened == [APP_INFO.feedback_url]


@pytest.mark.parametrize(
    ("button", "expected"),
    [(None, True), ("reporting.notice.ok", True), ("reporting.notice.dont_send", False)],
)
def test_reporting_notice_keeps_reports_unless_turned_off(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, button: str | None, expected: bool
) -> None:
    i18n = I18n(Lang.ru_RU, PACKAGE_DIR / "locales")

    def exec_(box: QMessageBox) -> int:
        # Enter and Escape both keep reports on: a notice, not a question.
        assert box.defaultButton() is box.escapeButton()
        assert box.defaultButton().text() == i18n.t("reporting.notice.ok")
        if button is not None:  # None: the box is closed
            next(b for b in box.buttons() if b.text() == i18n.t(button)).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    assert ui_reporting.show_reporting_notice(None, i18n) is expected


@pytest.mark.parametrize("keep", [True, False])
def test_settle_reporting_tells_once_before_the_crash_report(
    qapp: QApplication,
    tmp_path: Path,
    transport: KeepTransport,
    monkeypatch: pytest.MonkeyPatch,
    keep: bool,
) -> None:
    shown: list[bool] = []
    monkeypatch.setattr(
        ui_reporting, "show_reporting_notice", lambda parent, i18n: shown.append(keep) or keep
    )
    crash_log = tmp_path / "crash.log"
    crash_log.write_text("Fatal Python error: Aborted\n", encoding="utf-8")
    reporting = make_reporting(tmp_path, transport)
    reporting.start()  # as at the start of the application: on by default
    i18n = I18n(Lang.ru_RU, PACKAGE_DIR / "locales")

    ui_reporting.settle_reporting(None, i18n, reporting, crash_log)
    ui_reporting.settle_reporting(None, i18n, reporting, crash_log)

    assert shown == [keep]
    assert reporting.enabled is keep and reporting.chosen
    # Turned off in the notice: the crash of the previous run is not sent either.
    assert len(transport.events) == (1 if keep else 0)


def test_report_texts_in_both_catalogs() -> None:
    for catalog in ("ru_RU.json", "en_US.json"):
        data = json.loads((PACKAGE_DIR / "locales" / catalog).read_text(encoding="utf-8"))
        assert {"feedback_page", "reporting", "reporting_tooltip"} <= data["origin"].keys()
        notice = data["reporting"]["notice"]
        assert notice.keys() == {"title", "text", "details", "ok", "dont_send"}, catalog


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths")
def test_real_app_dir_is_a_placeholder() -> None:
    scrubber = PathScrubber({"<app>": app_module.APP_DIR})
    assert scrubber.text(str(app_module.APP_DIR / "src")) == r"<app>\src"
