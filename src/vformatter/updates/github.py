"""GitHub releases API of the updaters.

A private repository answers 404 to anonymous requests: the optional token
(``updates.github_token``) is sent to the API and with release downloads.
"""

from __future__ import annotations

import requests
from loguru import logger
from packaging.version import InvalidVersion, Version

GITHUB_API_BASE = "https://api.github.com"
REQUEST_TIMEOUT_S = 30
HTTP_NOT_FOUND = 404


def releases_url(owner: str, repo: str) -> str:
    return f"{GITHUB_API_BASE}/repos/{owner}/{repo}/releases"


def api_headers(token: str | None, accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {"Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def get_latest_release_tag(owner: str, repo: str, token: str | None = None) -> str | None:
    """Tag of the latest published release; ``None`` without releases, access or network."""
    try:
        resp = requests.get(
            f"{releases_url(owner, repo)}/latest",
            headers=api_headers(token),
            timeout=REQUEST_TIMEOUT_S,
        )
        if resp.status_code == HTTP_NOT_FOUND:
            logger.info("В {}/{} нет опубликованных релизов", owner, repo)
            return None
        resp.raise_for_status()
        return resp.json().get("tag_name")
    except Exception as e:
        logger.error("Ошибка при запросе последнего релиза: {}", str(e))
        return None


def get_release_tags(owner: str, repo: str, token: str | None = None) -> list[str]:
    """Release tags that parse as versions, newest first; empty on errors."""
    try:
        resp = requests.get(
            releases_url(owner, repo),
            params={"per_page": 100},
            headers=api_headers(token),
            timeout=REQUEST_TIMEOUT_S,
        )
        if resp.status_code == HTTP_NOT_FOUND:
            return []
        resp.raise_for_status()
        releases = resp.json()
    except Exception as e:
        logger.error("Ошибка при запросе списка релизов: {}", str(e))
        return []

    tags = [release.get("tag_name") for release in releases]
    return sort_version_tags(tag for tag in tags if tag)


def sort_version_tags(tags) -> list[str]:
    """``vX.Y.Z`` tags that parse as versions, newest first."""
    versions = []
    for tag in tags:
        try:
            versions.append((Version(tag.lstrip("v")), tag))
        except InvalidVersion:
            continue
    return [tag for _, tag in sorted(versions, reverse=True)]
