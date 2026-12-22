"""The release ZIP: no Git LFS pointers, the runtime's sys.path, the launch contract."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from vformatter.updates.mode import APP_MODULE, EXECUTABLE_NAME, PACKAGE_ROOT_NAME

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))  # build_app_zip imports build_launcher
spec = importlib.util.spec_from_file_location(
    "build_app_zip", REPO_ROOT / "scripts" / "build_app_zip.py"
)
build_app_zip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_app_zip)


def test_find_lfs_pointers(tmp_path: Path) -> None:
    pointer = tmp_path / "ffmpeg.exe"
    pointer.write_bytes(
        b"version https://git-lfs.github.com/spec/v1\n"
        b"oid sha256:" + b"0" * 64 + b"\nsize 199000000\n"
    )
    small_text = tmp_path / "notes.txt"
    small_text.write_text("hello", encoding="utf-8")
    big = tmp_path / "big.bin"
    big.write_bytes(b"version https://git-lfs.github.com/spec/" + b"x" * 4096)

    assert build_app_zip.find_lfs_pointers([pointer, small_text, big]) == [pointer]


def test_write_pth_puts_the_package_on_sys_path(tmp_path: Path) -> None:
    tag = build_app_zip.PYTHON_TAG
    (tmp_path / f"python{tag}._pth").write_text(
        f"python{tag}.zip\n.\n#import site\n", encoding="ascii"
    )

    pth = build_app_zip.write_pth(tmp_path)

    lines = pth.read_bytes().decode("ascii").split("\r\n")
    assert lines[:-1] == list(build_app_zip.PTH_LINES)
    # python/ sits next to src/ in a version folder; site-packages needs "import site".
    assert r"..\src" in lines and r"Lib\site-packages" in lines and "import site" in lines


def test_layout_matches_the_launch_contract() -> None:
    assert build_app_zip.EXECUTABLE_NAME == EXECUTABLE_NAME
    assert build_app_zip.PACKAGE_ROOT_NAME == PACKAGE_ROOT_NAME
    assert build_app_zip.APP_MODULE == APP_MODULE


def test_drop_install_notes(tmp_path: Path) -> None:
    dist_info = tmp_path / "v_formatter-1.3.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text("Version: 1.3.0\n", encoding="utf-8")
    (dist_info / "direct_url.json").write_text('{"url": "file:///D:/build"}', encoding="utf-8")
    (dist_info / "RECORD").write_text(
        "vformatter/app.py,sha256=x,1\n"
        "v_formatter-1.3.0.dist-info/METADATA,sha256=y,2\n"
        "v_formatter-1.3.0.dist-info/direct_url.json,sha256=z,3\n"
        "v_formatter-1.3.0.dist-info/RECORD,,\n",
        encoding="utf-8",
    )

    build_app_zip.drop_install_notes(dist_info)

    assert sorted(p.name for p in dist_info.iterdir()) == ["METADATA", "RECORD"]
    assert "direct_url" not in (dist_info / "RECORD").read_text(encoding="utf-8")
    assert "METADATA" in (dist_info / "RECORD").read_text(encoding="utf-8")


def test_same_release() -> None:
    # The metadata of a wheel built for 1.3.1-rc1 says 1.3.1-rc1, its file name 1.3.1rc1.
    assert build_app_zip.same_release("v1.3.1-rc1", "1.3.1-rc1")
    assert build_app_zip.same_release("v1.3.1rc1", "1.3.1-rc1")
    assert build_app_zip.same_release("v1.3.0", "1.3.0")
    assert not build_app_zip.same_release("v1.3.0", "1.3.1")
    assert not build_app_zip.same_release("None", "1.3.0")


def test_prune_pyside6_keeps_what_the_window_needs(tmp_path: Path) -> None:
    pyside = tmp_path / "PySide6"
    kept = [
        "__init__.py",
        "QtWidgets.pyd",
        "Qt6Core.dll",
        "msvcp140.dll",
        "support/deprecated.py",
        "plugins/platforms/qwindows.dll",
        "plugins/styles/qmodernwindowsstyle.dll",
    ]
    removed = [
        "QtQml.pyd",
        "QtWidgets.pyi",
        "Qt6Quick.dll",
        "designer.exe",
        "opengl32sw.dll",
        "__pycache__/__init__.cpython-314.pyc",
        "qml/QtQuick/qmldir",
        "translations/qtbase_ru.qm",
        "plugins/imageformats/qsvg.dll",
        "plugins/platforms/qdirect2d.dll",
    ]
    for name in kept + removed:
        (pyside / name).parent.mkdir(parents=True, exist_ok=True)
        (pyside / name).write_bytes(b"x" * 10)

    assert build_app_zip.prune_pyside6(pyside) == 10 * len(removed)

    left = sorted(p.relative_to(pyside).as_posix() for p in pyside.rglob("*") if p.is_file())
    assert left == sorted(kept)
    assert not (pyside / "qml").exists() and not (pyside / "translations").exists()


def test_every_qt_module_the_code_imports_is_kept() -> None:
    """A new ``from PySide6.QtX import ...`` needs QtX.pyd (and its Qt6X.dll) in PYSIDE_KEEP."""
    imported = set()
    for source in (REPO_ROOT / "src" / "vformatter").rglob("*.py"):
        imported |= set(re.findall(r"\bPySide6\.(Qt\w+)", source.read_text(encoding="utf-8")))

    assert imported, "no Qt imports found"
    for module in imported:
        assert f"{module}.pyd" in build_app_zip.PYSIDE_KEEP, module
        assert f"Qt6{module.removeprefix('Qt')}.dll" in build_app_zip.PYSIDE_KEEP, module


def make_guide_source(root: Path) -> Path:
    (root / "ru_RU").mkdir(parents=True)
    (root / "ru_RU" / "index.md").write_text("# Руководство\n", encoding="utf-8")
    (root / "ru_RU" / "joining.md").write_text("# Склейка\n", encoding="utf-8")
    return root


def test_check_guide_wants_the_whole_guide_in_the_package(tmp_path: Path) -> None:
    source = make_guide_source(tmp_path / "docs-guide")
    stage = tmp_path / "app"
    packaged = stage / PACKAGE_ROOT_NAME / APP_MODULE / "guide"

    with pytest.raises(SystemExit, match="user guide"):
        build_app_zip.check_guide(stage, source)

    make_guide_source(packaged)
    build_app_zip.check_guide(stage, source)

    (packaged / "ru_RU" / "joining.md").unlink()
    with pytest.raises(SystemExit, match="joining.md"):
        build_app_zip.check_guide(stage, source)


def test_guide_source_is_docs_guide() -> None:
    assert build_app_zip.GUIDE_SOURCE == REPO_ROOT / "docs" / "guide"
    assert (build_app_zip.GUIDE_SOURCE / "ru_RU" / "index.md").is_file()


# Error reports: the DSN of CI's secret goes into the package, nowhere else.
REPORTING_DSN = "https://0123456789abcdef@glitchtip.example.invalid:9443/7"
REPORTING_CA = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"


def staged_package(tmp_path: Path) -> Path:
    package = tmp_path / PACKAGE_ROOT_NAME / APP_MODULE
    package.mkdir(parents=True)
    return package


def test_build_env_carries_the_dsn_and_ca(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package = staged_package(tmp_path)
    environ = {"VFORMATTER_REPORTING_DSN": REPORTING_DSN, "VFORMATTER_REPORTING_CA": REPORTING_CA}

    assert build_app_zip.write_build_env(tmp_path, environ) is True

    lines = (package / "build.env").read_text(encoding="utf-8").splitlines()
    assert lines == [
        f"app.reporting__dsn={REPORTING_DSN}",
        "app.reporting__ca_certs=reporting-ca.pem",
    ]
    assert (package / "reporting-ca.pem").read_text(encoding="ascii").strip() == REPORTING_CA
    assert "0123456789abcdef" not in capsys.readouterr().out


def test_build_without_dsn_has_no_build_env(tmp_path: Path) -> None:
    package = staged_package(tmp_path)

    assert build_app_zip.write_build_env(tmp_path, {}) is False
    assert sorted(package.iterdir()) == []


@pytest.mark.parametrize(
    "environ",
    [
        {"VFORMATTER_REPORTING_DSN": "http://key@glitchtip.example.invalid/7"},  # no TLS
        {"VFORMATTER_REPORTING_DSN": "https://glitchtip.example.invalid/7"},  # no key
        {"VFORMATTER_REPORTING_DSN": REPORTING_DSN, "VFORMATTER_REPORTING_CA": "not a PEM"},
        {"VFORMATTER_REPORTING_CA": REPORTING_CA},  # a CA without a DSN
    ],
)
def test_build_env_refuses_a_wrong_secret(tmp_path: Path, environ: dict[str, str]) -> None:
    staged_package(tmp_path)

    with pytest.raises(SystemExit):
        build_app_zip.write_build_env(tmp_path, environ)


def test_build_env_is_where_the_settings_read_it() -> None:
    from vformatter.core.settings import BUILD_ENV_FILE, PACKAGE_DIR

    assert BUILD_ENV_FILE == PACKAGE_DIR / build_app_zip.BUILD_ENV_NAME
    assert PACKAGE_DIR.name == APP_MODULE and PACKAGE_DIR.parent.name == PACKAGE_ROOT_NAME


def test_wheel_never_takes_build_env() -> None:
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    wheel = re.search(r"\[tool\.hatch\.build\.targets\.wheel\](.*?)\n\[", pyproject, re.S)
    assert wheel is not None
    assert '"src/vformatter/build.env"' in wheel.group(1)
