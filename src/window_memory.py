from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile


@dataclass(frozen=True)
class WindowMemory:
    enabled: bool = False
    x: int | None = None
    y: int | None = None
    scale: float | None = None


class WindowMemoryStore:
    """Separate, opt-in local window preferences with atomic writes."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> WindowMemory:
        try:
            if self.path.stat().st_size > 8192:
                return WindowMemory()
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("enabled") is not True:
                return WindowMemory()
            x, y, scale = data.get("x"), data.get("y"), data.get("scale")
            if type(x) is not int or type(y) is not int or abs(x) > 10_000_000 or abs(y) > 10_000_000:
                x = y = None
            if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.16 <= scale <= 0.8:
                scale = None
            return WindowMemory(True, x, y, float(scale) if scale is not None else None)
        except FileNotFoundError:
            return WindowMemory()
        except (OSError, UnicodeError, ValueError, RecursionError):
            logging.warning("Could not read saved window position")
            return WindowMemory()

    def save(self, state: WindowMemory) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"enabled": state.enabled}
        if state.enabled:
            data.update(x=state.x, y=state.y, scale=state.scale)
        payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        target = QSaveFile(str(self.path))
        if not target.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(target.errorString())
        if target.write(payload) != len(payload):
            error = target.errorString()
            target.cancelWriting()
            raise OSError(error)
        if not target.commit():
            raise OSError(target.errorString())
