"""Validate a local Windows build without changing DPI settings or the real profile.

Run after build.bat release. Uses the native Windows Qt platform with a separate
child per target scale. The tests simulate logical scaling on the current screen.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.resources import runtime_paths
from src.artwork import PACK, PREFIX, is_artwork
from PySide6.QtCore import QFile, QIODevice, QResource
from src.version import VERSION
from src.voice_input import speech_environment
from tools.build_voice import OUTPUT as VOICE

OUTPUT = ROOT / "dist" / VERSION
APP = OUTPUT / "ElainaDesktopPetSource"
EXE = APP / "ElainaDesktopPetSource.exe"
PROBE = (
    "from PySide6.QtWidgets import QApplication;"
    "a=QApplication([]); s=a.primaryScreen(); b=s.availableGeometry();"
    "print(a.platformName(),s.devicePixelRatio(),b.width(),b.height())"
)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def validate_files():
    sums = (OUTPUT / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    names = set()
    for line in sums:
        expected, name = line.split("  ", 1)
        artifact = OUTPUT / name
        if artifact.parent != OUTPUT or digest(artifact) != expected:
            raise RuntimeError("Release artifact checksum failed")
        names.add(artifact)
        print(name, artifact.stat().st_size, expected)
    if len(names) != 2 or {p.suffix for p in names} != {".msi", ".zip"}:
        raise RuntimeError("Expected both packages")
    source_paths = runtime_paths(ROOT)
    archive = APP / "_internal" / PACK
    if list(APP.rglob("*.png")) or not QResource.registerResource(str(archive)):
        raise RuntimeError("Unpacked or missing artwork")
    for path in source_paths:
        if is_artwork(path):
            f = QFile(f":{PREFIX}/{path.as_posix()}")
            if not f.open(QIODevice.ReadOnly) or bytes(f.readAll()) != (ROOT / path).read_bytes():
                raise RuntimeError(f"Packaged PNG differs: {path}")
            f.close()
        elif digest(ROOT / path) != digest(APP / "_internal" / path):
            raise RuntimeError(f"Resource differs: {path}")
    if digest(ROOT / "LICENSE") != digest(APP / "LICENSE"):
        raise RuntimeError("License differs")
    if digest(ROOT / "CREDITS.txt") != digest(APP / "CREDITS.txt"):
        raise RuntimeError("Attribution differs")
    if digest(ROOT / "README.md") != digest(APP / "README.md"):
        raise RuntimeError("User guide differs")
    helper = APP / "_internal/ElainaVoice.exe"
    if digest(helper) != digest(VOICE):
        raise RuntimeError("Speech helper differs")
    env = speech_environment()
    result = subprocess.run(
        [str(helper), "--self-test"],
        env={k: env.value(k) for k in env.keys()},
        capture_output=True,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode in (3, 8):
        print("Speech recognition test skipped: optional Chinese speech pack missing.")
    elif result.returncode != 0 or not result.stdout.decode("utf8").strip():
        raise RuntimeError("Offline Chinese speech self-test failed")
    else:
        print("PASS in-memory Mandarin speech test (no microphone)")
    print(
        len(source_paths),
        "original resources matched",
        dict(Counter(p.suffix for p in source_paths)),
    )
    files = {p.relative_to(OUTPUT).as_posix(): p for p in APP.rglob("*") if p.is_file()}
    with ZipFile(next(p for p in names if p.suffix == ".zip")) as archive:
        if len(files) != len(archive.namelist()) or set(files) != set(archive.namelist()):
            raise RuntimeError("Unexpected archive contents")
        for name, path in files.items():
            with archive.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest(path):
                    raise RuntimeError(f"Archive entry differs: {name}")
    print(
        len(files),
        "files",
        sum(p.stat().st_size for p in files.values()),
        "bytes in portable directory",
    )


def validate_scales():
    env = os.environ.copy()
    for key in (
        "ELAINA_SOURCE_OPENAI_API_KEY",
        "ELAINA_SOURCE_DEEPSEEK_API_KEY",
        "QT_QPA_PLATFORM",
        "QT_SCALE_FACTOR",
        "QT_SCREEN_SCALE_FACTORS",
        "QT_AUTO_SCREEN_SCALE_FACTOR",
        "QT_FONT_DPI",
    ):
        env.pop(key, None)
    env["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"

    def probe():
        result = subprocess.run(
            [sys.executable, "-c", PROBE],
            env=env,
            check=True,
            timeout=30,
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        platform, factor, width, height = result.stdout.split()
        if platform != "windows":
            raise RuntimeError("Expected the Windows Qt platform")
        return float(factor), int(width), int(height)

    native, w, h = probe()
    print("Native DPR", native, "available", w, h)
    with tempfile.TemporaryDirectory(prefix="elaina-audit-") as temp:
        env.update(TEMP=temp, TMP=temp)
        for target in (1, 1.25, 1.5, 2):
            env["QT_SCALE_FACTOR"] = str(target / native)
            actual, w, h = probe()
            if abs(actual - target) > 0.001:
                raise RuntimeError(f"Unexpected screen scale: {actual}")
            t = time.monotonic()
            subprocess.run(
                [str(EXE), "--self-test"],
                check=True,
                timeout=50,
                cwd=APP,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if list(Path(temp).glob("Elaina-*")):
                raise RuntimeError("Temporary test profile was not removed")
            print(
                f"PASS {actual:.2f}x {w}x{h} self-test {time.monotonic() - t:.2f}s",
                flush=True,
            )


if __name__ == "__main__":
    validate_files()
    validate_scales()
