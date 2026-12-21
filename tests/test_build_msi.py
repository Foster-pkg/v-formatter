"""The MSI: its version, the stage it packs, and the installation it leaves behind."""

from __future__ import annotations

import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from vformatter.updates.mode import (
    CURRENT_POINTER_NAME,
    EXECUTABLE_NAME,
    PACKAGE_ROOT_NAME,
    PENDING_POINTER_NAME,
    RUNTIME_DIR_NAME,
    VERSIONS_DIR_NAME,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))  # build_msi imports build_app_zip
spec = importlib.util.spec_from_file_location("build_msi", REPO_ROOT / "scripts" / "build_msi.py")
build_msi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_msi)

# Installed packages upgrade only within one UpgradeCode: it never changes.
UPGRADE_CODE = "6CE81A29-CC51-4EBD-AD91-8C41F95F77E6"
WIX = "{http://wixtoolset.org/schemas/v4/wxs}"
WIX_UTIL = "{http://wixtoolset.org/schemas/v4/wxs/util}"


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("1.0.0", "1.0.0"),
        ("1.2", "1.2.0"),
        ("1.1.0rc1", "1.1.0"),
        ("1.1.0-rc1", "1.1.0"),
        ("2.0.0.dev3", "2.0.0"),
        ("255.255.65535", "255.255.65535"),
    ],
)
def test_msi_version(version: str, expected: str) -> None:
    assert build_msi.msi_version(version) == expected


@pytest.mark.parametrize("version", ["1.2.3.4", "256.0.0", "1.0.65536", "abc"])
def test_msi_version_rejects(version: str) -> None:
    with pytest.raises(ValueError):
        build_msi.msi_version(version)


def make_stage(stage: Path) -> Path:
    for name in ("python", "src", "binaries"):
        (stage / name).mkdir(parents=True)
    (stage / "VFormatter.exe").write_bytes(b"MZ")
    return stage


def test_check_stage_accepts_a_version_folder(tmp_path: Path) -> None:
    build_msi.check_stage(make_stage(tmp_path / "app"))


@pytest.mark.parametrize("leftover", ["db", "logs", ".env", "current", VERSIONS_DIR_NAME])
def test_check_stage_refuses_a_started_stage(tmp_path: Path, leftover: str) -> None:
    stage = make_stage(tmp_path / "app")
    (stage / leftover).mkdir()

    with pytest.raises(SystemExit, match=leftover):
        build_msi.check_stage(stage)


def test_check_stage_refuses_an_incomplete_or_missing_stage(tmp_path: Path) -> None:
    stage = make_stage(tmp_path / "app")
    (stage / "binaries").rmdir()
    with pytest.raises(SystemExit, match="binaries"):
        build_msi.check_stage(stage)

    with pytest.raises(SystemExit, match="build_app_zip.py"):
        build_msi.check_stage(tmp_path / "missing")


def test_stage_entries_match_the_layout() -> None:
    assert build_msi.STAGE_ENTRIES == {
        EXECUTABLE_NAME,
        RUNTIME_DIR_NAME,
        PACKAGE_ROOT_NAME,
        "binaries",
    }


