"""Compile the small Windows-only SAPI dictation bridge using the OS .NET Framework."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "build/voice/ElainaVoice.exe"


def build():
    dotnet = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET"
    compiler = dotnet / "Framework64/v4.0.30319/csc.exe"
    speech = dotnet / "assembly/GAC_MSIL/System.Speech/v4.0_4.0.0.0__31bf3856ad364e35/System.Speech.dll"
    if not compiler.is_file() or not speech.is_file():
        raise SystemExit("Requires the 64-bit Windows .NET Framework 4.x and System.Speech.")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:exe",
            "/platform:x64",
            "/optimize+",
            "/codepage:65001",
            "/warnaserror+",
            f"/r:{speech}",
            f"/out:{OUTPUT}",
            str(ROOT / "native/VoiceInput.cs"),
        ],
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return OUTPUT


if __name__ == "__main__":
    print(build())
