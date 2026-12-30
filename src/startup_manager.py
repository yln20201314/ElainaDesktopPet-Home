from __future__ import annotations

import subprocess
import sys
from pathlib import Path


class StartupManager:
    """Opt-in current-user Windows login startup registration."""

    _RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def __init__(self, value_name: str, entrypoint: Path):
        self.value_name = value_name
        self.entrypoint = Path(entrypoint).resolve()
        self.available = sys.platform == "win32"
        self.stale = False

    def _command(self) -> str:
        if getattr(sys, "frozen", False):
            command = [sys.executable]
        else:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            command = [str(pythonw) if pythonw.is_file() else sys.executable, str(self.entrypoint)]
        return subprocess.list2cmdline(command)

    def matches(self, value):
        if not isinstance(value, str) or not value.strip():
            return False
        expected = self._command().strip().casefold()
        command = value.strip().casefold()
        if command == expected:
            return True
        return bool(getattr(sys, "frozen", False) and command == f'"{sys.executable.casefold()}"')

    def is_enabled(self) -> bool:
        self.stale = False
        if not self.available:
            return False
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._RUN_KEY, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, self.value_name)
                matched = self.matches(value)
                self.stale = bool(value) and not matched
                return matched
        except FileNotFoundError:
            return False

    def set_enabled(self, enabled: bool) -> None:
        if not self.available:
            raise OSError("Login startup is only available on Windows")
        import winreg

        if enabled:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self._RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, self.value_name, 0, winreg.REG_SZ, self._command())
                self.stale = False
            return
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, self.value_name)
        except FileNotFoundError:
            pass
