from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile


@dataclass(frozen=True)
class RuntimePreferences:
    enabled: bool = False
    always_on_top: bool | None = None
    click_through: bool | None = None
    auto_behavior: bool | None = None
    auto_walk: bool | None = None


class RuntimePreferencesStore:
    """Opt-in per-user runtime options with validated, atomic JSON writes."""

    _FIELDS = ("always_on_top", "click_through", "auto_behavior", "auto_walk")

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> RuntimePreferences:
        try:
            if self.path.stat().st_size > 8192:
                return RuntimePreferences()
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("enabled") is not True:
                return RuntimePreferences()
            values = {name: data.get(name) if type(data.get(name)) is bool else None for name in self._FIELDS}
            return RuntimePreferences(True, **values)
        except FileNotFoundError:
            return RuntimePreferences()
        except (OSError, UnicodeError, ValueError, RecursionError):
            logging.warning("Could not read saved runtime preferences")
            return RuntimePreferences()

    def save(self, state: RuntimePreferences) -> None:
        data = {"enabled": bool(state.enabled)}
        if state.enabled:
            data.update({name: getattr(state, name) for name in self._FIELDS})
        payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        target = QSaveFile(str(self.path))
        if not target.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(target.errorString())
        if target.write(payload) != len(payload):
            error = target.errorString()
            target.cancelWriting()
            raise OSError(error)
        if not target.commit():
            raise OSError(target.errorString())
