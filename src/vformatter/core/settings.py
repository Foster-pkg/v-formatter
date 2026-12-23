from functools import cached_property
from os import getenv
from pathlib import Path
from tempfile import gettempdir

from pydantic import BaseModel, ConfigDict, Field, SecretStr, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from vformatter.core.models import AppInfoModel
from vformatter.ui.models import Lang
from vformatter.updates.mode import find_install_root

APP_NAME = "VFormatter"
DEFAULT_ENCODING = "utf-8"

# Resources (locales, icons) ship inside the package.
PACKAGE_DIR = Path(__file__).resolve().parents[1]
# The folder of one version (``<app>/src/vformatter``): the repository checkout, the
# unpacked ZIP or ``<root>/versions/<tag>``. ffmpeg lies there.
APP_DIR = PACKAGE_DIR.parents[1]

# Program files come with the running version, user data stays in the installation
# root shared by all versions (see updates.mode for the packaged layout).
INSTALL_ROOT = find_install_root(APP_DIR)

LOGS_DIR = INSTALL_ROOT / "logs"
BINARIES_DIR = APP_DIR / "binaries"
MEDIA_DATA_DIR = PACKAGE_DIR / "media"
DB_DIR = INSTALL_ROOT / "db"

# Shared by all running copies: each run works in its own subdirectory (core.run_temp).
TMP_ROOT = Path(gettempdir()).resolve() / APP_NAME

XDG_DATA_HOME = getenv("XDG_DATA_HOME")

if XDG_DATA_HOME:
    LOCAL_DATA_PATH = Path(XDG_DATA_HOME)
else:
    LOCAL_DATA_PATH = Path.home() / ".local" / "share"

APP_DATA_PATH = LOCAL_DATA_PATH / APP_NAME

# Settings of the build, read before .env of the installation (which wins): the release build
# (scripts/build_app_zip.py) writes the GlitchTip DSN here. Never in git.
BUILD_ENV_FILE = PACKAGE_DIR / "build.env"

GITHUB_BASE_URL = "https://github.com"


class LoggingSettings(BaseModel):
    model_config = ConfigDict(validate_default=True)

    rotation: str = "10 MB"
    retention: str = "30 days"
    compression: str = "gz"

    console_format: str = "<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}"

    file_path: Path = LOGS_DIR / f"{APP_NAME}.log"

    @field_validator("file_path")
    @classmethod
    def file_path_validator(cls, v: Path) -> Path:
        if not v.parent.exists():
            v.parent.mkdir(parents=True)
        return v

    file_format: str = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | "
        "{level: <8} | "
        "{name}:{function}:{line} | "
        "{message}"
    )

    encoding: str = DEFAULT_ENCODING


class DBSettings(BaseModel):
    model_config = ConfigDict(validate_default=True)

    path: Path = DB_DIR / "local.db"

    @field_validator("path")
    @classmethod
    def db_path_validator(cls, v: Path) -> Path:
        if not v.parent.exists():
            v.parent.mkdir(parents=True)

        return v


class I18nSettings(BaseModel):
    locales_dir: Path = PACKAGE_DIR / "locales"

    default_locale: Lang = Lang.ru_RU


class UpdatesSettings(BaseModel):
    updater_dir: Path = APP_DATA_PATH / "updates"

    # Install a release that has no published checksums (ReleaseUpdater).
    insecure: bool = False

    # Read-only token for a private repository (API, release assets).
    github_token: SecretStr | None = None

    @property
    def github_token_value(self) -> str | None:
        return self.github_token.get_secret_value() if self.github_token else None


class ReportingSettings(BaseModel):
    """Error reports to GlitchTip (vformatter.reporting, docs/ERROR_REPORTING.md)."""

    # DSN of the GlitchTip project: its key only sends events into that project. The release
    # build writes it into build.env of the package (BUILD_ENV_FILE); none — no reports.
    dsn: SecretStr | None = None

    # false: never ask and never send, whatever the user answered.
    enabled: bool = True

    # CA bundle for the GlitchTip certificate when no public CA issued it (the SDK checks
    # it against certifi, not the Windows store). Relative: to the package folder, where
    # the build puts it.
    ca_certs: Path | None = None

    # The user's answer and how much of crash.log was reported.
    state_file: Path = DB_DIR / "reporting.json"

    @field_validator("dsn", mode="before")
    @classmethod
    def empty_dsn_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("ca_certs")
    @classmethod
    def ca_certs_in_package(cls, v: Path | None) -> Path | None:
        if v is None or v.is_absolute():
            return v
        return PACKAGE_DIR / v

    @property
    def dsn_value(self) -> str | None:
        return self.dsn.get_secret_value() if self.dsn else None


class OriginSettings(BaseModel):
    @computed_field
    @cached_property
    def owner(self) -> str:
        return "Foster-pkg"

    @computed_field
    @cached_property
    def repo(self) -> str:
        return "v-formatter"

    @computed_field
    @cached_property
    def feedback_url(self) -> str:
        return f"{GITHUB_BASE_URL}/{self.owner}/{self.repo}/issues/new/choose"

    @computed_field
    @cached_property
    def url(self) -> str:
        return f"{GITHUB_BASE_URL}/{self.owner}/{self.repo}"


class IconsSettings(BaseModel):
    main_icon_path: Path = MEDIA_DATA_DIR / "icons" / "icon.png"
    origin_icon_path: Path = MEDIA_DATA_DIR / "icons" / "github.png"


class MediaSettings(BaseModel):
    icons: IconsSettings = Field(default_factory=IconsSettings)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="app.",
        # Later files win: .env of the installation over build.env of the version.
        env_file=(f"{BUILD_ENV_FILE}", f"{INSTALL_ROOT / '.env'}"),
        case_sensitive=False,
        arbitrary_types_allowed=True,
        env_nested_delimiter="__",
        env_file_encoding=DEFAULT_ENCODING,
    )

    # ======================================|Main|====================================== #
    default_encoding: str = DEFAULT_ENCODING

    source_list_filename: str = "list.txt"
    ignore: set[str] = {".gitkeep"}

    ffmpeg: Path = BINARIES_DIR / "ffmpeg.exe"
    ffprobe: Path = BINARIES_DIR / "ffprobe.exe"

    # Source lists and 264DV streams (as large as the recordings; they go next to
    # the result instead when this disk has no room).
    tmp_root: Path = TMP_ROOT

    # Factories: the log and DB validators create folders, which must not happen on import.
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    i18n: I18nSettings = Field(default_factory=I18nSettings)
    db: DBSettings = Field(default_factory=DBSettings)
    updates: UpdatesSettings = Field(default_factory=UpdatesSettings)
    reporting: ReportingSettings = Field(default_factory=ReportingSettings)
    origin: OriginSettings = Field(default_factory=OriginSettings)
    media: MediaSettings = Field(default_factory=MediaSettings)

    @computed_field
    @cached_property
    def app_info(self) -> AppInfoModel:
        return AppInfoModel(
            name=APP_NAME,
            orign_url=self.origin.url,
            feedback_url=self.origin.feedback_url,
        )


def load_settings() -> Settings:
    """Read ``.env`` of the installation and create the log and DB folders."""
    return Settings()
