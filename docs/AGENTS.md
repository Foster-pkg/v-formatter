# AGENTS.md — правила работы с репозиторием V-Formatter

Инструкции для ИИ-агентов, работающих с этим проектом. Полный обзор — в `PROJECT_MAP.md`, эксплуатация — в `OPERATIONS.md`.

## Что это

**V-Formatter** (`VFormatter`) — Windows GUI-приложение (PySide6) для склейки видео
через FFmpeg. Пользователь распаковывает релизный ZIP (свой Python, зависимости, FFmpeg) и
запускает `VFormatter.exe` — отдельная установка не нужна; обновления ставит само приложение.
Те же файлы есть и в MSI: он ставит их в `%LOCALAPPDATA%\Programs\V-Formatter` без прав
администратора, дальше это та же установка.
Разработка — в окружении uv, в репозитории нет ни Python, ни Git. План —
[ROADMAP.md](ROADMAP.md).

## Структура (кратко)

```
src/vformatter/   — весь код приложения одним пакетом (python -m vformatter)
  app.py           — main(): порядок старта, ничего не делается при импорте модулей
  core/            — настройки (settings.py, pydantic-settings), SQLite-реестры,
                     модель/метаданные видео, конкатенатор, логи, контекст,
                     перехват необработанных ошибок (errors.py)
  processes/       — обёртка ManagedProcess над subprocess (состояния, таймауты,
                     чтение stdout/stderr, исключения)
  threads/         — executor: очередь + пул процессов, мост Qt-событий
                     (ProcessFinishedEvent), планировщик
  workers/         — бизнес-воркеры: ScanWorker / ConcatWorker поверх executor'а,
                     FFProcess, DvrConcatProcess (склейка записей DVR 264DV)
  ui/              — MainWindow + виджеты-менеджеры (каждый виджет = *Manager),
                     i18n, guide.py — окно руководства
  updates/         — ReleaseUpdater (релизный ZIP), DevelopmentUpdater (клон: только
                     показывает релизы), mode.py — устройство установки и контракт запуска
  reporting/       — отчёты об ошибках в GlitchTip (sentry-sdk), включены по умолчанию:
                     без Qt и БД; выбор — db/reporting.json (ERROR_REPORTING.md)
  locales/         — JSON-локали (ru_RU — полный, en_US — заготовка)
  media/icons/     — иконки
tests/             — pytest (см. «Как запускать и проверять»)
docs/guide/        — руководство пользователя по языкам (ru_RU/index.md и страницы):
                     сборка кладёт его в пакет, окно показывает (ui/guide.py)
packaging/launcher/ — VFormatter.exe: C-лаунчер (python3.dll папки версии в своём процессе),
                     манифест; контракт запуска — updates/mode.py
packaging/msi/     — vformatter.wxs: per-user MSI (WiX 7) из папки версии
scripts/           — сборка: build_package.py (wheel, sdist), build_app_zip.py (ZIP),
                     build_launcher.py (VFormatter.exe, zig cc), build_msi.py (MSI)
.config/dotnet-tools.json — WiX как локальный инструмент dotnet (dotnet tool restore)
binaries/          — ffmpeg.exe / ffprobe.exe (Git LFS)
db/, logs/, .env   — данные, логи и настройки запуска из клона, в git не попадают
```

## Жёсткие правила (red lines)

- **НЕ читать/не коммитить** секреты: `.env` (может держать `app.updates__github_token`),
  `*.pem`, ключи.
- **Токен не попадает в лог:** не логировать заголовки запросов и настройки целиком, не
  включать `diagnose=True` у sink'ов loguru — значения переменных в traceback выдают токен
  (камень 53 в PROJECT_MAP).
- **DSN GlitchTip — только из секрета CI** (`GLITCHTIP_DSN` → `build.env` папки версии):
  не в код, не в git, не в лог (`src/vformatter/build.env` в `.gitignore`, в wheel не
  попадает). API-токен GlitchTip приложению не нужен и в репозиторий не попадает.
