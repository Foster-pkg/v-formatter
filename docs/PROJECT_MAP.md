# PROJECT_MAP.md — карта проекта V-Formatter

> Обзор кодовой базы для людей и ИИ-агентов. Актуально на **2026-12-21**: `main` нового
> репозитория, релиз `v1.0.0` (`1ab27961`); код перенесён туда одним коммитом `5b3e0cd0`. Хэши коммитов и ветки ниже — из
> прежнего репозитория (раздел «Состояние веток»), в этом их нет.
> Правила работы агентов — [AGENTS.md](AGENTS.md), эксплуатация — [OPERATIONS.md](OPERATIONS.md),
> текущий план — [ROADMAP.md](ROADMAP.md), формат записей DVR — [DVR_264DV.md](DVR_264DV.md),
> замеры — [PERF_REPORT.md](PERF_REPORT.md), локализация — [I18N.md](I18N.md), отчёты об
> ошибках — [ERROR_REPORTING.md](ERROR_REPORTING.md).

## Назначение

**V-Formatter** — портативное Windows GUI-приложение (PySide6) для **склейки видео без
перекодирования** через FFmpeg: каждый подкаталог входной папки → один файл в выходной.
Плюс скан метаданных (ffprobe / заголовки DVR) и фильтр «время суток» по времени съёмки.
Записи регистраторов `264DV` (`.h264`/`.h265`) разбираются собственным демуксером и
собираются в MP4.

- Репозиторий: `https://github.com/Foster-pkg/v-formatter`, MIT, публичный. С 2026-12-21:
  ветка `main`; история, теги и релизы прежнего репозитория не перенесены.
- UI: русский (полный), английский — заготовка (`src/vformatter/locales/en_US.json`; в `Lang`
  её нет, интерфейс всегда русский). План двух полных языков, лаунчер включительно, —
  [I18N.md](I18N.md).
- Портативность: релизный ZIP несёт embeddable Python 3.14.11 с зависимостями из `uv.lock` и
  FFmpeg 8.0 (gyan.dev full build) — пользователь распаковывает его и запускает `VFormatter.exe`.
  Те же файлы ставит per-user MSI в `%LOCALAPPDATA%\Programs\V-Formatter` (ROADMAP, шаг 11).
  В репозитории нет ни Python, ни Git: разработка — в окружении uv.

## Состояние веток (2026-12-20)

Ветки, слитые в `master` прежнего репозитория по порядку (номер ветки упоминается у камней ниже):

| # | Ветка | Что | Камни |
|---|---|---|---|
| 1 | `fix/update-flow` | packaged-старт, `ReleaseUpdater` (тег из UI, SHA256SUMS, `versions/<тег>`, `current`/`update.pending`, откат), безопасный `GitUpdater`, `Run.cmd`, `cacert.pem` | 14, 16–21, 28–31, 35 |
| 2 | `fix/startup-threading` | виджеты только из GUI-потока (`GuiInvoker`), сообщения Qt в лог, `QT_FATAL_WARNINGS` не навязывается, кэш форматов обновляется | 11, 12 |
| 3 | `feature/github-token` | необязательный токен для закрытого репозитория (API, ассеты, git fetch) | 30 |
| 4 | `ci/release-pipeline` | LFS в CI по тегу, pytest в CI, один `SHA256SUMS`, ZIP без LFS-указателей | 15, 22 |
| 5 | `fix/concat-stop` | стоп = отмена: статус ⏹️, недописанный файл удаляется, процесс не остаётся | 2, 3, 33, 34 |
| 6 | `fix/time-filter-source` | фильтр времени выбирает из файлов каталога, окно через полночь | 4, 6, 13 |
| 7 | `fix/output-collisions` | все файлы с одинаковым номером, свои выходы и `list.txt` у одноимённых каталогов | 5, 6, 32, 36 |
| 8 | `fix/temp-and-shutdown` | свой временный каталог у каждого запуска, проверка места 264DV, чистый выход | 8–10 |
| 9 | `fix/log-noise` | уровень строк ffmpeg по его тегам, лог-панель пачками с лимитом | 7, 37 |
| 10 | `perf/scan-db-and-polling` | `synchronous=NORMAL`, ожидание выхода процесса без кванта сна | P3 |
| 11 | `docs/pitfalls-status` | карта, AGENTS, PLAN | — |
| 12 | `perf/scan-dvr-without-ffprobe` | 264DV в скане без ffprobe, нет вечного пересканирования, гонка «каталог готов», потерянный стоп | 38–41 |
| 13 | `docs/after-merge` | карта после слияния 1–12 | — |
| 14 | `perf/concat-copy-audio` | склейка копирует и звук (`-c copy`), запасной вариант с перекодированием | 42 |
| 15 | `perf/fast-directory-walk` | обход входной папки через `os.walk` | 43 |
| 16 | `fix/concat-list-quotes` | экранирование `'` в `list.txt` | 44 |
| 17 | `docs/perf-round-2` | карта после второго круга замеров, PERF_REPORT | — |
| 18 | `ci/version-from-tag` | версия только из тега (hatch-vcs, маркер ZIP), `_version.py` удалён, проверка `SHA256SUMS` в задаче release | 45, 46 |
| 19 | `docs/release-runbook` | раздел «Релиз» в OPERATIONS | — |
| 20 | `docs/releases-only-plan` | ROADMAP.md: только релизы, без вендоренной среды | — |
| 21 | `refactor/vformatter-package` | один пакет `vformatter`, `main()` без действий при импорте, необработанные ошибки в лог и окно, AppUserModelID | 47, 48 |
| 22 | `build/uv-dev-env` | окружение uv (`uv.lock`, `.python-version`), тесты в CI на uv, `PySide6-Essentials` | — |
| 23 | `build/runtime-from-ci` | ZIP со своей средой выполнения (embeddable Python + `uv.lock`), контракт запуска версии, `packaging/Run.cmd`, в CI из LFS только `binaries/` | 49, 50 |
| 24 | `chore/drop-vendored-runtime` | без `interpreters/`, `tools/`, `GitUpdater`, GitPython и `src/main.py`; клон — режим `development` (`DevelopmentUpdater`); `.env` в `.gitignore` | 51 |
| 25 | `build/python-3.14` | Python 3.14 в разработке, CI и ZIP (embeddable 3.14.11) | — |
| 26 | `build/slim-pyside6` | в ZIP от PySide6 только то, что нужно окну (`PYSIDE_KEEP`), проверка загрузки Qt в сборке; ZIP 183 МиБ | — |
| 27 | `chore/remove-dead-code` | убран неиспользуемый код — `run_in_thread_pool`, `ProcessStatistics`, `cancel`/`write_stdin`/`uid` процесса, методы `FormatRegistry` кроме `replace_all` и `list_all`, лишние методы исполнителей, исключения и ключ локали; `docs/PLAN.md` (выполнен) | — |
| 28 | `fix/wait-readers` | конец процесса ждёт потоки чтения, пока они не дочитают, а не 5 с | 50 |
| 29 | `chore/pre-commit-py314` | хуки pre-commit на Python 3.14, git-хук из `.venv` | 24 |
| 30 | `feature/vformatter-exe` | эта ревизия: `VFormatter.exe` (C-лаунчер, `zig cc`) в корне ZIP и в каждой версии вместо `Run.cmd`; выбор версии в корне — в Python (`start_active_version`); корень установки — по маркеру | 52 |

