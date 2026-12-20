"""Build the wheel and the sdist, optionally with a given version.

Usage:
    python scripts/build_package.py [--version X.Y.Z]

The version comes from git (hatch-vcs, ``pyproject.toml``): ``X.Y.Z`` on a commit tagged
``vX.Y.Z``, a dev version such as ``1.2.2.dev53+g2f73934e`` past it. ``--version`` sets it
explicitly (CI passes the pushed tag without the ``v``) and the build then fails unless
the wheel and the sdist come out with that version.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from packaging.version import InvalidVersion, Version

REPO_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = REPO_ROOT / "dist"
# Project name as it appears in the wheel and sdist file names.
DIST_NAME = "v_formatter"
# setuptools-scm (under hatch-vcs) takes this version instead of asking git.
PRETEND_VERSION_VAR = "SETUPTOOLS_SCM_PRETEND_VERSION"


def build_env(version: str | None, base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment of ``python -m build``: ``version`` overrides the one from git."""
    env = dict(os.environ if base is None else base)
    env.pop(PRETEND_VERSION_VAR, None)
    if version:
        env[PRETEND_VERSION_VAR] = version
    return env


def check_built(version: str, dist_dir: Path = DIST_DIR) -> None:
    """Fail unless ``dist_dir`` holds the wheel and the sdist of ``version``.

    File names carry the normalized version (``1.3.0-rc1`` -> ``1.3.0rc1``).
    """
    normalized = str(Version(version))
    patterns = (f"{DIST_NAME}-{normalized}.tar.gz", f"{DIST_NAME}-{normalized}-*.whl")
    missing = [pattern for pattern in patterns if not any(dist_dir.glob(pattern))]
    if missing:
        raise SystemExit(
            f"Version {version} did not reach the build: no {', '.join(missing)} in {dist_dir}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", help="version without the leading 'v'")
    args = parser.parse_args()

    if args.version:
        try:
            Version(args.version)
        except InvalidVersion:
            raise SystemExit(f"Not a version: {args.version!r}") from None
        print(f"Building version {args.version}")

    build = subprocess.run(
        [sys.executable, "-m", "build"], cwd=REPO_ROOT, env=build_env(args.version)
    )
    if build.returncode != 0:
        return build.returncode

    if args.version:
        check_built(args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
