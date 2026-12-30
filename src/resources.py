"""Allowlist shared by the build and the offline self-test."""

from __future__ import annotations

import json
from pathlib import Path

from .artwork import artwork_exists, is_artwork


def runtime_paths(root: Path) -> list[Path]:
    pet = Path("assets/elaina")
    initial = pet / "OpJdKkSK6sGeMRWhGHUysa.png"
    if not artwork_exists(root / initial):
        initial = initial.with_suffix(".png.png")
    paths = {initial, Path("assets/icons/elaina-shortcut.ico")}
    paths.update(Path(f"assets/icons/{name}.svg") for name in ("up", "down"))
    paths.update(
        Path(f"config/{name}.json") for name in ("animations", "behavior", "settings", "dialogue", "walk")
    )
    paths.update(Path(f"assets/audio/{name}.wav") for name in ("chime", "magic"))
    paths.update(
        Path(f"assets/scenes/{name}.png")
        for name in ("charms", "food", "twilight", "morning", "sky", "destinations", "card")
    )
    paths.update(pet / f"special/{name}.png" for name in ("fly", "read", "snacks"))
    clips = json.loads((root / "config/animations.json").read_text(encoding="utf8"))["clips"]
    for clip in clips.values():
        paths.update(pet / clip["source"] / f"{n:03d}.png" for n in clip["sequence"])
    walk = json.loads((root / "config/walk.json").read_text(encoding="utf8"))
    for key in ("left", "right"):
        paths.update(pet / p for p in walk["walk"][key]["variants"])
    for key in ("left_to_right", "right_to_left"):
        paths.update(pet / p for p in walk["turn"][key]["frames"])
    for path in paths:
        if path.is_absolute() or path.drive or ".." in path.parts or path.parts[0] not in ("assets", "config"):
            raise ValueError("Invalid resource path")
        if not (root / path).resolve().is_relative_to(root.resolve()) or not (
            artwork_exists(root / path) if is_artwork(path) else (root / path).is_file()
        ):
            raise FileNotFoundError(f"Missing application resource {path.name}")
    return sorted(paths)
