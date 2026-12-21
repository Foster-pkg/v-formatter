"""Updates: install layout, ReleaseUpdater, DevelopmentUpdater (no network)."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from vformatter.ui.widgets.version_widget import is_up_to_date
from vformatter.updates.mode import (
    CURRENT_POINTER_NAME,
    PENDING_POINTER_NAME,
    InstallMode,
    active_version_dir,
    detect_install_mode,
    find_install_root,
    launch_command,
    read_package_version,
    read_version,
    start_active_version,
)
from vformatter.updates.release_updater import (
    DevelopmentUpdater,
    ReleaseUpdater,
    ReleaseUpdaterError,
    parse_checksums,
    same_version,
)
from vformatter.workers.prepare_update_worker import PrepareUpdateWorker

TAG = "v1.3.0"
ARCHIVE = "vformatter-1.3.0.zip"


# --------------------------------------------------------------------- #
# install layout                                                        #
# --------------------------------------------------------------------- #


def write_dist_info(app_dir: Path, version: str) -> None:
    """The metadata pip writes next to the package when it installs the wheel."""
    dist_info = app_dir / "src" / f"v_formatter-{version}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: v-formatter\nVersion: {version}\n", encoding="utf-8"
    )


def make_app(app_dir: Path, version: str | None = "1.2.2", runtime: bool = True) -> Path:
    """Minimal version folder (build_app_zip.py layout): the runtime stub, the package
    installed from its wheel. Without the runtime it is a checkout."""
    package = app_dir / "src" / "vformatter"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__main__.py").write_text("# stub\n", encoding="utf-8")
    if runtime:
        python = app_dir / "python"
        python.mkdir(parents=True, exist_ok=True)
        (python / "pythonw.exe").write_bytes(b"MZ")
        (python / "python.exe").write_bytes(b"MZ")
    if version is not None:
        write_dist_info(app_dir, version)
    return app_dir


def make_root(tmp_path: Path) -> Path:
    """The release ZIP unpacked: the root is a version folder."""
    return make_app(tmp_path / "root")


def test_detect_mode_packaged(tmp_path: Path) -> None:
    assert detect_install_mode(make_app(tmp_path / "zip")) == InstallMode.packaged
    # The executable alone is enough: it is what the launch contract starts first.
    (tmp_path / "exe" / "VFormatter.exe").parent.mkdir()
    (tmp_path / "exe" / "VFormatter.exe").write_bytes(b"MZ")
    assert detect_install_mode(tmp_path / "exe") == InstallMode.packaged


def test_detect_mode_development(tmp_path: Path) -> None:
    assert detect_install_mode(tmp_path) == InstallMode.development
    checkout = make_app(tmp_path / "checkout", runtime=False)
    (checkout / ".git").mkdir()
    assert detect_install_mode(checkout) == InstallMode.development


def test_read_package_version() -> None:
    # uv sync installs the checkout: its version comes from git (hatch-vcs).
    version = read_package_version()
    assert version is not None and version.startswith("v")


def test_install_root(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    version_dir = install_version(root, TAG)

    assert find_install_root(root) == root
    assert find_install_root(version_dir) == root
    # A "versions" folder whose parent is not a version folder is not an installation.
    stray = make_app(tmp_path / "other" / "versions" / TAG)
    assert find_install_root(stray) == stray


def test_read_version(tmp_path: Path) -> None:
    assert read_version(tmp_path) is None
    assert read_version(make_app(tmp_path / "a", version="1.3.0")) == "v1.3.0"
    # A pre-release as the build was given it (hatchling) or normalized: as written.
    assert read_version(make_app(tmp_path / "b", version="1.3.1-rc1")) == "v1.3.1-rc1"
    assert read_version(make_app(tmp_path / "c", version="1.3.1rc1")) == "v1.3.1rc1"


def test_same_version() -> None:
    assert same_version("v1.3.0", "v1.3.0")
    assert same_version("v1.3.1-rc1", "v1.3.1rc1")
    assert same_version("1.3.0", "v1.3.0")
    assert not same_version("v1.3.0", "v1.3.1")
    assert not same_version(None, "v1.3.0")
    assert not same_version("unknown", "v1.3.0")


def test_launch_command(tmp_path: Path) -> None:
    assert launch_command(tmp_path) is None

    runtime = tmp_path / "python"
    runtime.mkdir()
    (runtime / "pythonw.exe").write_bytes(b"MZ")
    assert launch_command(tmp_path) == [str(runtime / "pythonw.exe"), "-m", "vformatter"]

    # A version that ships its own executable starts with it (launch contract).
    (tmp_path / "VFormatter.exe").write_bytes(b"MZ")
    assert launch_command(tmp_path) == [str(tmp_path / "VFormatter.exe")]


# --------------------------------------------------------------------- #
# the root of an installation: which version starts                     #
# --------------------------------------------------------------------- #


def test_active_version_outside_the_root(tmp_path: Path) -> None:
    checkout = make_app(tmp_path / "checkout", runtime=False)  # development
    (checkout / CURRENT_POINTER_NAME).write_text("versions\\v9.9.9", encoding="utf-8")
    assert active_version_dir(checkout) == checkout

    root = make_root(tmp_path)
    version_dir = install_version(root, TAG)
    newer = install_version(root, "v1.3.1")
    (root / CURRENT_POINTER_NAME).write_text("versions\\v1.3.1", encoding="utf-8")
    # A version under versions/ runs itself, whatever current says.
    assert active_version_dir(version_dir) == version_dir
    assert active_version_dir(newer) == newer


def test_active_version_follows_current(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    assert active_version_dir(root) == root  # no pointer: the version of the ZIP

    install_version(root, TAG)
    (root / CURRENT_POINTER_NAME).write_text(f"versions\\{TAG}\n", encoding="utf-8")
    assert active_version_dir(root) == root / "versions" / TAG

    # The root itself, an empty pointer, a folder with nothing to start: the root.
    for value in (".", "", "versions\\v9.9.9"):
        (root / CURRENT_POINTER_NAME).write_text(value, encoding="utf-8")
        assert active_version_dir(root) == root


def test_active_version_rolls_back_an_unconfirmed_update(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    install_version(root, TAG)
    install_version(root, "v1.3.1")
    (root / CURRENT_POINTER_NAME).write_text("versions\\v1.3.1", encoding="utf-8")
    (root / PENDING_POINTER_NAME).write_text(f"versions\\{TAG}", encoding="utf-8")

    assert active_version_dir(root) == root / "versions" / TAG
    assert read(root / CURRENT_POINTER_NAME) == f"versions\\{TAG}"
    assert not (root / PENDING_POINTER_NAME).exists()


@patch("vformatter.updates.mode.Popen")
def test_root_hands_over_to_the_active_version(mock_popen: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    version_dir = install_version(root, TAG)
    (version_dir / "VFormatter.exe").write_bytes(b"MZ")
    (root / CURRENT_POINTER_NAME).write_text(f"versions\\{TAG}", encoding="utf-8")

    assert start_active_version(root, ["--verbose", "a b"]) is True

    args, kwargs = mock_popen.call_args
    assert args[0] == [str(version_dir / "VFormatter.exe"), "--verbose", "a b"]
    assert kwargs["cwd"] == version_dir


@patch("vformatter.updates.mode.Popen")
def test_root_runs_its_own_version(mock_popen: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    assert start_active_version(root, []) is False

    version_dir = install_version(root, TAG)
    install_version(root, "v1.3.1")
    (root / CURRENT_POINTER_NAME).write_text("versions\\v1.3.1", encoding="utf-8")
    assert start_active_version(version_dir, []) is False  # only the root hands over
    mock_popen.assert_not_called()


@patch("vformatter.updates.mode.Popen", side_effect=OSError("blocked"))
def test_root_runs_its_own_version_if_the_active_cannot_start(
    mock_popen: MagicMock, tmp_path: Path
) -> None:
    root = make_root(tmp_path)
    install_version(root, TAG)
    (root / CURRENT_POINTER_NAME).write_text(f"versions\\{TAG}", encoding="utf-8")

    assert start_active_version(root, []) is False
    mock_popen.assert_called_once()


# --------------------------------------------------------------------- #
# checksums and assets                                                  #
# --------------------------------------------------------------------- #

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


def test_parse_checksums() -> None:
    sums = f"{DIGEST_A}  v_formatter-1.3.0-py3-none-any.whl\n{DIGEST_B} *{ARCHIVE}\n"
    assert parse_checksums(sums, ARCHIVE) == DIGEST_B
    assert parse_checksums(f"{DIGEST_A}  dist/{ARCHIVE}\n", ARCHIVE) == DIGEST_A
    assert parse_checksums(f"{DIGEST_A}\n", ARCHIVE) is None  # a digest must name its file
    assert parse_checksums(f"{DIGEST_A}  other.zip\n", ARCHIVE) is None
    assert parse_checksums("not a digest  vformatter.zip\n", ARCHIVE) is None


def asset(name: str) -> dict:
    return {"name": name, "browser_download_url": f"https://example.invalid/{name}"}


def test_pick_assets_skips_sdist_wheel_and_msi() -> None:
    release = {
        "assets": [
            asset("v_formatter-1.3.0.tar.gz"),
            asset("v_formatter-1.3.0-py3-none-any.whl"),
            asset("vformatter-1.3.0.msi"),
            asset(ARCHIVE),
        ]
    }
    archive, checksums = ReleaseUpdater._pick_assets(release)
    assert archive["name"] == ARCHIVE
    assert checksums is None

    release["assets"].append(asset("SHA256SUMS"))
    assert ReleaseUpdater._pick_assets(release)[1]["name"] == "SHA256SUMS"


def test_pick_assets_errors() -> None:
    with pytest.raises(ReleaseUpdaterError, match="нет архива"):
        ReleaseUpdater._pick_assets({"assets": [asset("v_formatter-1.3.0.tar.gz")]})
    with pytest.raises(ReleaseUpdaterError, match="несколько"):
        ReleaseUpdater._pick_assets({"assets": [asset(ARCHIVE), asset("vformatter-1.3.1.zip")]})


# --------------------------------------------------------------------- #
# ReleaseUpdater: prepare                                               #
# --------------------------------------------------------------------- #


def build_zip(path: Path, with_runtime: bool = True, version: str = TAG.lstrip("v")) -> bytes:
    stage = make_app(path.parent / "_stage", version=version, runtime=with_runtime)
    with zipfile.ZipFile(path, "w") as zf:
        for file in stage.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(stage).as_posix())
    return path.read_bytes()


def fake_github(files: dict[str, bytes], assets: list[str]):
    release = {"tag_name": TAG, "html_url": "", "assets": [asset(name) for name in assets]}

    def fake_get(url: str, **kwargs):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.__enter__ = lambda s: s
        resp.__exit__ = lambda *a: None
        if url.endswith("/releases/latest"):
            resp.json.return_value = {"tag_name": TAG, "html_url": ""}
        elif url.endswith("/releases"):
            resp.json.return_value = [release]
        elif url.endswith(f"/releases/tags/{TAG}"):
            resp.json.return_value = release
        else:
            resp.iter_content.return_value = [files[url.rsplit("/", 1)[1]]]
        return resp

    return fake_get


def make_updater(root: Path, app_dir: Path | None = None, **kwargs) -> ReleaseUpdater:
    return ReleaseUpdater(
        github_owner="o",
        github_repo="r",
        app_dir=app_dir or root,
        install_root=root,
        download_dir=root.parent / "downloads",
        current_version=kwargs.pop("current_version", "v1.2.2"),
        **kwargs,
    )


@patch("vformatter.updates.release_updater.requests.get")
def test_prepare_update_full_flow(mock_get: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    data = build_zip(tmp_path / ARCHIVE)
    sums = f"{hashlib.sha256(data).hexdigest()}  {ARCHIVE}\n{DIGEST_A}  other.whl\n".encode()
    mock_get.side_effect = fake_github({ARCHIVE: data, "SHA256SUMS": sums}, [ARCHIVE, "SHA256SUMS"])

    updater = make_updater(root)
    assert updater.startup().latest == TAG

    updater.prepare_update(TAG)

    version_dir = root / "versions" / TAG
    assert (version_dir / "src" / "vformatter" / "__main__.py").is_file()
    assert launch_command(version_dir) is not None
    assert read_version(version_dir) == TAG
    assert not list((root / "versions").glob(".*"))  # no staging left
    assert not (root / CURRENT_POINTER_NAME).exists()  # activation is launch_updater's job

    assert updater.cleanup() is True
    assert not updater.download_dir.exists()

    # Already unpacked: no second download.
    mock_get.reset_mock()
    updater.prepare_update(TAG)
    mock_get.assert_not_called()


@patch("vformatter.updates.release_updater.requests.get")
def test_prepare_update_sha_mismatch(mock_get: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    data = build_zip(tmp_path / ARCHIVE)
    sums = f"{DIGEST_A}  {ARCHIVE}\n".encode()
    mock_get.side_effect = fake_github({ARCHIVE: data, "SHA256SUMS": sums}, [ARCHIVE, "SHA256SUMS"])

    with pytest.raises(ReleaseUpdaterError, match="Хеш"):
        make_updater(root).prepare_update(TAG)
    assert not (root / "versions" / TAG).exists()


@patch("vformatter.updates.release_updater.requests.get")
def test_prepare_update_requires_checksums(mock_get: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    data = build_zip(tmp_path / ARCHIVE)
    mock_get.side_effect = fake_github({ARCHIVE: data}, [ARCHIVE])

    with pytest.raises(ReleaseUpdaterError, match="SHA256SUMS"):
        make_updater(root).prepare_update(TAG)

    make_updater(root, allow_unverified=True).prepare_update(TAG)
    assert (root / "versions" / TAG / "src" / "vformatter" / "__main__.py").is_file()


@patch("vformatter.updates.release_updater.requests.get")
def test_prepare_update_rejects_non_application_archive(
    mock_get: MagicMock, tmp_path: Path
) -> None:
    root = make_root(tmp_path)
    data = build_zip(tmp_path / ARCHIVE, with_runtime=False)
    sums = f"{hashlib.sha256(data).hexdigest()}  {ARCHIVE}\n".encode()
    mock_get.side_effect = fake_github({ARCHIVE: data, "SHA256SUMS": sums}, [ARCHIVE, "SHA256SUMS"])

    with pytest.raises(ReleaseUpdaterError, match="не похож"):
        make_updater(root).prepare_update(TAG)
    assert list((root / "versions").iterdir()) == []


@patch("vformatter.updates.release_updater.requests.get")
def test_prepare_update_rejects_archive_of_another_version(
    mock_get: MagicMock, tmp_path: Path
) -> None:
    """The version inside the archive, not the release it came from, decides."""
    root = make_root(tmp_path)
    data = build_zip(tmp_path / ARCHIVE, version="1.2.9")
    sums = f"{hashlib.sha256(data).hexdigest()}  {ARCHIVE}\n".encode()
    mock_get.side_effect = fake_github({ARCHIVE: data, "SHA256SUMS": sums}, [ARCHIVE, "SHA256SUMS"])

    with pytest.raises(ReleaseUpdaterError, match="версия v1.2.9, а не v1.3.0"):
        make_updater(root).prepare_update(TAG)
    assert list((root / "versions").iterdir()) == []


def test_prepare_update_same_version(tmp_path: Path) -> None:
    updater = make_updater(make_root(tmp_path), current_version=TAG)
    with pytest.raises(ReleaseUpdaterError, match="уже запущена"):
        updater.prepare_update(TAG)
    # Metadata may name a pre-release in the normalized form.
    updater = make_updater(make_root(tmp_path / "rc"), current_version="v1.3.1rc1")
    with pytest.raises(ReleaseUpdaterError, match="уже запущена"):
        updater.prepare_update("v1.3.1-rc1")


@patch("vformatter.updates.release_updater.get_release_tags")
@patch("vformatter.updates.release_updater.get_latest_release_tag")
def test_startup_names_the_running_version_by_its_tag(
    mock_latest: MagicMock, mock_tags: MagicMock, tmp_path: Path
) -> None:
    mock_latest.return_value = "v1.3.0"
    mock_tags.return_value = ["v1.3.1-rc1", "v1.3.0"]
    updater = make_updater(make_root(tmp_path), current_version="v1.3.1rc1")

    assert updater.startup().current == "v1.3.1-rc1"


# --------------------------------------------------------------------- #
# ReleaseUpdater: activation, confirmation, rollback                    #
# --------------------------------------------------------------------- #


def install_version(root: Path, tag: str) -> Path:
    return make_app(root / "versions" / tag, version=tag.lstrip("v"))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@patch("vformatter.updates.release_updater.Popen")
def test_launch_updater_switches_pointer(mock_popen: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    version_dir = install_version(root, TAG)

    make_updater(root).launch_updater(TAG)

    assert read(root / CURRENT_POINTER_NAME) == f"versions\\{TAG}"
    assert read(root / PENDING_POINTER_NAME) == "."
    # The new version starts on its own runtime, in its own folder.
    assert mock_popen.call_args.args[0] == [
        str(version_dir / "python" / "pythonw.exe"),
        "-m",
        "vformatter",
    ]
    assert mock_popen.call_args.kwargs["cwd"] == version_dir

    # Launching again before confirmation keeps the last confirmed pointer.
    install_version(root, "v1.3.1")
    make_updater(root).launch_updater("v1.3.1")
    assert read(root / CURRENT_POINTER_NAME) == "versions\\v1.3.1"
    assert read(root / PENDING_POINTER_NAME) == "."


def test_launch_updater_requires_prepared_version(tmp_path: Path) -> None:
    with pytest.raises(ReleaseUpdaterError, match="Подготовка не завершена"):
        make_updater(make_root(tmp_path)).launch_updater(TAG)


@patch("vformatter.updates.release_updater.Popen", side_effect=OSError("denied"))
def test_launch_failure_rolls_back(mock_popen: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    install_version(root, TAG)

    with pytest.raises(ReleaseUpdaterError, match="denied"):
        make_updater(root).launch_updater(TAG)

    assert read(root / CURRENT_POINTER_NAME) == "."
    assert not (root / PENDING_POINTER_NAME).exists()


def test_confirm_startup_prunes_old_versions(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    old = install_version(root, "v1.2.9")
    previous = install_version(root, "v1.3.0")
    new = install_version(root, "v1.3.1")
    (root / "versions" / ".v1.3.2.partial").mkdir()
    (root / CURRENT_POINTER_NAME).write_text("versions\\v1.3.1", encoding="utf-8")
    (root / PENDING_POINTER_NAME).write_text("versions\\v1.3.0", encoding="utf-8")

    make_updater(root, app_dir=new, current_version="v1.3.1").confirm_startup()

    assert not (root / PENDING_POINTER_NAME).exists()
    assert new.is_dir() and previous.is_dir()
    assert not old.exists()
    assert not (root / "versions" / ".v1.3.2.partial").exists()


def test_confirm_startup_ignores_other_version(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    install_version(root, TAG)
    (root / CURRENT_POINTER_NAME).write_text(f"versions\\{TAG}", encoding="utf-8")
    (root / PENDING_POINTER_NAME).write_text(".", encoding="utf-8")

    # The root version was started while an update is pending: the next start rolls back.
    make_updater(root).confirm_startup()
    assert (root / PENDING_POINTER_NAME).exists()


def test_rollback(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    updater = make_updater(root)
    assert updater.rollback() is False

    (root / CURRENT_POINTER_NAME).write_text(f"versions\\{TAG}", encoding="utf-8")
    (root / PENDING_POINTER_NAME).write_text(".", encoding="utf-8")
    assert updater.rollback() is True
    assert read(root / CURRENT_POINTER_NAME) == "."
    assert not (root / PENDING_POINTER_NAME).exists()


# --------------------------------------------------------------------- #
# DevelopmentUpdater                                                    #
# --------------------------------------------------------------------- #


@patch("vformatter.updates.release_updater.Popen")
@patch("vformatter.updates.release_updater.requests.get")
def test_development_copy_shows_releases_and_installs_none(
    mock_get: MagicMock, mock_popen: MagicMock, tmp_path: Path
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    mock_get.side_effect = fake_github({}, [ARCHIVE, "SHA256SUMS"])
    updater = DevelopmentUpdater(
        github_owner="o",
        github_repo="r",
        app_dir=checkout,
        install_root=checkout,
        download_dir=tmp_path / "downloads",
        current_version="v1.2.3.dev4+gabc1234",
    )

    versions = updater.startup()
    assert (versions.current, versions.latest, versions.all) == ("v1.2.3.dev4+gabc1234", TAG, [TAG])

    with pytest.raises(ReleaseUpdaterError, match="релизного ZIP"):
        updater.prepare_update(TAG)
    with pytest.raises(ReleaseUpdaterError, match="релизного ZIP"):
        updater.launch_updater(TAG)
    updater.confirm_startup()

    assert list(checkout.iterdir()) == []  # no versions/, current or update.pending
    assert not (tmp_path / "downloads").exists()
    mock_popen.assert_not_called()


# --------------------------------------------------------------------- #
# PrepareUpdateWorker and version status                                #
# --------------------------------------------------------------------- #


def run_worker(updater: MagicMock) -> list[str]:
    worker = PrepareUpdateWorker(updater, TAG)
    events: list[str] = []
    worker.prepared.connect(lambda: events.append("prepared"))
    worker.failed.connect(lambda msg: events.append(f"failed:{msg}"))
    worker.run()  # synchronously: the signal logic, not the thread
    return events


def test_worker_passes_selected_tag() -> None:
    updater = MagicMock()
    assert run_worker(updater) == ["prepared"]
    updater.prepare_update.assert_called_once_with(TAG)
    updater.cleanup.assert_called_once()


def test_worker_failure_does_not_report_prepared() -> None:
    updater = MagicMock()
    updater.prepare_update.side_effect = RuntimeError("no network")
    assert run_worker(updater) == ["failed:no network"]
    updater.cleanup.assert_called_once()


def test_is_up_to_date() -> None:
    assert is_up_to_date("v1.3.0", "v1.3.0")
    assert is_up_to_date("v1.4.0", "v1.3.0")
    assert not is_up_to_date("v1.2.2", "v1.3.0")
    assert not is_up_to_date("abc1234", "v1.3.0")


@patch("vformatter.updates.github.requests.get")
def test_latest_release_without_releases(mock_get: MagicMock) -> None:
    from vformatter.updates.github import get_latest_release_tag

    mock_get.return_value = MagicMock(status_code=404)
    with patch("vformatter.updates.github.logger") as log:
        assert get_latest_release_tag("o", "r", token="secret") is None
    message = log.info.call_args.args[0]
    assert "нет опубликованных релизов" in message
    assert "токен" not in message and "token" not in message


# --------------------------------------------------------------------- #
# private repository: token                                             #
# --------------------------------------------------------------------- #


@patch("vformatter.updates.release_updater.requests.get")
def test_token_downloads_through_api_url(mock_get: MagicMock, tmp_path: Path) -> None:
    root = make_root(tmp_path)
    updater = make_updater(root, github_token="secret")
    resp = MagicMock()
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda *a: None
    resp.iter_content.return_value = [b"data"]
    mock_get.return_value = resp
    updater.download_dir.mkdir(parents=True)

    updater._download_asset(
        {
            "name": ARCHIVE,
            "url": "https://api.github.com/repos/o/r/releases/assets/1",
            "browser_download_url": f"https://github.com/o/r/releases/download/{TAG}/{ARCHIVE}",
        }
    )

    url = mock_get.call_args.args[0]
    headers = mock_get.call_args.kwargs["headers"]
    assert url.endswith("/releases/assets/1")
    assert headers["Authorization"] == "Bearer secret"
    assert headers["Accept"] == "application/octet-stream"


LOG_PROBE = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])

import requests
from loguru import logger

from vformatter.core.logs import setup_logging
from vformatter.updates.release_updater import ReleaseUpdater


def refuse(self, request, **kwargs):
    raise requests.ConnectionError("refused")


requests.adapters.HTTPAdapter.send = refuse
setup_logging("10 MB", "1 day", "zip", "{message}", "utf-8", "{message}", log_file=sys.argv[2])
root = Path(sys.argv[3])
updater = ReleaseUpdater("o", "r", root, root, root / "downloads", "v1.0.0", github_token=sys.argv[4])
try:
    updater.prepare_update("v9.9.9")
except Exception:
    logger.exception("Prepare update failed")
"""


def test_token_stays_out_of_logs(tmp_path: Path) -> None:
    """A traceback through requests carries the headers: the logs show no variable values."""
    token = "ghp_PROBE0123456789"
    log = tmp_path / "app.log"
    src = Path(__file__).resolve().parents[1] / "src"
    probe = subprocess.run(
        [sys.executable, "-c", LOG_PROBE, str(src), str(log), str(tmp_path), token],
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=60,
    )
    assert probe.returncode == 0, probe.stderr

    text = log.read_text(encoding="utf-8")
    assert "Prepare update failed" in text
    assert "requests" in text  # the traceback goes through the frames that hold the headers
    assert token not in text
    assert token not in probe.stdout + probe.stderr
