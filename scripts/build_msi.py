"""Build the per-user MSI of the application from its staged version folder.

Usage:
    python scripts/build_msi.py [--version X.Y.Z] [--stage build/app] [--out dist]

Packs the version folder that ``build_app_zip.py`` staged (the files of the release ZIP)
with WiX (``packaging/msi/vformatter.wxs``) into ``<out>/vformatter-<version>.msi``.
Installed, it is the same installation as the unpacked ZIP, in
``%LOCALAPPDATA%\\Programs\\V-Formatter``: the application keeps its data there and
updates itself as from the ZIP. Run it right after ``build_app_zip.py``: a stage that has
been started holds user data (``db``, ``logs``, ``.env``), and the build refuses it.

Needs the .NET SDK: WiX is the local tool of ``.config/dotnet-tools.json`` (``dotnet tool
restore`` installs it), its util and UI extensions come from NuGet into ``build/msi``. WiX v7
wants its EULA (Open Source Maintenance Fee, v1.1) accepted: the owner accepted it for
this project on 2026-12-21, so the build passes ``-acceptEula wix7``.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from pathlib import Path

from build_app_zip import BUILD_DIR, DIST_DIR, STAGE_DIR, check_version, git_describe_tag
from packaging.version import InvalidVersion, Version

REPO_ROOT = Path(__file__).resolve().parent.parent
WXS = REPO_ROOT / "packaging" / "msi" / "vformatter.wxs"
TOOL_MANIFEST = REPO_ROOT / ".config" / "dotnet-tools.json"
APP_SOURCE = REPO_ROOT / "src" / "vformatter" / "app.py"
WORK_DIR = BUILD_DIR / "msi"

WIX_EULA = "wix7"
# Util: RemoveFolderEx and WixShellExec ("Launch V-Formatter"); UI: the dialogs.
WIX_EXTENSIONS = ("WixToolset.Util.wixext", "WixToolset.UI.wixext")
# ICEs that only object to what the package means to do: components in the user profile
# keyed by files (ICE38), its folders without RemoveFolder rows (ICE64), per-user folders
# (ICE91), and upgrades from the same version (ICE61: a pre-release and its release share
# the version Windows Installer compares).
SUPPRESSED_ICES = ("ICE38", "ICE61", "ICE64", "ICE91")

# The version folder, nothing else (vformatter.updates.mode): no user data, no updates.
STAGE_ENTRIES = frozenset({"VFormatter.exe", "python", "src", "binaries"})
# Windows Installer: major.minor.build, at most 255.255.65535.
MSI_VERSION_LIMITS = (255, 255, 65535)


def msi_version(version: str) -> str:
    """``ProductVersion`` of ``version``: its release numbers, pre-release dropped.

    Windows Installer compares the three numbers only, so ``1.1.0rc1`` and ``1.1.0`` are
    the same version (the package allows that upgrade).
    """
    try:
        parsed = Version(version)
    except InvalidVersion as e:
        raise ValueError(f"Not a version: {version!r}") from e

    numbers = (*parsed.release, 0, 0)[:3]
    if len(parsed.release) > 3 or any(
        n > limit for n, limit in zip(numbers, MSI_VERSION_LIMITS, strict=True)
    ):
        raise ValueError(f"{version} does not fit a Windows Installer version (255.255.65535)")
    return ".".join(map(str, numbers))


def check_stage(stage: Path) -> None:
    """``stage`` holds a version folder and nothing that a run of it leaves behind."""
    if not stage.is_dir():
        raise SystemExit(f"No staged application in {stage}: run build_app_zip.py first")

    entries = {path.name for path in stage.iterdir()}
    extra = sorted(entries - STAGE_ENTRIES)
    missing = sorted(STAGE_ENTRIES - entries)
    if extra or missing:
        raise SystemExit(
            f"{stage} is not a fresh version folder (extra: {extra or 'none'}, missing: "
            f"{missing or 'none'}). User data and updates of a started stage must not go "
            "into the package: stage it again with build_app_zip.py."
        )


def app_user_model_id(source: Path = APP_SOURCE) -> str:
    """``APP_USER_MODEL_ID`` of the application, read without importing it (Qt)."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "APP_USER_MODEL_ID" for t in node.targets)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            return node.value.value
    raise SystemExit(f"No APP_USER_MODEL_ID string in {source}")


def wix_version(manifest: Path = TOOL_MANIFEST) -> str:
    """The pinned WiX version; its extensions must be the same version."""
    tools = json.loads(manifest.read_text(encoding="utf-8"))["tools"]
    return tools["wix"]["version"]


def run(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(
            f"{' '.join(command)} failed ({result.returncode}):\n{result.stdout}{result.stderr}"
        )


def wix(*args: str, cwd: Path) -> None:
    run(["dotnet", "tool", "run", "wix", "--", *args], cwd)


def build_msi(stage: Path, version: str, msi_path: Path, work_dir: Path = WORK_DIR) -> Path:
    check_stage(stage)
    check_version(stage, version)

    run(["dotnet", "tool", "restore"], REPO_ROOT)
    work_dir.mkdir(parents=True, exist_ok=True)
    extensions = [f"{name}/{wix_version()}" for name in WIX_EXTENSIONS]
    for extension in extensions:
        wix("extension", "add", "-acceptEula", WIX_EULA, extension, cwd=work_dir)

    msi_path.parent.mkdir(parents=True, exist_ok=True)
    msi_path.unlink(missing_ok=True)
    wix(
        "build",
        "-acceptEula",
        WIX_EULA,
        "-arch",
        "x64",
        *(arg for extension in extensions for arg in ("-ext", extension)),
        "-bindpath",
        f"App={stage.resolve()}",
        "-d",
        f"ProductVersion={msi_version(version)}",
        "-d",
        f"AppUserModelId={app_user_model_id()}",
        "-intermediatefolder",
        str((work_dir / "obj").resolve()),
        "-pdbtype",
        "none",
        "-o",
        str(msi_path.resolve()),
        str(WXS),
        cwd=work_dir,
    )
    wix(
        "msi",
        "validate",
        "-acceptEula",
        WIX_EULA,
        *(arg for ice in SUPPRESSED_ICES for arg in ("-sice", ice)),
        str(msi_path.resolve()),
        cwd=work_dir,
    )
    return msi_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", help="version without the leading 'v'")
    parser.add_argument("--stage", default=str(STAGE_DIR), help="staged version folder")
    parser.add_argument("--out", default=str(DIST_DIR), help="output directory")
    args = parser.parse_args()

    version = args.version or git_describe_tag()
    if not version:
        raise SystemExit("No vX.Y.Z tag in the history: pass --version")

    msi_path = build_msi(Path(args.stage), version, Path(args.out) / f"vformatter-{version}.msi")
    size_mb = msi_path.stat().st_size / (1024 * 1024)
    print(f"Built {msi_path} ({size_mb:.1f} MiB, version {version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