def test_app_user_model_id_is_the_applications(tmp_path: Path) -> None:
    from vformatter.app import APP_USER_MODEL_ID

    assert build_msi.app_user_model_id() == APP_USER_MODEL_ID

    source = tmp_path / "app.py"
    source.write_text("OTHER = 1\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="APP_USER_MODEL_ID"):
        build_msi.app_user_model_id(source)


def test_wix_version_is_pinned() -> None:
    assert build_msi.wix_version().startswith("7.")


@pytest.fixture(scope="module")
def package() -> ET.Element:
    return ET.parse(build_msi.WXS).getroot().find(f"{WIX}Package")


def test_package_is_per_user_and_keeps_its_upgrade_code(package: ET.Element) -> None:
    assert package.get("Scope") == "perUser"
    assert package.get("UpgradeCode") == UPGRADE_CODE
    assert package.get("Version") == "$(var.ProductVersion)"
    assert package.find(f"{WIX}MajorUpgrade").get("AllowSameVersionUpgrades") == "yes"


def test_installs_into_local_programs(package: ET.Element) -> None:
    local = package.find(f"{WIX}StandardDirectory[@Id='LocalAppDataFolder']")
    programs = local.find(f"{WIX}Directory[@Name='Programs']")
    install = programs.find(f"{WIX}Directory[@Id='INSTALLFOLDER']")
    assert install.get("Name") == "V-Formatter"


@pytest.mark.parametrize("folder", ["ProgramMenuFolder", "DesktopFolder"])
def test_shortcuts_run_the_launcher_with_the_app_user_model_id(
    package: ET.Element, folder: str
) -> None:
    component = package.find(f"{WIX}StandardDirectory[@Id='{folder}']/{WIX}Component")
    shortcut = component.find(f"{WIX}Shortcut")
    assert shortcut.get("Name") == "V-Formatter"
    assert shortcut.get("Target") == f"[INSTALLFOLDER]{EXECUTABLE_NAME}"
    assert shortcut.get("WorkingDirectory") == "INSTALLFOLDER"
    aumid = shortcut.find(f"{WIX}ShortcutProperty[@Key='System.AppUserModel.ID']")
    assert aumid.get("Value") == "$(var.AppUserModelId)"

    # A per-user shortcut is kept by an HKCU value, and the one feature installs it.
    key = component.find(f"{WIX}RegistryValue[@KeyPath='yes']")
    assert key.get("Root") == "HKCU"
    feature = package.find(f"{WIX}Feature[@Id='Application']")
    assert feature.find(f"{WIX}ComponentRef[@Id='{component.get('Id')}']") is not None


def publishes(package: ET.Element, dialog: str, control: str) -> list[ET.Element]:
    return package.findall(f"{WIX}UI/{WIX}Publish[@Dialog='{dialog}'][@Control='{control}']")


def test_installer_shows_its_windows_without_a_license(package: ET.Element) -> None:
    """Without windows an install looked like a crash: it closed silently, or flashed."""
    assert "WixToolset.UI.wixext" in build_msi.WIX_EXTENSIONS
    assert package.find(f"{WIX}UIRef[@Id='WixUI_Common']") is not None

    # Install: Welcome -> Ready to install; no license page anywhere.
    [welcome_next] = publishes(package, "WelcomeDlg", "Next")
    assert (welcome_next.get("Event"), welcome_next.get("Value")) == ("NewDialog", "VerifyReadyDlg")
    named = {e.get("Id") for e in package.iter(f"{WIX}DialogRef")} | {
        e.get("Value") for e in package.iter(f"{WIX}Publish")
    }
    assert not named & {"LicenseAgreementDlg", "WelcomeEulaDlg", "AdvancedWelcomeEulaDlg"}

    # The same package again: Repair or Remove, then Ready.
    [maintenance_next] = publishes(package, "MaintenanceWelcomeDlg", "Next")
    assert maintenance_next.get("Value") == "MaintenanceTypeDlg"
    for button in ("RepairButton", "RemoveButton"):
        [choice] = publishes(package, "MaintenanceTypeDlg", button)
        assert choice.get("Value") == "VerifyReadyDlg"


def test_finish_launches_the_application(package: ET.Element) -> None:
    properties = {p.get("Id"): p.get("Value") for p in package.findall(f"{WIX}Property")}
    assert properties["WIXUI_EXITDIALOGOPTIONALCHECKBOXTEXT"] == "Launch V-Formatter"
    assert properties["WIXUI_EXITDIALOGOPTIONALCHECKBOX"] == "1"  # checked
    assert properties["WixShellExecTarget"] == f"[INSTALLFOLDER]{EXECUTABLE_NAME}"

    action = package.find(f"{WIX}CustomAction[@Id='LaunchApplication']")
    assert action.get("DllEntry") == "WixShellExec"
    assert action.get("Return") == "ignore"  # a failed launch does not fail the install

    launch = [p for p in publishes(package, "ExitDialog", "Finish") if p.get("Event") == "DoAction"]
    [launch] = launch
    assert launch.get("Value") == "LaunchApplication"
    # After an install only: not after Repair or Remove.
    assert "NOT Installed" in launch.get("Condition")
    assert "WIXUI_EXITDIALOGOPTIONALCHECKBOX = 1" in launch.get("Condition")


def test_install_resets_the_active_version(package: ET.Element) -> None:
    removed = {f.get("Name"): f.get("On") for f in package.iter(f"{WIX}RemoveFile")}
    assert removed == {CURRENT_POINTER_NAME: "both", PENDING_POINTER_NAME: "both"}


def test_uninstall_removes_the_program_and_keeps_user_data(package: ET.Element) -> None:
    """RemoveFolderEx -> its property -> the registry value install wrote -> the folder."""
    searches = {
        prop.get("Id"): prop.find(f"{WIX}RegistrySearch").get("Name")
        for prop in package.findall(f"{WIX}Property")
        if prop.find(f"{WIX}RegistrySearch") is not None
    }
    written = {
        value.get("Name"): value.get("Value") for value in package.iter(f"{WIX}RegistryValue")
    }

    removed = set()
    for remove in package.iter(f"{WIX_UTIL}RemoveFolderEx"):
        assert remove.get("On") == "uninstall"
        value = written[searches[remove.get("Property")]]
        assert value.startswith("[INSTALLFOLDER]")
        removed.add(value.removeprefix("[INSTALLFOLDER]"))

    # Every folder of the package and the updates it installs; db, logs and .env stay.
    assert removed == (build_msi.STAGE_ENTRIES - {EXECUTABLE_NAME}) | {VERSIONS_DIR_NAME}
