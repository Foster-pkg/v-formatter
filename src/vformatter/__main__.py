"""``python -m vformatter``, which is also what ``VFormatter.exe`` runs.

In the root of a release installation it first hands over to the active version
(``updates.mode.start_active_version``): only the standard library is loaded for that.
"""

import sys
from pathlib import Path

from vformatter.updates.mode import start_active_version

# The version folder: <app>/src/vformatter/__main__.py.
APP_DIR = Path(__file__).resolve().parents[2]

if __name__ == "__main__":
    if start_active_version(APP_DIR, sys.argv[1:]):
        raise SystemExit(0)

    from vformatter.app import main

    raise SystemExit(main())
