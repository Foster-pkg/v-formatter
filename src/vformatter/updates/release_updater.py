"""Updaters: ``ReleaseUpdater`` of a release installation, ``DevelopmentUpdater`` otherwise.

Installation layout and pointer files: ``updates.mode``. An update:

1. resolves the release via the GitHub API;
2. downloads its application archive ``vformatter-<version>.zip`` into ``download_dir``;
3. verifies its sha256 against ``SHA256SUMS`` published by CI;
4. unpacks it into ``<root>/versions/<tag>/`` if the application inside has the version
   of the tag (``updates.mode.read_version``);
5. points ``<root>/current`` at it, keeps the previous pointer in ``update.pending``
   and starts it by the launch contract (``updates.mode.launch_command``);
6. the new version calls ``confirm_startup()`` once its window is up, which drops
   ``update.pending`` and prunes old versions. A version that never confirms is rolled
   back on the next start from the root (``updates.mode.active_version_dir``).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
import zipfile
from datetime import timedelta
from pathlib import Path
from subprocess import CREATE_NEW_PROCESS_GROUP, DETACHED_PROCESS, Popen

import humanize
import requests
from loguru import logger
from packaging.version import InvalidVersion, Version

from vformatter.core.models import UNKNOWN_VERSION, VersionsInfoModel
from vformatter.updates.github import (
    REQUEST_TIMEOUT_S,
    api_headers,
    get_latest_release_tag,
    get_release_tags,
    releases_url,
)
from vformatter.updates.mode import (
    CURRENT_POINTER_NAME,
    PENDING_POINTER_NAME,
    VERSIONS_DIR_NAME,
    launch_command,
    read_version,
)

DOWNLOAD_RETRIES = 3
DOWNLOAD_CHUNK_SIZE = 1024 * 256

APP_ARCHIVE_RE = re.compile(r"^vformatter-[^/\\]+\.zip$")
CHECKSUMS_ASSET_NAME = "SHA256SUMS"
ROOT_POINTER_VALUE = "."
PARTIAL_SUFFIX = ".partial"


class ReleaseUpdaterError(Exception):
    """Raised when a release update cannot be prepared or applied."""


def same_version(left: str | None, right: str | None) -> bool:
    """Tag and package version name one release: ``v1.3.1-rc1`` is ``v1.3.1rc1`` (PEP 440).

    Tags keep what was pushed; package metadata keeps either form (hatchling writes the
    version it was given, other builds may normalize it).
    """
    if not left or not right:
        return False
    try:
        return Version(left.lstrip("v")) == Version(right.lstrip("v"))
    except InvalidVersion:
        return left == right


class ReleaseUpdater:
    """Shows the releases of the repository and installs them next to the running version."""

    def __init__(
        self,
        github_owner: str,
        github_repo: str,
        app_dir: Path,
        install_root: Path,
        download_dir: Path,
        current_version: str = UNKNOWN_VERSION,
        allow_unverified: bool = False,
        github_token: str | None = None,
    ) -> None:
        self.github_owner = github_owner
        self.github_repo = github_repo

        self.app_dir = app_dir
        self.install_root = install_root
        self.versions_dir = install_root / VERSIONS_DIR_NAME
        self.download_dir = download_dir
        self.allow_unverified = allow_unverified
        self.github_token = github_token

        self._versions_data = VersionsInfoModel(current=current_version)

    def __str__(self) -> str:
        return "ReleaseUpdater"

    def __repr__(self) -> str:
        return f"'{self.__str__()}'"

    @property
    def current_pointer(self) -> Path:
        return self.install_root / CURRENT_POINTER_NAME

    @property
    def pending_pointer(self) -> Path:
        return self.install_root / PENDING_POINTER_NAME

    # ------------------------------------------------------------------ #
    # Version info                                                      #
    # ------------------------------------------------------------------ #

    @property
    def versions_data(self) -> VersionsInfoModel:
        return self._versions_data

    def startup(self) -> VersionsInfoModel:
        latest_version = get_latest_release_tag(
            self.github_owner, self.github_repo, self.github_token
        )
        all_versions = get_release_tags(self.github_owner, self.github_repo, self.github_token)

        # The running version as the tag GitHub lists: the list selects it by name.
        current = self._versions_data.current
        self._versions_data.current = next(
            (tag for tag in all_versions if same_version(tag, current)), current
        )
        self._versions_data.latest = latest_version or UNKNOWN_VERSION
        self._versions_data.all = all_versions or [self._versions_data.current]

        return self._versions_data

    # ------------------------------------------------------------------ #
    # Update preparation                                                #
    # ------------------------------------------------------------------ #

    def prepare_update(self, target_tag: str) -> None:
        """Download, verify and unpack ``target_tag`` into ``versions/<tag>``."""
        if not target_tag or target_tag == UNKNOWN_VERSION:
            raise ReleaseUpdaterError("Целевая версия неизвестна")
        if same_version(target_tag, self._versions_data.current):
            raise ReleaseUpdaterError(f"Версия {target_tag} уже запущена")

        version_dir = self.versions_dir / target_tag
        if self._is_installed(version_dir, target_tag):
            logger.info("[{}] {} already unpacked, skip download", self, target_tag)
            return

        logger.debug("[{}] Prepare release update to {}", self, target_tag)
        start = time.monotonic()

        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.versions_dir.mkdir(parents=True, exist_ok=True)

        release = self._get_release_by_tag(target_tag)
        archive_asset, checksums_asset = self._pick_assets(release)

        expected_sha256 = self._expected_sha256(checksums_asset, archive_asset["name"])
        archive_path = self._download_asset(archive_asset)
        self._verify_sha256(archive_path, expected_sha256)

        self._unpack(archive_path, target_tag)

        logger.success(
            "[{}] Prepare update to {} done at {}",
            self,
            target_tag,
            humanize.precisedelta(timedelta(seconds=time.monotonic() - start)),
        )

    def cleanup(self) -> bool:
        """Remove downloaded archives; unpacked versions are pruned by ``confirm_startup``."""
        try:
            if self.download_dir.exists():
                shutil.rmtree(self.download_dir)
            return True
        except OSError as e:
            logger.error("[{}] Cleanup failed: {}", self, str(e))
            return False

    def _get_release_by_tag(self, tag: str) -> dict:
        url = f"{releases_url(self.github_owner, self.github_repo)}/tags/{tag}"
        try:
            resp = requests.get(
                url, headers=api_headers(self.github_token), timeout=REQUEST_TIMEOUT_S
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise ReleaseUpdaterError(f"Релиз {tag} не найден: {e}") from e

    @staticmethod
    def _pick_assets(release: dict) -> tuple[dict, dict | None]:
        """The application archive and the checksum asset that covers it.

        Only ``vformatter-<version>.zip`` is installable: wheels and the sdist of the same
        release are not an application layout, and its MSI is an installer for people.
        """
        assets = {asset.get("name", ""): asset for asset in release.get("assets") or []}

        archives = sorted(name for name in assets if APP_ARCHIVE_RE.match(name))
        if not archives:
            raise ReleaseUpdaterError("В релизе нет архива приложения vformatter-<версия>.zip")
        if len(archives) > 1:
            raise ReleaseUpdaterError(f"В релизе несколько архивов приложения: {archives}")

        archive_name = archives[0]
        return assets[archive_name], assets.get(CHECKSUMS_ASSET_NAME)

    def _download_asset(self, asset: dict) -> Path:
        name = asset.get("name", "asset")
        if self.github_token:
            # browser_download_url of a private repository ignores tokens; the API URL
            # redirects to the file (requests drops the token on the cross-host redirect).
            url = asset.get("url")
            headers = api_headers(self.github_token, accept="application/octet-stream")
        else:
            url = asset.get("browser_download_url")
            headers = {}
        target = self.download_dir / name
        partial = target.with_name(target.name + PARTIAL_SUFFIX)

        last_error: Exception | None = None
        for attempt in range(1, DOWNLOAD_RETRIES + 1):
            try:
                logger.debug("[{}] Downloading {} (попытка {})", self, name, attempt)
                with requests.get(
                    url, headers=headers, timeout=REQUEST_TIMEOUT_S, stream=True
                ) as resp:
                    resp.raise_for_status()
                    with open(partial, "wb") as fh:
                        for chunk in resp.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                            fh.write(chunk)
                os.replace(partial, target)
                return target
            except Exception as e:
                last_error = e
                partial.unlink(missing_ok=True)
                if attempt < DOWNLOAD_RETRIES:
                    time.sleep(2 ** (attempt - 1))

        raise ReleaseUpdaterError(f"Не удалось скачать {name}: {last_error}")

    def _expected_sha256(self, checksums_asset: dict | None, archive_name: str) -> str | None:
        if checksums_asset is None:
            if self.allow_unverified:
                logger.warning("[{}] В релизе нет контрольных сумм; проверка отключена", self)
                return None
            raise ReleaseUpdaterError(
                f"В релизе нет {CHECKSUMS_ASSET_NAME}: целостность {archive_name} не проверить"
            )

        try:
            content = self._download_asset(checksums_asset).read_text(encoding="utf-8")
        except ReleaseUpdaterError:
            raise
        except Exception as e:
            raise ReleaseUpdaterError(
                f"Не удалось прочитать {checksums_asset.get('name')}: {e}"
            ) from e

        digest = parse_checksums(content, archive_name)
        if digest is None:
            raise ReleaseUpdaterError(
                f"В {checksums_asset.get('name')} нет контрольной суммы для {archive_name}"
            )
        return digest

    @staticmethod
    def _sha256_of(path: Path) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(DOWNLOAD_CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _verify_sha256(self, archive_path: Path, expected: str | None) -> None:
        if expected is None:
            return

        actual = self._sha256_of(archive_path)
        if actual != expected:
            archive_path.unlink(missing_ok=True)
            raise ReleaseUpdaterError(
                f"Хеш артефакта не совпадает (ожидалось {expected}, получено {actual})"
            )
        logger.debug("[{}] sha256 verified", self)

    def _unpack(self, archive_path: Path, tag: str) -> Path:
        version_dir = self.versions_dir / tag
        staging = self.versions_dir / f".{tag}{PARTIAL_SUFFIX}"

        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)

        logger.debug("[{}] Unpacking {} -> {}", self, archive_path.name, version_dir)

        try:
            with zipfile.ZipFile(archive_path) as zf:
                zf.extractall(staging)

            # Tolerate an archive with a single top-level directory.
            entries = list(staging.iterdir())
            if len(entries) == 1 and entries[0].is_dir():
                inner = entries[0]
                for child in inner.iterdir():
                    shutil.move(str(child), str(staging / child.name))
                inner.rmdir()

            if launch_command(staging) is None:
                raise ReleaseUpdaterError(
                    f"{archive_path.name} не похож на сборку приложения: нет VFormatter.exe "
                    "или python\\pythonw.exe"
                )

            unpacked_version = read_version(staging)
            if not same_version(unpacked_version, tag):
                raise ReleaseUpdaterError(
                    f"В {archive_path.name} версия {unpacked_version or 'не указана'}, "
                    f"а не {tag}"
                )

            if version_dir.exists():
                shutil.rmtree(version_dir)
            os.replace(staging, version_dir)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

        return version_dir

    @staticmethod
    def _is_installed(version_dir: Path, tag: str) -> bool:
        """Unpacking renames a complete folder into place: one with the tag's version is it."""
        return launch_command(version_dir) is not None and same_version(
            read_version(version_dir), tag
        )

    # ------------------------------------------------------------------ #
    # Activation / rollback                                             #
    # ------------------------------------------------------------------ #

    def launch_updater(self, target_tag: str) -> None:
        """Make ``target_tag`` the active version and start it; the caller then exits."""
        version_dir = self.versions_dir / target_tag
        if not self._is_installed(version_dir, target_tag):
            raise ReleaseUpdaterError(f"Подготовка не завершена: нет {version_dir}")

        # Keep the last confirmed pointer: an unconfirmed one must not become the fallback.
        if not self.pending_pointer.exists():
            previous = self._read_pointer(self.current_pointer) or ROOT_POINTER_VALUE
            _write_atomic(self.pending_pointer, previous)
        _write_atomic(self.current_pointer, f"{VERSIONS_DIR_NAME}\\{target_tag}")

        args = launch_command(version_dir)
        logger.info("[{}] Launch updater: {}", self, " ".join(args))

        try:
            Popen(
                args,
                cwd=version_dir,
                creationflags=CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
                close_fds=True,
            )
        except OSError as e:
            self.rollback()
            raise ReleaseUpdaterError(f"Не удалось запустить {target_tag}: {e}") from e

    def confirm_startup(self) -> None:
        """Called by a started version: keep it active and prune versions no longer needed."""
        if not self.pending_pointer.is_file():
            return

        active = self._resolve_pointer(self._read_pointer(self.current_pointer))
        if active.resolve() != self.app_dir.resolve():
            logger.warning(
                "[{}] Update pending for {}, but running {}: the next start rolls it back",
                self,
                active,
                self.app_dir,
            )
            return

        previous = self._resolve_pointer(self._read_pointer(self.pending_pointer))
        self.pending_pointer.unlink(missing_ok=True)
        logger.success("[{}] Version {} confirmed", self, self._versions_data.current)

        self._prune_versions(keep={active.resolve(), previous.resolve()})

    def rollback(self) -> bool:
        """Restore the pointer saved before the last unconfirmed update."""
        if not self.pending_pointer.is_file():
            logger.warning("[{}] Rollback: нет {}", self, PENDING_POINTER_NAME)
            return False

        os.replace(self.pending_pointer, self.current_pointer)
        logger.success(
            "[{}] Rollback to {}",
            self,
            self._read_pointer(self.current_pointer) or ROOT_POINTER_VALUE,
        )
        return True

    def _prune_versions(self, keep: set[Path]) -> None:
        if not self.versions_dir.is_dir():
            return

        for child in self.versions_dir.iterdir():
            if child.is_dir() and child.resolve() not in keep:
                logger.info("[{}] Remove old version {}", self, child.name)
                # The previous process may still hold files open: retry on the next update.
                shutil.rmtree(child, ignore_errors=True)

    @staticmethod
    def _read_pointer(pointer: Path) -> str | None:
        try:
            value = pointer.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return value or None

    def _resolve_pointer(self, value: str | None) -> Path:
        return self.install_root / (value or ROOT_POINTER_VALUE)


