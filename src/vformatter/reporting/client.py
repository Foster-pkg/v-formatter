"""Errors of the application to GlitchTip, unless the user turned them off.

GlitchTip takes the Sentry protocol, so the client is ``sentry-sdk``. Reports are on until
the user turns them off (``set_enabled``): the window tells about them once at the first start
and keeps a switch in the feedback menu. The SDK starts only while they are on, and nothing
captures on its own:

- **errors** — a loguru sink (``log_sink``): a record of ERROR or above with an exception
  attached becomes an event. That covers the hooks of ``core.errors`` (unhandled exceptions
  of Qt slots, QThread and threads, logged as CRITICAL) and every ``logger.exception`` of a
  catch-all. The SDK hooks nothing itself: no ``sys.excepthook``, threads or logging
  integrations, no breadcrumbs;
- **crashes** of Python or Qt — ``report_crash_log``: what faulthandler wrote into
  ``crash.log`` since the last report, sent at the next start.

What leaves the computer: the exception (type, message, the stack with the source lines of
the code), where it was logged, the release, the environment and the tags given here. The
log text, stack frame variables, the user and the computer name do not; every string goes
through ``scrub.PathScrubber``. One run sends each kind of error once, at most
``MAX_EVENTS_PER_RUN`` events.
"""

from __future__ import annotations

import threading
import traceback
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any

from loguru import logger

from vformatter.reporting.scrub import PathScrubber, scrub_event
from vformatter.reporting.state import ReportingState, load_state, save_state

if TYPE_CHECKING:
    from loguru import Message
    from sentry_sdk.transport import Transport

type ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]

# A timer that fails every 100 ms must not flood the project and the user's network.
MAX_EVENTS_PER_RUN = 20
# The exit waits for unsent events only while some are left, and not longer than this.
SHUTDOWN_TIMEOUT = 2.0
# The start of a crash log: faulthandler writes the thread that crashed first.
CRASH_LOG_LIMIT = 16 * 1024
# loguru: CRITICAL is what core.errors logs for an unhandled exception.
CRITICAL_LEVEL = 50

_CRASH_FRAME_PREFIX = "File "


def _quiet_shutdown(pending: int, timeout: float) -> None:
    """The SDK prints "Sentry is attempting to send…" to stderr by default."""


def error_key(exc_info: ExcInfo) -> tuple[str, str, int]:
    """One kind of error: its type and the line it was raised at."""
    exc_type, _, tb = exc_info
    name = f"{exc_type.__module__}.{exc_type.__qualname__}"
    frames = traceback.extract_tb(tb) if tb is not None else []
    if not frames:
        return name, "", 0
    return name, Path(frames[-1].filename).name, frames[-1].lineno or 0