`W-7` — старый эксперимент, остался в прежнем репозитории. Как пушить — последний пункт
[AGENTS.md](AGENTS.md).

## Структура репозитория

```
packaging/launcher/     VFormatter.exe: C-лаунчер (python3.dll своей папки в своём процессе,
                        Py_Main с -m vformatter), манифест; значок и версия — при сборке
packaging/msi/          vformatter.wxs: per-user MSI (WiX 7) из папки версии; UpgradeCode не менять
.config/dotnet-tools.json  WiX 7 — локальный инструмент dotnet (dotnet tool restore)
src/
  vformatter/           весь код одним пакетом; версия — из git-тега (hatch-vcs)
    app.py              main(): настройки, лог, перехват ошибок, БД, AppUserModelID, Qt, окно
    __main__.py         python -m vformatter (его же запускает VFormatter.exe): в корне
                        установки сначала start_active_version, без импорта Qt
    core/               домен и инфраструктура (настройки, БД, модели, скан, склейка, 264DV,
                        фильтр времени, временные каталоги, место на диске, перехват ошибок)
    processes/          ManagedProcess — обёртка над subprocess
    threads/            исполнители процессов + мост в GUI (QEvent, GuiInvoker), планировщик
    workers/            бизнес-воркеры скана/склейки, FFProcess, DvrConcatProcess
    ui/                 MainWindow и виджеты-менеджеры, i18n, сообщения Qt → лог, окно ошибки
    updates/            ReleaseUpdater (packaged), DevelopmentUpdater, GitHub API, режим
    reporting/          отчёты об ошибках в GlitchTip (sentry-sdk), включены по умолчанию: без Qt и БД
    locales/ media/icons/  строки UI, иконки (ресурсы пакета)
tests/                  pytest, 264 теста (см. «Тесты, линтеры, CI»)
perf/benchmarks.py      бенчмарки (отчёт — docs/PERF_REPORT.md)
docs/                   документация (по-русски); docs/releases/<тег>.md — текст релиза
                        на GitHub (по-английски, для пользователей); docs/guide/<язык>/ —
                        руководство пользователя: сборка кладёт его в пакет
                        (vformatter/guide), окно показывает офлайн
scripts/                build_package.py (wheel/sdist), build_app_zip.py (папка версии в build/app и
                        релизный ZIP: embeddable Python + uv.lock); версия — --version;
                        build_launcher.py (VFormatter.exe: zig cc из группы dev uv.lock,
                        .ico из icon.png через Qt, версия в свойствах файла, тексты
                        из разделов launcher каталогов → messages.h);
                        smoke_wheel.py (проверка wheel в CI);
                        build_msi.py (MSI из папки версии: WiX, проверка ICE)
.github/workflows/ci.yml  lint, test (uv) → build (+ZIP, MSI, SHA256SUMS) → release по тегу v*
pyproject.toml  uv.lock  .python-version   зависимости и окружение разработки (uv sync)
binaries/               ffmpeg.exe, ffprobe.exe (Git LFS, ~190 МБ каждый)
db/  logs/  .env        данные пользователя (в .gitignore); в packaged-режиме — в корне
                        установки, общие для всех версий; в logs/ лежит неверсионируемый TODO.md
```

## Запуск и жизненный цикл

Установка: `VFormatter.exe` корня загружает `python\python3.dll` своей папки и вызывает
`Py_Main` с `-m vformatter` (`._pth` среды выполнения добавляет `..\src`) →
`vformatter.__main__`: в корне установки `start_active_version` откатывает неподтверждённую
версию (`update.pending`) и, если `current` называет другую, запускает её по контракту
`updates/mode.py: launch_command` (её `VFormatter.exe`) и выходит → `vformatter.app.main()`.
В окружении uv — `python -m vformatter` (режим development, без выбора версии). При импорте модулей ничего не создаётся (проверяет `tests/test_app_entry.py`).
`main()`:
1. `parse_args(argv)`, `load_settings()` — `.env` корня установки, каталоги логов и БД;
2. `startup()` — loguru (`<корень установки>/logs/VFormatter.log`, 10 МБ / 30 дней / gz);
   `install_error_logging()` — `sys.excepthook`/`threading.excepthook` в лог, `faulthandler` в
   `logs/crash.log`; `create_reporting()` + `start_reporting()` — если в сборке есть DSN
   (`build.env`) и `.env` не запрещает: sink loguru для отчётов, SDK — если пользователь не
   выключил отчёты (`db/reporting.json`; нет файла — включены);
