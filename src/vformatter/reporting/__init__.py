"""Error reports to GlitchTip (the Sentry protocol), only with the user's consent.

Free of Qt and of the database: the window asks the user (``ui.reporting``), the application
wires it up (``app.py``). What is sent and why: ``docs/ERROR_REPORTING.md``.
"""

from vformatter.reporting.client import ErrorReporting
from vformatter.reporting.scrub import PathScrubber, scrub_event

__all__ = ["ErrorReporting", "PathScrubber", "scrub_event"]