- **В отчёты об ошибках — ничего о пользователе.** События `vformatter.reporting` не несут
  текста лога и путей; новые теги и контексты — без имён каталогов и файлов; текст
  исключений, которые доходят до отчёта (необработанные, `logger.exception`), — без имён
  файлов пользователя: голое имя `scrub.py` не распознаёт. Интеграции SDK, которые сами
  ставят хуки или собирают breadcrumbs, не включать. Что и почему — ERROR_REPORTING.md;
  проверка — `tests/test_reporting.py`.
- **`binaries/*.exe` — Git LFS.** Не переписывать бинарники без явной просьбы.
- **Деструктивные операции** (удаление `db/`, `logs/`, перезапись
  пользовательских видео) — только с подтверждением пользователя.
- Тестируй GUI на копии БД: приложение пишет в `db/local.db` и на старте спрашивает версии у
  GitHub — для прогона окна собирай `MainWindow` с временным `Registry` и заглушкой апдейтера
  (`QT_QPA_PLATFORM=offscreen`, `QT_QPA_FONTDIR=C:\Windows\Fonts`), как `tests/test_startup.py`.
  Отчёты об ошибках в тестах — через транспорт-заглушку sentry-sdk (`tests/test_reporting.py`),
  не через настоящий DSN: отправка включена по умолчанию, и `ErrorReporting.start()` с ним
  отправляет события. То же при запуске клона или папки версии с DSN в `.env` или в
  окружении сборки (`VFORMATTER_REPORTING_DSN`): события уходят в проект — не собирать с
  DSN без нужды.

## Как запускать и проверять

- Окружение разработки — uv: `uv sync` (Python из `.python-version`, зависимости по
  `uv.lock`, pytest и pre-commit, пакет ставится editable), запуск — `uv run python -m
  vformatter -v`. Зависимость — правка `pyproject.toml` и `uv lock`; `uv.lock` коммитится.
- Проверить старт на временных данных, не трогая `db/`: переменные окружения
  `app.db__path=<tmp>\local.db`, `app.logging__file_path=<tmp>\logs\VFormatter.log`,
  `QT_QPA_PLATFORM=offscreen`, затем `uv run python -m vformatter -v`.
