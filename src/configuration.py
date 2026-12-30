from __future__ import annotations

import json
from pathlib import Path


def load_json(path: Path, fallback: dict) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return fallback


def load_clips(path: Path):
    from .animation import AnimationClip
    data = load_json(path, {})
    clips = {}
    for name, raw in data.get("clips", {}).items():
        clips[name] = AnimationClip(
            name=name,
            source=raw["source"],
            sequence=tuple(raw.get("sequence", [])),
            fps=float(raw.get("fps", 8)),
            frame_duration_ms=raw.get("frame_duration_ms"),
            loop=bool(raw.get("loop", False)),
            loop_start=int(raw.get("loop_start", 0)),
            loop_end=raw.get("loop_end"),
            ping_pong=bool(raw.get("ping_pong", False)),
            hold_frame=raw.get("hold_frame"),
            hold_duration=float(raw.get("hold_duration", 0)),
            repeat_count=raw.get("repeat_count"),
            anchor=tuple(raw.get("anchor", [0.5, 1.0])),
            offset_x=int(raw.get("offset_x", 0)),
            offset_y=int(raw.get("offset_y", 0)),
            per_frame_offset={int(k): tuple(v) for k, v in raw.get("per_frame_offset", {}).items()},
            priority=int(raw.get("priority", 0)),
            interruptible=bool(raw.get("interruptible", True)),
            reversible=bool(raw.get("reversible", False)),
            next_state=raw.get("next_state"),
        )
    return clips
