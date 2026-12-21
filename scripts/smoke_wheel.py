"""Smoke test of the built wheel, installed without dependencies (CI, build job)."""

import importlib.metadata as metadata
import importlib.resources as resources

import vformatter.updates.mode  # noqa: F401  (stdlib only: imports without dependencies)

(entry,) = [e for e in metadata.entry_points(group="gui_scripts") if e.name == "v-formatter"]
assert entry.value == "vformatter.app:main", entry.value
assert (resources.files("vformatter") / "locales" / "ru_RU.json").is_file()
assert (resources.files("vformatter") / "media" / "icons" / "icon.png").is_file()
# docs/guide, copied into the package by the wheel build (pyproject.toml): shown offline.
assert (resources.files("vformatter") / "guide" / "ru_RU" / "index.md").is_file()
print("wheel ok")