- Запуск как у пользователя: `uv run python scripts\build_app_zip.py --version 0.0.0`
  собирает папку версии в `build\app\` (нужны `git lfs pull` и сеть), её `VFormatter.exe`
  работает без распаковки; база и логи — в `build\app\`, `db/` репо не трогается. Обновление
  проверяется так же: распаковать ZIP во временную папку и вызвать `ReleaseUpdater._unpack`
  и `launch_updater` средой выполнения установки. Свои процессы останавливай по пути
  `VFormatter.exe` (процесс приложения называется так, а не `pythonw.exe`).
  `VFormatter.exe` при ошибке до старта Python показывает окно сообщения и ждёт: в
  автоматических проверках папка версии должна быть целой.
- MSI: `build_msi.py` берёт папку версии, которую не запускали. `build\app\` после запуска
  несёт базу, логи и, возможно, `.env` с токеном — её не удалять и не пересобирать ради
  MSI: собрать свою (`build_app_zip.build_stage(version, stage=BUILD_DIR / "msi-stage")`) и
  передать `--stage`. Установка MSI на машине — в профиль пользователя
  (`%LOCALAPPDATA%\Programs\V-Formatter`, `HKCU\Software\Foster-pkg\V-Formatter`, ярлыки в
  «Пуске» и на рабочем столе): перед проверкой убедиться, что там нет установки
  пользователя, после — `msiexec /x {ProductCode} /qn` и удалить оставшуюся папку со своими
  тестовыми данными. Окна установщика появляются на экране пользователя, и он может их
  нажать: проверять без окон (`/qn`; Repair — `REINSTALL=ALL REINSTALLMODE=ecmus /qn`, так
  его делает кнопка), а окна — только когда проверяются сами окна.
- **Тесты:** `uv run pytest -q -p no:cacheprovider` (так же в CI). Окна — offscreen: тесты
  сами ставят `QT_QPA_PLATFORM=offscreen` и `QT_QPA_FONTDIR`. e2e-тест 264DV кодирует видео
  ffmpeg из `binaries/` и пропускается без LFS-бинарника.
- Линтеры: pre-commit (black `-l 100`, isort profile=black, trailing-whitespace,
  end-of-file-fixer); вручную — `uv run pre-commit run --files <файлы>`. Хуки собираются на
  Python 3.14 (`default_language_version` в `.pre-commit-config.yaml`), git-хук запускает
  pre-commit из `.venv` (`uv run pre-commit install`; после пересоздания `.venv` — `uv sync`).
- Python-код: 3.14 (`.python-version`; в ZIP — embeddable 3.14.11, `scripts/build_app_zip.py`). Стиль: type
  hints, pydantic-модели для данных.
- Задача касается `.h264`/`.h265`, команд ffmpeg для склейки или времени записи в скане →
  сначала прочитай [DVR_264DV.md](DVR_264DV.md): такие файлы бывают контейнером DVR, а не
  сырым потоком.

## Соглашения кода

- Импорты — от пакета: `from vformatter.core...`, `from vformatter.ui...`. `sys.path` никто не
  правит: в клоне пакет ставит `uv sync` (editable), в ZIP `src` добавляет `._pth` среды
  выполнения (`..\src`).
- Контракт запуска версии (`updates/mode.py: launch_command`) и выбор версии в корне
  (`active_version_dir`, `start_active_version`; их зовёт `vformatter/__main__.py` до импорта
  Qt) не менять: каждая установка навсегда сохраняет их код из версии своего ZIP и
  запускает по нему все будущие версии. `packaging/launcher/vformatter.c` своей логики не
  имеет и тоже должен остаться таким: в корне установки он не обновляется. Его тексты —
  разделы `launcher` обоих каталогов (`locales/*.json`, без параметров); правило выбора
  языка и имя переменной `app.i18n__language` в нём не менять (I18N.md).
- Новый модуль Qt (`from PySide6.QtSvg import ...` и т. п.) — добавить его `.pyd`, `Qt6*.dll`
  и нужные плагины в `PYSIDE_KEEP` (`scripts/build_app_zip.py`): ZIP несёт только то, что там
  перечислено; `tests/test_build_app_zip.py` сверяет импорты с этим списком.
- `UpgradeCode` в `packaging/msi/vformatter.wxs` не менять (тест его закрепляет): MSI с
  другим кодом поставится рядом, а не поверх. Новая папка в папке версии (рядом с
  `python\`, `src\`, `binaries\`) — добавить её в `STAGE_ENTRIES` (`scripts/build_msi.py`)
  и в удаление (`util:RemoveFolderEx`) в `.wxs`; `tests/test_build_msi.py` сверяет одно с
  другим.
- При импорте модуля ничего не создавать и не менять (каталоги, окружение, `sys.path`, хуки,
  объекты настроек) — всё в `vformatter.app.main()`; это проверяет `tests/test_app_entry.py`.
- Конфигурация только через `vformatter/core/settings.py` (`load_settings()` в `main()`;
  pydantic-settings, env-префикс `app.`,
  вложенный разделитель `__`, файл `.env` в корне допустим). Не хардкодить пути.
- Все тексты UI — через i18n (`src/vformatter/locales/*.json`); новые строки добавлять в оба
  локали. Как должно быть устроено (языки, выбор языка, лаунчер, лог на английском) —
  [I18N.md](I18N.md); правя тексты, не уходить от него.
  `I18n.t(key, *args)` всегда делает `.format(*args)`: строку с `{}` бери с аргументами.
- Поведение окна изменилось (кнопки, статусы, порядок склейки, фильтр, обновление, файлы
  установки) — поправить руководство `docs/guide/<язык>/` всех языков: оно уходит в релиз и
  описывает окно пользователю. Ссылки — только на страницы той же папки языка, без якорей
  (`#…` в окне не работает); новая страница — ссылка на неё из `index.md` или раздела. Это
  проверяет `tests/test_guide.py`; сборка (`check_guide` в `build_app_zip.py`) сверяет, что
  пакет несёт руководство целиком.
- Внешние процессы — только через `processes.ManagedProcess` / `workers.process.FFProcess`,
  не через голый `subprocess`. `FFProcess` добавляет ffmpeg/ffprobe `-loglevel level+info` и
  берёт уровень строки из тега ffmpeg; свой `-v`/`-loglevel` в команде возвращает
  классификацию по словам-флагам.
- Модель данных — pydantic (`vformatter/core/models.py`); SQLite-доступ — через
  `vformatter/core/database.py`
  (Registry/TableRegistry, thread-local соединения, WAL).
- Коммиты: conventional commits (`feat(core): ...`, `bugfix(concat): ...`, `chore(...)`),
  как в истории. Ветка на задачу — см. skill branch-workflow; main не коммитить напрямую.

## Особенности, о которых легко забыть

- Клон (в корне нет ни `VFormatter.exe`, ни `python\pythonw.exe`) — режим `development`:
  приложение показывает релизы, но не ставит их (`DevelopmentUpdater`); клон обновляется
  через git и `uv sync`.
- Версия приложения — только в метаданных пакета (`importlib.metadata`,
  `read_package_version`): в клоне её ставит `uv sync` (hatch-vcs, из тега), в ZIP —
  `src\v_formatter-<версия>.dist-info` из wheel. Отдельного файла с версией нет. У
  пре-релиза в метаданных `1.3.1-rc1` (hatchling пишет версию, как её дали) или
  `1.3.1rc1`, в имени wheel — всегда `1.3.1rc1`: с тегом версию сравнивают только как
  версии (`same_version`, в сборке — `same_release`), не строками.
- БД `db/local.db` создаётся/мигрируется через `Registry.init()` + `on_startup` таблиц;
  схема версионируется кодом, alembic нет.
- Временные файлы — `settings.tmp_root` (`%TEMP%/VFormatter/`), у каждого запуска свой
  `run-<pid>-<hex>/` (`vformatter/core/run_temp.py`): не удаляй корень целиком — там могут быть файлы
  другой запущенной копии.
- Локаль по умолчанию `ru_RU` (`settings.i18n.default_locale`), язык берётся из Windows.
- Статус склейки в GUI — `concat_status(result)` по `ProcessResult.state` и коду выхода:
  стоп завершает ffmpeg (не `q`) и даёт KILLED/CANCELED → ⏹️, недописанный файл удаляется.
  Известные ловушки — раздел «Подводные камни» в [PROJECT_MAP.md](PROJECT_MAP.md).
- Репозиторий — `Foster-pkg/v-formatter` (публичный, с 2026-12-21), ветка `main`, объекты git —
  SHA-1 (репозиторий в формате SHA-256 не открывает Fork, им пользуется владелец). История до
  переезда сюда не перенесена: хэши коммитов в PROJECT_MAP и ROADMAP — из прежнего
  репозитория. Читать можно по HTTPS без входа; `push` по HTTPS ждёт входа в Git Credential
  Manager, поэтому пушить по SSH. Если `origin` — HTTPS-адрес, задать оба адреса:
  `git -c remote.origin.url=git@github.com:Foster-pkg/v-formatter.git -c remote.origin.pushurl=git@github.com:Foster-pkg/v-formatter.git push ...`
  (хук LFS `pre-push` делает `ls-remote origin` и без SSH-адреса в `url` ждёт входа по HTTPS).