3. `RunTempDir(settings.tmp_root)` — свой `run-<pid>-<hex>\` с открытым `.lock`; каталоги
   упавших запусков удаляются (`core/run_temp.py`);
4. `Registry(db/local.db, …)`, затем `run_app()`: `VideoMetaProcessor`, `VideoConcatenator`,
   `detect_install_mode()` (маркер → `ReleaseUpdater` с версией из маркера, иначе
   `DevelopmentUpdater` с версией пакета — показывает релизы, не ставит их),
   AppUserModelID, обработчик сообщений Qt, `QApplication` с именем приложения, `MainWindow`,
   окно необработанных ошибок, после показа окна — вопрос об отчётах (один раз) и отчёт о
   падении прошлого запуска из `crash.log` (`settle_reporting`), `updater.confirm_startup()`,
   `app.exec()`;
5. в `finally`: `registry.close()`, удаление своего временного каталога; возвращает код выхода.

`MainWindow.__on_startup`: метаданные UI и кэш форматов — синхронно в GUI-потоке; в
`QThreadPool` — `ffmpeg -formats` (обновляет кэш, если список изменился) и версии; результаты
возвращаются в GUI через `GuiInvoker`. Каждые 30 с — сохранение метаданных (`TaskScheduler`).
Обновление готовится только по выбору пользователя.

CLI: только `-v/--verbose` (DEBUG). Wheel ставит GUI-скрипт `v-formatter` →
`vformatter.app:main`; ffmpeg он не несёт (`binaries/` — рядом с `src/` версии).

## Потоки данных

```
UI: ScanManager / ConcatManager (BaseWorkerProcessingManager, GUI-поток)
  │   AppContext: metadata (каталоги, формат, фильтр), concat_structure, очереди
  ▼
workers: ScanWorker ─────────────► ProcessPoolExecutorThread (пул до max(cpu*2,32))
         ConcatWorker ───────────► ProcessQueueExecutorThread (по одному)
  ▼                                    │ p.run() в потоке исполнителя
processes: ManagedProcess / FFProcess / DvrConcatProcess
  ▼                                    │ ProcessFinishedEvent (QEvent User+1) → MainWindow.event
