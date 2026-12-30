"""Small, opt-in Windows integrations. No polling of input contents or window titles."""

from __future__ import annotations

import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer

if sys.platform == "win32":
    import ctypes as ct
    from ctypes import wintypes as wt

    user = ct.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.restype = wt.HWND
    user.GetShellWindow.restype = wt.HWND
    user.GetDesktopWindow.restype = wt.HWND
    user.MonitorFromWindow.argtypes = (wt.HWND, wt.DWORD)
    user.MonitorFromWindow.restype = wt.HANDLE
    user.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
    user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
    user.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)

    class MonitorInfo(ct.Structure):
        _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]

    user.GetMonitorInfoW.argtypes = (wt.HANDLE, ct.POINTER(MonitorInfo))


def fullscreen(pet):
    if sys.platform != "win32":
        return False
    import os

    hwnd = user.GetForegroundWindow()
    if not hwnd or hwnd in (user.GetShellWindow(), user.GetDesktopWindow()):
        return False
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    if pid.value == os.getpid():
        return False
    name = ct.create_unicode_buffer(64)
    user.GetClassNameW(hwnd, name, 64)
    if name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return False
    monitor = user.MonitorFromWindow(hwnd, 2)
    if monitor != user.MonitorFromWindow(int(pet.winId()), 2):
        return False
    rect, info = wt.RECT(), MonitorInfo()
    info.size = ct.sizeof(info)
    if not user.GetWindowRect(hwnd, ct.byref(rect)) or not user.GetMonitorInfoW(monitor, ct.byref(info)):
        return False
    b = info.bounds
    return rect.left <= b.left and rect.top <= b.top and rect.right >= b.right and rect.bottom >= b.bottom


class Shortcuts(QAbstractNativeEventFilter):
    def __init__(self, app, show, toggle):
        super().__init__()
        self.app = app
        self.commands = {0x51A1: ("E", show), 0x51A2: ("H", toggle)}
        self.registered = []

    def enable(self):
        if sys.platform != "win32":
            return False
        if self.registered:
            return True
        for idx, (key, _) in self.commands.items():
            if not user.RegisterHotKey(None, idx, 0x4003, ord(key)):  # no repeat, Ctrl+Alt
                self.close()
                return False
            self.registered.append(idx)
        self.app.installNativeEventFilter(self)
        return True

    def close(self):
        if self.registered:
            self.app.removeNativeEventFilter(self)
            for idx in self.registered:
                user.UnregisterHotKey(None, idx)
            self.registered.clear()

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type).startswith(b"windows_"):
            msg = wt.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam in self.registered:
                QTimer.singleShot(0, self.commands[msg.wParam][1])
                return True, 0
        return False, 0