class DevelopmentUpdater(ReleaseUpdater):
    """A git checkout or a pip install: shows releases, installs none.

    git and uv (or pip) update such a copy; a release unpacked into it would only litter it.
    """

    NOT_SUPPORTED = (
        "Обновления из окна ставятся только в установке из релизного ZIP. "
        "Git-клон обновляется через git pull и uv sync"
    )

    def __str__(self) -> str:
        return "DevelopmentUpdater"

    def prepare_update(self, target_tag: str) -> None:
        raise ReleaseUpdaterError(self.NOT_SUPPORTED)

    def launch_updater(self, target_tag: str) -> None:
        raise ReleaseUpdaterError(self.NOT_SUPPORTED)

    def confirm_startup(self) -> None:
        """Nothing to confirm: no version of this copy was installed by an update."""


def parse_checksums(content: str, file_name: str) -> str | None:
    """Digest for ``file_name`` from ``sha256sum`` output (``<hash>  <name>``, ``<hash> *<name>``)."""
    for line in content.splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) != 2:
            continue

        digest = parts[0].lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            continue

        name = parts[1].strip().lstrip("*")
        if Path(name).name == file_name:
            return digest

    return None


def _write_atomic(path: Path, value: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(value, encoding="utf-8")
    os.replace(tmp, path)