binaries: ffprobe.exe / ffmpeg.exe
```

**Скан:** `collect_data_dirs` (`os.walk` в GUI-потоке — без stat на файл; суффикс должен заканчивать имя; порядок — по числу в
начале имени, затем остальные, имя разрешает равенство; группировка по родительскому каталогу)
→ файлы без актуальной записи (`files_to_scan`, один запрос на каталог) → `ProbeProcess` на
каждый в пуле: у `264DV` время из заголовка без запуска ffprobe, у остальных — ffprobe →
`VideoRegistry.upsert` (commit на файл, WAL + `synchronous=NORMAL`). Итог каталога (✅/❌/⏹️) и
строка-сводка в логе — ровно один раз, под блокировкой.

**Склейка:** файлы каталога из `concat_structure`; при включённом фильтре времени (по
умолчанию **включён**, 00:00–23:59) из них остаются те, у кого актуальная запись в БД
(`VideoRegistry.get_many`, mtime/size совпадают) и время начала в окне (`core/time_filter.py`,
окно через полночь допустимо), порядок — по времени начала. Файлы без записи пропускаются с
предупреждением. Результат — `<выход>/<имя каталога>/`, у одноимённых каталогов — путь от
входной папки через « - ». Дальше:
- обычные форматы и сырые Annex B: свой `list.txt` + `ffmpeg -f concat -safe 0 -c copy`
  (`ConcatProcess`; если контейнер не принимает звук — повтор с `-c:v copy`, звук в AAC),
  результат `<каталог>.<ext исходника>` (`.h265` → мультиплексор `hevc`);
- `264DV`: `DvrConcatProcess` — проверка места, демукс в `video.es`/`audio.raw` (во временном
  каталоге или рядом с результатом) → `ffmpeg -r <fps> … -bsf:v setts … -c:a aac` →
  `<каталог>.mp4` (подробно — DVR_264DV.md).

Статус в GUI (`concat_status`): ✅ успех (FINISHED и код 0), ⏹️ остановлено (KILLED/CANCELED,
недописанный файл удалён), ❌ ошибка.

## Карта модулей

### src/vformatter/core
| Файл | Роль |
|---|---|
| `settings.py` | pydantic-settings: env-префикс `app.`, разделитель `__`, `.env` в корне установки. `INSTALL_ROOT` (`find_install_root`): там `db/`, `logs/`, `.env`; программа — `binaries/` в папке версии (`APP_DIR`), ресурсы — в пакете (`PACKAGE_DIR`). `load_settings()` — в `main()`, не при импорте. `tmp_root` (`%TEMP%\VFormatter`), `updates.*` (`insecure`, `github_token`), `~/.local/share/VFormatter`. Origin зашит (`Foster-pkg/v-formatter`). |
| `database.py` | `Registry` (thread-local sqlite3, WAL, `synchronous=NORMAL`) + `VideoRegistry` (`upsert`, `get_by_path`, `get_many` чанками по 500), `MetadataRegistry` (настройки UI одним JSON), `FormatRegistry` (кэш `ffmpeg -formats`, `replace_all`). Миграций нет — DDL в `on_startup`. |
| `models.py` | pydantic: `VideoMetaModel` (`processed_at` — `default_factory`), `MetadataModel` (формат по умолчанию `mov,mp4,…`), `TimeFilterModel`, `VideosStructureModel`, `VideoFormat`, `VersionsInfoModel`. |
| `meta.py` | `VideoMetaProcessor`: `probe_process` → `ProbeProcess` (264DV — по заголовку, иначе ffprobe `-v quiet`, `format=duration:format_tags=creation_time`, таймаут 30 с), кэш по mtime/size (`need_update`, `files_to_scan`; без длительности пересканируются только 264DV), `parse_dvr_header`, `parse_video_info` (fallback на mtime для сырых потоков, известная длительность сохраняется). |
| `concatenator.py` | `VideoConcatenator`: `collect_data_dirs`, `destination_names`, `make_source_list_file` (свой каталог на вызов), `concat_files` (`-y`, `RAW_MUXERS`), `make_dvr_concat_process`, `prepare_run`. |
| `dvr.py` | 264DV: `decode_dvr_datetime`, `read_dvr_header`, `demux_dvr_files` (пересинхронизация, отброс кадров до I-кадра, выравнивание G.711), `build_dvr_ffmpeg_args`. |
| `time_filter.py` | `select_by_time_of_day`, `in_time_window` (минуты, включительно, через полночь), `is_record_current`. |
| `run_temp.py` | `RunTempDir` (каталог запуска с `.lock`), `remove_stale_run_dirs`. |
| `disk_space.py` | `pick_work_root`: где хватает места под временные файлы и результат (запас 5 % + 64 МиБ). |
| `utils.py` | `get_supported_formats` (+ `h264`/`h265`), `parse_args`, `startup`. |
| `context.py` | `AppContext` (глобальное состояние UI) и `ProcessesInfrastructureContext`. |
| `logs.py`, `helpers.py`, `mixins.py` | loguru-sink'и (`diagnose=False`: значения переменных в traceback выдали бы токен, камень 53); `MetadataHelper` (load/save настроек); `ReprMixin`. |
| `errors.py` | `install_error_logging`: необработанные исключения (`sys.excepthook`, `threading.excepthook`) в лог, `faulthandler` в `crash.log`; `add_error_reporter` (окно ошибки). |

### src/vformatter/reporting
Отчёты об ошибках в GlitchTip (протокол Sentry), подробно — [ERROR_REPORTING.md](ERROR_REPORTING.md).
| Файл | Роль |
|---|---|
| `client.py` | `ErrorReporting`: выбор пользователя (`enabled` — включено, пока не выключили; `chosen` — уведомление показано или галочку трогали; `set_enabled`), `start` (SDK — только пока включено, без своих интеграций-хуков и breadcrumbs, `attach_stacktrace=False`), `log_sink` (запись ERROR+ с исключением → событие; текст записи не уходит, только место), `capture_exception` (каждый вид раз за запуск, ≤ 20, без ошибок сети), `report_crash_log` (новая часть `crash.log`). |
| `scrub.py` | `PathScrubber`: папки приложения → `<app>`/`<data>`/`<temp>`, другие абсолютные пути → `<path>`; `scrub_event` — `before_send`: без `server_name`, `user`, `request`, breadcrumbs, переменных кадров. |
| `state.py` | `ReportingState` в `db/reporting.json`: `enabled` (`null` — не выбирал, отправка включена; нечитаемый файл — выключена) и сколько байт `crash.log` уже отправлено; запись через временный файл. |

### src/vformatter/processes
`ManagedProcess`: состояния `ProcessState` (стоп: CREATED → CANCELED, STARTING/RUNNING →
KILLED); `_execute()` ждёт выход процесса (`ProcessRunner.wait_for_exit`), каждые 50 мс
проверяя стоп и таймаут, и сам завершает процесс, если вышел по ним; хук `_after_execute`.
Строки stdout/stderr читаются потоками (`ProcessOutputReader`); уровень строки —
`_classify_line` (по умолчанию ERROR при слове-флаге «error/failed/…» целым словом).
`ProcessRunner` — Popen (text, `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`), `stop()`:
terminate → ожидание → kill. `utils.py`: `with_level_tags`, `split_level_tag`.

### src/vformatter/threads
`ProcessQueueExecutorThread` (склейка, по одному), `ProcessPoolExecutorThread` (скан, пул),
`ProcessManagerThread` (асинхронные стопы, в т. ч. процессов в STARTING),
`ProcessFinishedEvent`. `manage.py`: `Runnable` (логирует исключения), `GuiInvoker` (вызов в
GUI-потоке через сигнал), `TaskScheduler`.

### src/vformatter/workers
`processing_workers.py`: `ScanWorker` (итоги файлов `ItemScan`, статус каталога `scan_status`),
`ConcatWorker` (фильтр времени — `_get_target_files`); стоп обоих не смотрит на RUNNING —
останавливаются и стартующие, и ждущие в очереди пула процессы.
`process.py`: `FFProcess` (ffmpeg с `-hide_banner -loglevel level+info`, уровень строки — по
тегу ffmpeg, stdout — DEBUG; стоп = terminate; неуспех удаляет `result_file`),
`DvrConcatProcess` (место → демукс → ffmpeg, стоп в обеих фазах). `task_worker.py`
(периодические задачи), `prepare_update_worker.py` (`UpdaterProtocol`, `PrepareUpdateWorker`:
сигналы `prepared`/`failed`, `prepare_update(tag)` + `cleanup()`).

### src/vformatter/ui
`main_window.py` (сборка менеджеров, `__on_startup`, обработка `ProcessFinishedEvent`,
`concat_status`), `widgets/*` — по менеджеру на виджет (каталоги, формат, фильтр времени,
очередь с чекбоксами, прогресс, таймер, лог — `QPlainTextEdit` с лимитом 5000 строк,
версия/обновление, ссылки «Руководство», GitHub и «Обратная связь»), `guide.py`
(`find_guide`: копия `docs/guide` в пакете, в клоне — сам `docs/guide`; `GuideDialog` —
`QTextBrowser` с Markdown страниц, переходы между ними, без сети), `i18n.py`,
`qt_messages.py` (сообщения Qt → loguru с префиксом `[Qt]`), `error_dialog.py`
(`ErrorDialog`: необработанная ошибка любого потока — окно «Внутренняя ошибка» в GUI-потоке,
по одному за раз), `reporting.py` (уведомление об отчётах при первом запуске, `settle_reporting`). В сборке с
отчётами «Обратная связь» — меню: страница GitHub и галочка «Отправлять отчёты об ошибках».

### src/vformatter/updates
| Файл | Режим | Суть |
|---|---|---|
| `mode.py` | — | `packaged` (папку можно запустить по `launch_command`) / `development` (всё остальное: клон, wheel); устройство установки и папки версии; `launch_command` — контракт запуска версии, `active_version_dir`/`start_active_version` — выбор версии в корне (не менять: код корня у установки навсегда); `find_install_root` (корень — папка версии над `versions\`); версия из метаданных пакета: `read_package_version` (своя), `read_version` (другой папки версии) |
| `github.py` | — | GitHub API (теги релизов, последний релиз; 404 = нет релизов или закрытый репозиторий без токена), заголовки с необязательным токеном |
| `release_updater.py` | packaged | `DevelopmentUpdater` (development) — те же версии, `prepare_update`/`launch_updater` отказывают. `ReleaseUpdater` — GitHub Releases: ассет `vformatter-*.zip` + `SHA256SUMS` (без сумм — отказ, кроме `app.updates__insecure`), распаковка в `versions/<тег>` (нужен `VFormatter.exe` или `python\pythonw.exe`), запуск по `launch_command`, `current` + `update.pending`, подтверждение старта, откат, чистка старых версий |

## Данные и артефакты

| Путь | Что | В git |
|---|---|---|
| `db/local.db` (+wal/shm) | метаданные видео, настройки UI, кэш форматов | нет |
| `db/reporting.json` | включены ли отчёты об ошибках (выбор пользователя), сколько `crash.log` отправлено | нет |
| `src/vformatter/build.env`, `reporting-ca.pem` | в папке версии релизной сборки: DSN GlitchTip из секрета CI и CA его сертификата | нет (.gitignore) |
| `logs/VFormatter.log*` | лог loguru (строки ffmpeg/ffprobe с их уровнем) | нет |
| `logs/crash.log` | трассировки падений Python/Qt (`faulthandler`); обычно пустой | нет |
| `%TEMP%\VFormatter\run-<pid>-<hex>\` | `list.txt`, временные потоки 264DV; у каждой запущенной копии свой, удаляется на выходе | — |
| `<результат>\<имя>-<hex>.vformatter-tmp\` | потоки 264DV, если на диске `%TEMP%` нет места; удаляется после склейки | — |
| `~/.local/share/VFormatter/` | `updates/` (скачанное); `tools/` — копия PortableGit от версий до 1.3, не нужна | — |
| `versions/<тег>/`, `current`, `update.pending` | версии из обновлений в корне релизной установки | — |
| `%LOCALAPPDATA%\Programs\V-Formatter\` | установка из MSI (как распакованный ZIP); `HKCU\Software\Foster-pkg\V-Formatter` — её пути для удаления | — |
| `dist/`, `build/`, `.lfs-assets-id` | артефакты сборки; `build/app/` — папка версии (запускается как есть), `build/cache/` — архив встраиваемого Python, `build/msi/` — расширение WiX и промежуточные файлы MSI | нет (.gitignore) |

## Зависимости

`pyproject.toml` (hatchling + hatch-vcs) и `uv.lock`: PySide6-Essentials 6.11.1 (QtCore, QtGui,
QtWidgets — других модулей Qt код не использует), pydantic 2.13, pydantic-settings 2.14,
loguru 0.7.3, requests 2.34, humanize 4.15, packaging 26.2, python-dotenv 1.2.2,
sentry-sdk 3.1 (отчёты об ошибках; +1,6 МБ к ZIP); dev —
pytest, pre-commit. Python 3.14 (`.python-version`, `requires-python`); ZIP несёт ровно
`uv.lock` без dev-группы на embeddable Python 3.14.11 (сборки для Windows у 3.14 выходят до
октября 2027); PySide6 в нём урезан до QtCore, QtGui, QtWidgets и плагинов окна
(`PYSIDE_KEEP` в `scripts/build_app_zip.py`, 42 МиБ вместо 207).
FFmpeg/ffprobe 8.0 full build (есть libx264/libx265 — используются тестами).

## Тесты, линтеры, CI

- **Тесты:** `tests/` (pytest, 264 шт.): скан (`test_scan.py`), склейка с копированием
  звука и экранированием путей, 264DV (e2e кодирует видео ffmpeg из `binaries/` и
  пропускается без LFS-бинарника), сырые форматы и порядок склейки, фильтр времени, стоп,
  временные каталоги и место, уровни логов и лог-панель, обновления (ReleaseUpdater,
  DevelopmentUpdater, выбор версии в корне), `VFormatter.exe` (собирается `zig cc` и
  запускается в поддельной папке версии с Python теста), старт окна (offscreen), сборка ZIP,
  MSI (версия, стадия, `UpgradeCode`, что ставит и что удаляет `.wxs`; сам WiX в тестах не
  запускается), руководство (ссылки страниц, поиск, окно и кнопка, копия в сборке), версия
  wheel и sdist, точка входа и перехват ошибок, горячие пути скана, отчёты об ошибках
  (`test_reporting.py`: настоящий sentry-sdk с транспортом-заглушкой — включено по умолчанию и выключение, уведомление, очистка путей,
  лимиты, `crash.log`, меню; `build.env` — в `test_build_app_zip.py`). Запуск — `uv run pytest` (AGENTS.md).
- **pre-commit:** black `-l 100`, isort `--profile black`, whitespace/EOF/yaml/large-files;
  окружения хуков — на Python 3.14 (`default_language_version`), git-хук — из `.venv`.
- **CI** (`.github/workflows/ci.yml`, windows-latest): lint и test (`uv sync --locked`, `uv run
  pytest`, offscreen) → build (wheel, sdist; ZIP, MSI и `SHA256SUMS` — только с ffmpeg из LFS,
  т. е. по тегу или вручную; среду ZIP ставит uv из `uv.lock`, MSI собирает WiX из
  `.config/dotnet-tools.json` на .NET SDK образа; по тегу версия всех файлов —
  из тега) → release по тегу `v*`. Как выпускать —
  OPERATIONS.md, «Релиз».

## Подводные камни

Отмечено, где проверено: (лог) — видно в `logs/VFormatter.log`, (код) — по коду,
(запуск) — воспроизведено. Номер ветки — из таблицы «Состояние веток»; ✅ — исправлено там.

### Обработка видео

1. ✅ **264DV — не сырой поток** (`340b5de6`, в master): склейка шла как raw h264/hevc — сотни
   `Failed to parse header of NALU`, неверный fps, аудио внутри видео. См. DVR_264DV.md.
2. ✅ (5) **Остановленная склейка помечалась «готово»:** ffmpeg после `q` выходил с кодом 0,
   недописанный файл оставался (запуск). Теперь стоп = terminate, статус ⏹️, файл удаляется.
3. ✅ (5) **Стоп и таймаут не завершали процесс** — ffmpeg/ffprobe оставались «сиротами»
   (запуск). Теперь `_execute` сам завершает процесс, `ProcessRunner.stop` доходит до kill.
4. ✅ (6) **Фильтр времени брал файлы из БД** (`LIKE '<каталог>/%'`): терял файлы без скана,
   склеивал удалённые и файлы вложенных подкаталогов, `_`/`%` в имени работали как шаблоны.
   Теперь — файлы каталога + их актуальные записи; без записи — пропуск с предупреждением.
5. ✅ (7) **Коллизия выходных имён:** одноимённые каталоги в разных ветках перезаписывали
   результат друг друга. Теперь выходная папка — путь от входной через « - ».
6. ✅ (6, 7) **Порядок склейки** без индекса — порядок обхода ФС, при фильтре и равном времени —
   произвольный. Теперь имя (без учёта регистра) и исходный индекс разрешают равенства.
7. ✅ (9) **ERROR по подстроке и тормозящий лог:** строка с «error» где угодно (в т. ч. в пути)
   шла как ERROR; `QTextEdit.append` на каждую строку замораживал GUI (20 000 строк — 1.3 с).
   Теперь уровень — по тегу ffmpeg, панель — пачками раз в 100 мс, не больше 5000 строк.
8. ✅ (8) **Временные потоки 264DV** ≈ размеру входа писались на системный диск без проверки.
   Теперь место проверяется до демукса, при нехватке в `%TEMP%` — рядом с результатом.
9. ✅ (8) **Общий `%TEMP%\VFormatter`:** выход одной копии удалял файлы другой, занятый файл
   ронял выход. Теперь у запуска свой каталог, упавшие чистятся по `.lock`.
10. ✅ (8) **`logger.error("… {d}", exit_code)`** бросал `KeyError` при ненулевом коде — БД не
    закрывалась, `%TEMP%` не чистился. Теперь `{}` и чистка в `finally`.
11. ✅ (2) **Виджеты трогались не из GUI-потока** при старте, `QT_FATAL_WARNINGS=1` ронял
    приложение на любом предупреждении Qt (запуск: шрифты offscreen, «inconsistent changes»),
    исключения `Runnable` терялись.
12. ✅ (2) **Кэш форматов в БД** заполнялся один раз — теперь обновляется при расхождении.
13. ✅ (6) `VideoMetaModel.processed_at` вычислялся при импорте — одно время у всех записей.

### Обновления и релизы

14. ✅ (1) **Релизный ZIP падал при старте:** `resolve(True)` пути к PortableGit, которого в ZIP
    нет; безусловный импорт GitPython (запуск).
15. ✅ (4) **CI без LFS:** в ZIP попали бы LFS-указатели вместо ffmpeg/ffprobe. Теперь LFS по
    тегу с кэшем, `build_app_zip.py` отказывается упаковывать указатели.
16. ✅ (1, 4) **Выбор ассетов:** брался первый архив (мог быть sdist) и последний `.sha256`.
    Теперь ровно один `vformatter-*.zip` и строка из `SHA256SUMS`.
17. ✅ (1) **`ReleaseUpdater` без `cleanup()`** → `AttributeError` при подготовке.
18. ✅ (1) **Подготовка обновления на каждом старте:** скачивание всего ZIP или robocopy +
    fetch у `GitUpdater` (лог). Теперь только по выбору пользователя.
19. ✅ (1) **Выбранная версия не доходила до `ReleaseUpdater`** — готовилась последняя.
20. ✅ (1) **Активация не работала:** переименование работающего каталога, `Run.cmd` не читал
    `current`, новый код запускался старым интерпретатором, откат не вызывался.
21. ✅ (1) **`GitUpdater`:** `shell=True`; `git switch -fqd` выбрасывал локальные правки.
    Теперь проверка чистоты дерева, команды без shell, ошибки поднимаются.
22. ✅ (4) sdist `artifacts` с несуществующими путями; `dist/` не в `.gitignore`.
45. ✅ (18) **Wheel и sdist релиза получали версию из `_version.py`, а не из тега:** CI звал
    `python -m build` напрямую, а `build_package.py` вычислял текст с версией, но не
    записывал его (код). Теперь `_version.py` нет: версию wheel и sdist даёт git (hatch-vcs),
    CI передаёт номер тега обоим скриптам сборки, `build_package.py` падает, если имена
    файлов не с ним.
46. ✅ (18) **Первый релиз упал бы на проверке `SHA256SUMS`:** `sha256sum` Git Bash пишет
    `<хеш> *<имя>`, задача release искала ` vformatter-…zip` (запуск в Git Bash). Теперь
    проверяется ZIP именно этого тега, в обоих видах строки.
47. ✅ (21) **Ошибка в обработчике Qt пропадала:** исключение в слоте уходит в `sys.excepthook`,
    а у `pythonw` нет stderr — ни строки в логе, ни сообщения, приложение работает дальше
    (запуск). Теперь — лог `Unhandled exception` и окно «Внутренняя ошибка»; падения
    Python/Qt — `logs/crash.log`.
48. ✅ (21) **Действия при импорте:** `main.py` менял `sys.path` и окружение, `settings.py`
    создавал объект настроек и каталоги логов и БД при импорте модуля (код). Теперь всё в
    `vformatter.app.main()`.
49. ✅ (23) **Устройство версии было бы заморожено первым релизом:** корневой `Run.cmd`
    установки не обновляется, а он искал `interpreters\windows\python-*` и `src\main.py` —
    любая перестройка папки версии сломала бы старые установки (код). Теперь контракт
    минимальный и с заделом на исполняемый файл: `VFormatter.exe`, иначе
    `python\pythonw.exe -m vformatter` (`launch_command`, `packaging/Run.cmd`); ZIP —
    237 МиБ вместо 398.
50. ✅ (28) **`ManagedProcess._wait_readers` ждал лишние 5 с:** если поток чтения не дочитал до
    EOF к выходу процесса, цикл ждал `finished and stopped`, а `stopped` на этом пути никто не
    ставит; кроме того, `return` вместо `continue` пропускал второй поток (и в
    `_stop_readers`). `test_perf_paths.py::test_stop_and_timeout_still_end_a_waiting_process`
    падал примерно 3 раза из 5, тесты шли 19,7 с вместо 6,9 (запуск). Теперь `join` потоков с
    общим сроком 5 с.
51. ✅ (24) **`.env` не был в `.gitignore`:** в нём может лежать
    `app.updates__github_token`, и `git add -A` закоммитил бы токен (код). Правило «только
    конкретные файлы» держалось ради вендоренных каталогов; теперь `.env` игнорируется.
52. ✅ (30) **Корень установки узнавался по `Run.cmd`:** `find_install_root` версии из
    `versions\` искал его рядом с `versions\`; в установке с `VFormatter.exe` версия приняла
    бы свою папку за корень — своя база и логи, обновления мимо `current` (код). Теперь
    корень — папка версии над `versions\` (её можно запустить: `launch_command`).
53. ✅ (30) **Токен GitHub попадал в лог:** у sink'ов loguru был `diagnose=True`, и
    `logger.exception` после сетевой ошибки обновления (`PrepareUpdateWorker`, обработчики
    необработанных ошибок) печатал значения переменных кадров `requests` — заголовки с
    `Authorization: Bearer <токен>` (запуск). Теперь `diagnose=False` у обоих sink'ов, а
    сообщение о 404 токен не упоминает; `test_updates.py::test_token_stays_out_of_logs`.
    `diagnose=True` не возвращать.
54. ✅ (30) **Версия и «установка» держались на своём маркере `VFORMATTER_INSTALL_MODE`:**
    файл с версией в корне папки версии; апдейтер сам писал в него тег после распаковки и
    сам же по нему проверял, что поставил нужное, — версию внутри архива не проверял никто
    (код). Теперь версия — метаданные пакета: сборка ставит wheel приложения в `src\`,
    приложение читает `importlib.metadata`, как в клоне. Апдейтер отказывается ставить
    архив, в котором другая версия, чем у тега; «установка» — папка, которую можно
    запустить. Пре-релиз: в метаданных `1.3.1-rc1` или `1.3.1rc1`, у тега `v1.3.1-rc1` —
    сравнение через `same_version` (PEP 440), строками нельзя.
55. ✅ (54) **Сборка `v1.3.1-rc1` остановилась на своей же проверке версии:**
    `check_version` ждал нормализованную версию из имени wheel (`1.3.1rc1`), а hatchling
    пишет в метаданные версию как есть (`1.3.1-rc1`), и приложение называло себя так
    (запуск). Теперь сборка сравнивает версии по PEP 440 (`same_release`).

### Найдено при исправлении

28. ✅ (1) **`finished = Signal()` в подклассе `QThread`** не заменяет встроенный `finished`:
    `PrepareUpdateWorker` сообщал «готово» и после ошибки (запуск). Сигналы — `prepared`/`failed`.
29. ✅ (1) **Нет `certifi/cacert.pem`** во вендоренном интерпретаторе (`*.pem` в `.gitignore`):
    любой HTTPS-запрос обновлений падал «Could not find a suitable TLS CA certificate bundle»
    (лог: 29 раз). Файл добавлен, совпадает с хешем из `RECORD` certifi 2026.5.20.
30. ✅ (1, 3) **Репозиторий закрытый:** анонимно API отвечает 404 — версии не видны никогда.
    Решение владельца: репозиторий открытый; для закрытого остаётся необязательный
    `app.updates__github_token` (камень 53).
31. ✅ (1) В релизный ZIP не проставлялась версия (`_version.py`) — теперь из тега.
32. ✅ (7) **Файлы с одинаковым числом в начале имени** (`001_a`/`001_b`, записи DVR по дате
    `20261202_0755`/`20261202_0800`) получали один ключ — склеивался только последний.
    Суффикс мог стоять в середине (`002.mp4.part`), список игнора не действовал на такие файлы.
33. ✅ (5) `ProcessRunner.stop` начинал с CTRL_C_EVENT, который процесс без консоли в своей
    группе не получает.
34. ✅ (5) Стоп процесса в состоянии STARTING игнорировался исполнителем — процесс запускался.
35. ✅ (1) `Run.cmd` не знал о версиях: теперь читает `current`, откатывает неподтверждённую.
36. ✅ (7) **Одноимённые каталоги делили `list.txt`:** все списки пишутся до первого ffmpeg,
    результат camA собирался из файлов camB.
37. ✅ (9) JSON ffprobe (stdout) писался в лог-панель уровнем INFO — несколько строк на каждый
    файл скана.
38. ✅ (12) **ffprobe на записях 264DV впустую:** скан запускал его на каждый файл и выбрасывал
    ответ (время — из заголовка). На записях пользователя — 0.2–5.2 с на файл (лог
    2026-12-19 00:26), заголовок — 0.04 мс.
39. ✅ (12) **Вечное пересканирование:** запись без длительности пересканировалась при каждом
    скане — сырые потоки (длительности нет никогда) и MP4 без `creation_time` шли в ffprobe
    всякий раз. Теперь так пересканируются только старые записи 264DV.
40. ✅ (12) **Гонка «каталог готов»:** два последних файла, завершившиеся одновременно, оба
    присылали «готово» → менеджер запускал два каталога сразу, второй `start()` стирал прогресс
    первого (зависал в ⚙️), в конце — `StopIteration` (код).
41. ✅ (12) **Стоп терялся**, если в этот момент ни один процесс не был в RUNNING (стартующий
    или ждущий в очереди пула продолжал работу); остановленный скан показывал ❌ (код).
42. ✅ **Звук перекодировался при каждой склейке:** `-c:v copy` без `-c:a` — ffmpeg кодировал
    звук заново (AAC 128 → 70 кбит/с) и в 12.5 раз медленнее копирования (8 мин 720p+AAC:
    2.89 с против 0.23 с). Теперь `-c copy` с запасным вариантом для звука, который контейнер
    не принимает.
43. ✅ **Окно замирало при старте скана:** обход входной папки (`rglob` + `is_file()`) делал
    stat на каждый файл в GUI-потоке — 508 мс на 20 000 файлов на SSD, на сетевом диске
    дольше. `os.walk` берёт тип из листинга: 47 мс.
44. ✅ **Апостроф в имени ломал склейку:** путь в `list.txt` не экранировался, `John's 1.mp4`
    обрывал строку, ffmpeg искал `.../Johns` и каталог падал целиком (запуск). Теперь `'\''`.

### Окружение и репозиторий

23. ✅ `master` запушен со всеми ветками, локальные ветки слияния удалены.
24. ✅ (29) Хук pre-commit указывал на Python 3.12 без `pre_commit`, окружение black в кэше
    pre-commit было без `platformdirs`. Теперь хук из `.venv`, хуки — на Python 3.14.
25. Один `logs/VFormatter.log` пишется из разных учётных записей Windows (в логе пути
    `C:\Users\foster\…` и `C:\Users\Foster-pkg\…`) — у каждой свой `%TEMP%`.
26. `logs/TODO.md` — changelog/todo внутри игнорируемого `logs/`, в git его нет.
27. ✅ (24) `tools/` и `interpreters/` (~14 400 файлов, 1,1 ГБ) из репозитория убраны; в
    истории прежнего репозитория они остались (`.git` — 2,4 ГБ), в новый она не перенесена.

## Планы

Текущий план — [ROADMAP.md](ROADMAP.md): только релизы, без Python и Git в репозитории, один
пакет `vformatter`. Исходный план релизной модели (фазы 1–2 сделаны цепочкой веток выше)
выполнен и удалён, его текст — в прежнем репозитории (`123d5847:docs/PLAN.md`).
Открыто:

| Приоритет | Задача |
|---|---|
| P1 | Проверить обновление из `v1.0.0` на следующий релиз: подтверждение старта, откат при падении (ROADMAP, шаг 7) |
| P1 | Первый релиз с MSI: собрать в CI, поставить из релиза, обновить из окна и поставить MSI следующей версии поверх (ROADMAP, шаг 11) |
| P2 | Подпись `VFormatter.exe` и MSI: выбрать поставщика (SignPath Foundation, Azure Artifact Signing, Certum) |
| P2 | 264DV: G.711 µ-law — нужен образец (код кодека в заголовке неизвестен) |
| P2 | Полный английский интерфейс и выбор языка (I18N.md, шаги 10.2–10.4) |
| P3 | Число воркеров скана ~2×cpu вместо `max(cpu*2, 32)` (PERF_REPORT, пункт 3) |
