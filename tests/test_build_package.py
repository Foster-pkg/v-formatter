"""The wheel and the sdist of a release build carry the version of its tag."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "build_package", REPO_ROOT / "scripts" / "build_package.py"
)
build_package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_package)

PRETEND = build_package.PRETEND_VERSION_VAR


def test_build_env_sets_given_version() -> None:
    env = build_package.build_env("1.2.2", {"PATH": "x"})

    assert env == {"PATH": "x", PRETEND: "1.2.2"}


def test_build_env_without_version_asks_git() -> None:
    # A leftover override in the shell must not label a build with someone else's version.
    env = build_package.build_env(None, {"PATH": "x", PRETEND: "9.9.9"})

    assert env == {"PATH": "x"}


@pytest.mark.parametrize(
    "version, names",
    [
        ("1.2.2", ["v_formatter-1.2.2.tar.gz", "v_formatter-1.2.2-py3-none-any.whl"]),
        ("1.3.0-rc1", ["v_formatter-1.3.0rc1.tar.gz", "v_formatter-1.3.0rc1-py3-none-any.whl"]),
    ],
)
def test_check_built_accepts_files_of_the_version(
    tmp_path: Path, version: str, names: list[str]
) -> None:
    for name in names:
        (tmp_path / name).touch()

    build_package.check_built(version, tmp_path)


def test_check_built_rejects_other_version(tmp_path: Path) -> None:
    (tmp_path / "v_formatter-1.2.2.dev53+g2f73934e.tar.gz").touch()
    (tmp_path / "v_formatter-1.2.2.dev53+g2f73934e-py3-none-any.whl").touch()

    with pytest.raises(SystemExit, match="1.2.2"):
        build_package.check_built("1.2.2", tmp_path)