def crash_summary(text: str) -> tuple[str, str]:
    """The first line of a faulthandler report and the first frame of the crashed thread."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    header = lines[0] if lines else "Crash"
    frame = next((line for line in lines if line.startswith(_CRASH_FRAME_PREFIX)), "")
    return header, frame


class ErrorReporting:
    """The client of one run. Thread-safe: the log sink is called from any thread."""

    def __init__(
        self,
        dsn: str,
        *,
        release: str,
        environment: str,
        state_file: Path,
        roots: Mapping[str, Path],
        tags: Mapping[str, str] | None = None,
        contexts: Mapping[str, Mapping[str, Any]] | None = None,
        ca_certs: Path | None = None,
        ignore_errors: Iterable[type[BaseException]] = (),
        transport: Transport | None = None,
    ) -> None:
        self._dsn = dsn
        self._release = release
        self._environment = environment
        self._state_file = state_file
        self._scrubber = PathScrubber(roots)
        self._tags = dict(tags or {})
        self._contexts = {name: dict(value) for name, value in (contexts or {}).items()}
        self._ca_certs = ca_certs
        self._ignore_errors = tuple(ignore_errors)
        self._transport = transport

        self._lock = threading.Lock()
        self._state: ReportingState = load_state(state_file)
        self._started = False
        self._seen: set[tuple[str, str, int]] = set()
        self._sent = 0

    @property
    def enabled(self) -> bool:
        """On unless the user turned reports off."""
        return self._state.enabled is not False

    @property
    def chosen(self) -> bool:
        """The user has seen the notice or used the switch; until then the window tells once."""
        return self._state.enabled is not None

    @property
    def active(self) -> bool:
        return self._started and self.enabled

    def set_enabled(self, enabled: bool) -> None:
        """Remember the choice; on starts the client, off stops sending at once."""
        with self._lock:
            self._state.enabled = enabled
            self._save_state()
        logger.info("Error reports: {}", "on" if enabled else "off")
        if enabled:
            self.start()

    def start(self) -> bool:
        """Start the SDK unless reports are off; only once. Sends nothing by itself."""
        if not self.enabled:
            return False
        with self._lock:
            if not self._started:
                self._init_sdk()
                self._started = True
        return True

    def _init_sdk(self) -> None:
        # Imported here: reports off, no SDK in the process.
        import sentry_sdk
        from sentry_sdk.integrations.atexit import AtexitIntegration
        from sentry_sdk.integrations.dedupe import DedupeIntegration
        from sentry_sdk.integrations.modules import ModulesIntegration

        sentry_sdk.init(
            dsn=self._dsn,
            release=self._release,
            environment=self._environment,
            # Only what this class captures (module docstring).
            default_integrations=False,
            auto_enabling_integrations=False,
            integrations=[
                DedupeIntegration(),
                ModulesIntegration(),
                AtexitIntegration(callback=_quiet_shutdown),
            ],
            # sentry-sdk 3 collects the user and frame variables unless told not to.
            data_collection={
                "user_info": False,
                "stack_frame_variables": False,
                "http_bodies": [],
            },
            # On by default in sentry-sdk 3: a crash report would carry the stack of the code
            # that sends it, as if the crash were there.
            attach_stacktrace=False,
            max_breadcrumbs=0,
            before_breadcrumb=lambda crumb, hint: None,
            before_send=self._before_send,
            # The SDK would put the computer name in otherwise; before_send drops the key.
            server_name="",
            in_app_include=["vformatter"],
            # GlitchTip keeps no sessions.
            auto_session_tracking=False,
            send_client_reports=False,
            ca_certs=str(self._ca_certs) if self._ca_certs else None,
            shutdown_timeout=SHUTDOWN_TIMEOUT,
            transport=self._transport,
        )
        scope = sentry_sdk.get_global_scope()
        for name, value in self._tags.items():
            scope.set_tag(name, value)
        for name, value in self._contexts.items():
            scope.set_context(name, value)

    def _save_state(self) -> None:
        """Under the lock. A folder without write access keeps the answer for this run only."""
        try:
            save_state(self._state_file, self._state)
        except OSError as e:
            logger.warning("Cannot save {}: {}", self._state_file.name, e)

    def _before_send(self, event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        return scrub_event(event, self._scrubber)

    def _admit(self, key: tuple[str, str, int]) -> bool:
        with self._lock:
            if key in self._seen or self._sent >= MAX_EVENTS_PER_RUN:
                return False
            self._seen.add(key)
            self._sent += 1
            return True

    def capture_exception(
        self,
        exc_info: ExcInfo,
        *,
        handled: bool = True,
        tags: Mapping[str, str] | None = None,
    ) -> str | None:
        """Send the exception; the event id, or None if it was not sent."""
        if not self.active or issubclass(exc_info[0], self._ignore_errors):
            return None
        if not self._admit(error_key(exc_info)):
            return None

        import sentry_sdk
        from sentry_sdk.utils import event_from_exception

        event, hint = event_from_exception(
            exc_info,
            mechanism={"type": "logging" if handled else "excepthook", "handled": handled},
        )
        if not handled:
            event["level"] = "fatal"
        return sentry_sdk.capture_event(event, hint=hint, tags=dict(tags or {}))

    def log_sink(self, message: Message) -> None:
        """loguru sink: an ERROR or CRITICAL record with an exception becomes an event.

        The text of the record stays out: it names the user's folders and files. Where it was
        logged goes as tags.
        """
        record = message.record
        exception = record["exception"]
        name = record["name"] or ""
        if exception is None or exception.type is None or exception.value is None:
            return
        if name.startswith("sentry_sdk"):
            return

        self.capture_exception(
            (exception.type, exception.value, exception.traceback),
            handled=record["level"].no < CRITICAL_LEVEL,
            tags={
                "logger": name,
                "logged_at": f"{name}:{record['function']}:{record['line']}",
                "thread": record["thread"].name or "",
            },
        )

    def report_crash_log(self, path: Path) -> str | None:
        """Send what faulthandler wrote into ``path`` since the last report.

        The file stays as it is for the user to read; ``db/reporting.json`` remembers how much
        of it was sent. A file shorter than that was emptied or replaced: it is read anew.
        """
        if not self.active:
            return None
        try:
            size = path.stat().st_size
        except OSError:
            return None

        with self._lock:
            start = self._state.crash_log_reported
            if size < start:
                start = 0
            if size == start:
                return None
            try:
                with path.open("rb") as crash_log:
                    crash_log.seek(start)
                    data = crash_log.read(min(size - start, CRASH_LOG_LIMIT))
            except OSError as e:
                logger.warning("Cannot read {}: {}", path.name, e)
                return None
            # Marked before sending: there is no retry, an unsent report is not sent twice.
            self._state.crash_log_reported = size
            self._save_state()

        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            return None

        import sentry_sdk

        header, frame = crash_summary(text)
        event: dict[str, Any] = {
            "level": "fatal",
            "logger": "faulthandler",
            "message": header,
            "extra": {"crash_log": text},
            # One issue per kind of crash and place, not one for all of them.
            "fingerprint": ["faulthandler", header, frame],
        }
        return sentry_sdk.capture_event(event, tags={"crash": "previous run"})
