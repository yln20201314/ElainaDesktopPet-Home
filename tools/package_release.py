"""Build an offline ZIP and per-user WiX 4 installer for the verified onedir bundle."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.artwork import PACK
from src.version import AUTHOR_HANDLE, VERSION
from tools.build_voice import OUTPUT as VOICE

OUTPUT = ROOT / "dist" / VERSION
BUNDLE = OUTPUT / "ElainaDesktopPetSource"
EXE = "ElainaDesktopPetSource.exe"
PREFIX = f"ElainaDesktopPetSource-{VERSION}-win-x64"
WORK = ROOT / "build/publisher"
UPGRADE_CODE = "1404FACC-2F5C-5742-A9FA-4CBA29920C6B"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_bundle(folder):
    validate_contents(folder)
    if not (folder / "_internal" / PACK).is_file() or list(folder.rglob("*.png")):
        raise RuntimeError("Expected bundled artwork without loose PNGs")
    if (folder / "CREDITS.txt").read_bytes() != (ROOT / "CREDITS.txt").read_bytes():
        raise RuntimeError("Missing or modified attribution notice")
    if not (folder / "LICENSE").is_file() or (folder / "LICENSE").read_bytes() != (ROOT / "LICENSE").read_bytes():
        raise RuntimeError("Missing or modified license")
    helper = folder / "_internal/ElainaVoice.exe"
    if not helper.is_file() or not VOICE.is_file() or digest(helper) != digest(VOICE):
        raise RuntimeError("Missing or mismatched speech helper")


def validate_contents(folder):
    helper = folder / "_internal/ElainaVoice.exe"
    plugin = Path("plugins/dsh-elaina-pet/package.json")
    allowed = {"settings.json", "dialogue.json", "behavior.json", "animations.json", "walk.json"}
    for item in folder.rglob("*"):
        name = item.name.lower()
        if (
            item.is_symlink()
            or (name.endswith(".exe") and item not in (folder / EXE, helper))
            or name.startswith((".env", ".journal-", "elaina.log", "agent-v", "agent-key", "credentials."))
            or name.endswith((".log", ".preserved", ".lock", ".bak", ".tmp"))
            or (
                name.endswith(".json") and (name not in allowed or item.parent != folder / "_internal/config")
                and not (item == folder / "_internal" / plugin and item.read_bytes() == (ROOT / plugin).read_bytes())
            )
        ):
            raise RuntimeError("Unexpected private or development data")


def run(executable):
    subprocess.run(
        [str(executable), "--self-test"],
        cwd=executable.parent,
        timeout=45,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def verify_tree(folder):
    original = {f.relative_to(BUNDLE): f for f in BUNDLE.rglob("*") if f.is_file()}
    restored = {f.relative_to(folder): f for f in folder.rglob("*") if f.is_file() and f.suffix != ".msi"}
    if original.keys() != restored.keys():
        raise RuntimeError(f"Missing or additional files: {original.keys() ^ restored.keys()}")
    for path in original:
        if digest(original[path]) != digest(restored[path]):
            raise RuntimeError(f"Unexpected contents: {path}")
    run(folder / EXE)
    print(f"Matched and launched {len(original)} files in {folder.name}")


def guid(label):
    return str(uuid5(NAMESPACE_URL, "ElainaDesktopPetSource/windows/" + label))


def wix_source():
    root = ET.Element("Wix", xmlns="http://wixtoolset.org/schemas/v4/wxs")
    node = ET.SubElement
    package = node(
        root,
        "Package",
        Name="伊蕾娜桌宠源码版",
        Manufacturer=AUTHOR_HANDLE,
        UpgradeCode=UPGRADE_CODE,
        Version=VERSION,
        Language="2052",
        Codepage="936",
        Scope="perUser",
        InstallerVersion="500",
    )
    node(package, "SummaryInformation", Codepage="936", Description="伊蕾娜 · 旅行手帐")
    node(package, "MajorUpgrade", DowngradeErrorMessage="已安装更高版本的伊蕾娜桌宠源码版。")
    node(package, "MediaTemplate", EmbedCab="yes", CompressionLevel="medium")
    node(package, "Icon", Id="Elaina.ico", SourceFile=str(ROOT / "assets/icons/elaina-shortcut.ico"))
    node(package, "Property", Id="ARPPRODUCTICON", Value="Elaina.ico")
    feature = node(package, "Feature", Id="Companion", Title="伊蕾娜", Level="1")
    apps = node(package, "StandardDirectory", Id="LocalAppDataFolder")
    programs = node(apps, "Directory", Id="UserPrograms", Name="Programs")
    install = node(programs, "Directory", Id="INSTALLFOLDER", Name="ElainaDesktopPetSource")

    def component(parent, rel):
        cid = "C" + guid(rel).replace("-", "")
        c = node(parent, "Component", Id=cid, Guid=guid(rel))
        node(
            c,
            "RegistryValue",
            Root="HKCU",
            Key=r"Software\ElainaDesktopPetSource\Installer",
            Name=cid,
            Type="integer",
            Value="1",
            KeyPath="yes",
        )
        node(feature, "ComponentRef", Id=cid)
        return c

    def populate(parent, folder):
        rel = folder.relative_to(BUNDLE).as_posix()
        files = sorted(p for p in folder.iterdir() if p.is_file())
        if files:
            c = component(parent, rel)
            node(c, "RemoveFolder", Id="R" + guid(rel).replace("-", ""), On="uninstall")
            for path in files:
                fid = (
                    "ElainaExe"
                    if path.name == EXE
                    else "F" + guid(path.relative_to(BUNDLE).as_posix()).replace("-", "")
                )
                node(c, "File", Id=fid, Source=str(path), Name=path.name)
        for path in sorted(p for p in folder.iterdir() if p.is_dir()):
            did = "D" + guid(path.relative_to(BUNDLE).as_posix()).replace("-", "")
            populate(node(parent, "Directory", Id=did, Name=path.name), path)

    populate(install, BUNDLE)
    menu = node(package, "StandardDirectory", Id="ProgramMenuFolder")
    c = component(menu, "shell/shortcut")
    node(
        c,
        "Shortcut",
        Id="ElainaLaunch",
        Name="伊蕾娜桌宠源码版",
        Description="伊蕾娜 · 旅行手帐",
        Target="[INSTALLFOLDER]ElainaDesktopPetSource.exe",
        WorkingDirectory="INSTALLFOLDER",
        Icon="Elaina.ico",
    )
    ET.indent(root)
    source = WORK / "Elaina.wxs"
    ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
    return source


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    wix = WORK / "wix.exe"
    if not wix.is_file():
        raise SystemExit(
            "Install build tools: dotnet tool install wix --tool-path build/publisher --version 4.0.6"
        )
    if not (BUNDLE / EXE).is_file():
        raise SystemExit("Build ElainaDesktopPet.spec first")
    shutil.copyfile(ROOT / "README.md", BUNDLE / "README.md")
    for notice in ("CREDITS.txt", "LICENSE", "GUIDE.md"):
        shutil.copyfile(ROOT / notice, BUNDLE / notice)
    validate_bundle(BUNDLE)
    run(BUNDLE / EXE)
    msi = OUTPUT / f"{PREFIX}.msi"
    portable = OUTPUT / f"{PREFIX}.zip"
    subprocess.run(
        [
            str(wix),
            "build",
            str(wix_source()),
            "-arch",
            "x64",
            "-out",
            str(msi),
            "-pdb",
            str(WORK / "Elaina.wixpdb"),
            "-intermediateFolder",
            str(WORK / "obj"),
        ],
        check=True,
        timeout=300,
    )
    with ZipFile(portable, "w", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for file in sorted(BUNDLE.rglob("*")):
            if file.is_file():
                z.write(file, file.relative_to(OUTPUT))
    with tempfile.TemporaryDirectory(dir=WORK, prefix="verification-") as test:
        base = Path(test)
        with ZipFile(portable) as z:
            z.extractall(base / "免安装")
        verify_tree(base / "免安装" / BUNDLE.name)
        # Administrative extraction, not a system install. Does not register the app.
        subprocess.run(
            [
                "msiexec.exe",
                "/a",
                str(msi),
                "/qn",
                "TARGETDIR=" + str(base / "msi"),
                "/L*v",
                str(WORK / "extract.log"),
            ],
            check=True,
            timeout=180,
        )
        extracted = list((base / "msi").rglob(EXE))
        if len(extracted) != 1:
            raise RuntimeError("Unable to locate the MSI executable")
        verify_tree(extracted[0].parent)
    sums = "".join(f"{digest(path)}  {path.name}\n" for path in (msi, portable))
    (OUTPUT / "SHA256SUMS.txt").write_text(sums, encoding="ascii")
    print(sums)


if __name__ == "__main__":
    main()
