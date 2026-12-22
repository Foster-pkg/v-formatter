# V-Formatter

A simple GUI tool for working with video files.

Backed by [**FFmpeg**](https://www.ffmpeg.org/).

## Features
- Video concatenation (join) without re-encoding.
- DVR recordings (`264DV` `.h264` / `.h265` files) are joined into a playable MP4:
  correct frame rate, G.711 audio as AAC, recording time read from the file header
  (see [docs/DVR_264DV.md](docs/DVR_264DV.md)).
- GUI built with `PySide6`.
- Built-in user guide with examples, readable offline (see [docs/guide/](docs/guide/)).
- Error reports to the developer, on by default and off with one click: the type of the error
  and its place in the code, without paths, file names or the log (see
  [docs/ERROR_REPORTING.md](docs/ERROR_REPORTING.md)).

## Installation & Run
Download `vformatter-<version>.zip` from the latest release, unpack it anywhere and run
`VFormatter.exe`. Or install `vformatter-<version>.msi`: no administrator rights needed,
it goes to `%LOCALAPPDATA%\Programs\V-Formatter` with Start menu and desktop shortcuts and
is removed from Installed apps; running the same MSI again offers Repair or Remove. Either
way, updates are installed from the application window.

Development ([uv](https://docs.astral.sh/uv/), Git LFS for ffmpeg):
```bash
git clone https://github.com/Foster-pkg/v-formatter.git
cd v-formatter
git lfs pull
uv sync
uv run python -m vformatter
```
The release ZIP is built by `uv run python scripts/build_app_zip.py --version X.Y.Z`, the
MSI from it by `uv run python scripts/build_msi.py --version X.Y.Z` (needs the .NET SDK;
release steps: [docs/OPERATIONS.md](docs/OPERATIONS.md), «Релиз»).

## Documentation

All project documentation lives in [`docs/`](docs/):

- [docs/PROJECT_MAP.md](docs/PROJECT_MAP.md) — project structure and module map
- [docs/AGENTS.md](docs/AGENTS.md) — guide for AI coding agents working on this repo
- [docs/OPERATIONS.md](docs/OPERATIONS.md) — operational runbook (build, run, release)
- [docs/ROADMAP.md](docs/ROADMAP.md) — current plan: releases only, no vendored runtime
- [docs/PERF_REPORT.md](docs/PERF_REPORT.md) — performance analysis report
- [docs/DVR_264DV.md](docs/DVR_264DV.md) — DVR `264DV` recordings: format and how they are joined
- [docs/I18N.md](docs/I18N.md) — localization plan: complete Russian and English, launcher included
- [docs/ERROR_REPORTING.md](docs/ERROR_REPORTING.md) — error reports to GlitchTip: setting up the
  project, where the DSN lives and how it gets into a build, what is collected and what is not
- [docs/releases/](docs/releases/) — release notes, one file per tag (the text of the GitHub release)
- [docs/guide/](docs/guide/) — user guide, one folder per language (Russian for now); built into
  the app and opened offline with the **Руководство** (Guide) button

## Feedback & Bugs
Found a bug or have a suggestion? Open an [Issue](https://github.com/Foster-pkg/v-formatter/issues)
(**Обратная связь** at the top of the window). While error reports are on (the default), the
developer learns about internal errors and crashes without it; the switch is in the same menu.
