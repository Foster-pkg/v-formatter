"""Error reports to GlitchTip (the Sentry protocol), on unless the user turns them off.

Free of Qt and of the database: the window tells the user (``ui.reporting``), the application
wires it up (``app.py``). What is sent and why: ``docs/ERROR_REPORTING.md``.
"""

from vformatter.reporting.client import ErrorReporting
from vformatter.reporting.scrub import PathScrubber, scrub_event

__all__ = ["ErrorReporting", "PathScrubber", "scrub_event"]
