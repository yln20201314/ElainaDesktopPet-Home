"""Build the release-only Qt archive with original PNG bytes and project credits."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from xml.etree import ElementTree as ET

import PySide6

from src.artwork import PACK, PREFIX, digest, is_artwork
from src.version import AUTHOR_HANDLE, VERSION


def build(root: Path, paths: list[Path]) -> Path:
    out = root / "build" / "artwork"
    out.mkdir(parents=True, exist_ok=True)
    archive = out / PACK
    qrc = ET.Element("RCC")
    entries = ET.SubElement(qrc, "qresource", prefix=PREFIX)
    images = [path for path in paths if is_artwork(path)]
    if not images:
        raise ValueError("No artwork in runtime manifest")
    credits = out / "CREDITS.txt"
    credits.write_text(
        f"Elaina Desktop Pet Source {VERSION}\nProject developer: @{AUTHOR_HANDLE}\n"
        f"https://github.com/{AUTHOR_HANDLE}\n"
        "Non-commercial source. See LICENSE. Original character and third-party rights remain with their holders.\n\n"
        + "".join(f"{digest(root / p)}  {p.as_posix()}\n" for p in images),
        encoding="utf-8", newline="\n",
    )
    for alias, source in [(p.as_posix(), root / p) for p in images] + [(credits.name, credits)]:
        ET.SubElement(entries, "file", alias=alias).text = source.as_posix()
    spec = out / "artwork.qrc"
    ET.ElementTree(qrc).write(spec, encoding="utf-8", xml_declaration=True)
    tool = Path(PySide6.__file__).parent / ("rcc.exe" if os.name == "nt" else "rcc")
    subprocess.run(
        [tool, "--binary", "--no-compress", "--format-version", "1", "-o", archive, spec],
        stdin=subprocess.DEVNULL, check=True, timeout=120,
    )
    # PyInstaller imports this generated module into its embedded PYZ, not the data folder.
    (out / "elaina_release_index.py").write_text(
        f'ARTWORK_SHA256 = "{digest(archive)}"\n', encoding="ascii"
    )
    return archive
