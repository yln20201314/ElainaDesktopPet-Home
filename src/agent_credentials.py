"""Opt-in API keys in the current user's local Windows Credential Manager."""

from __future__ import annotations

import ctypes as ct
import sys
from ctypes import wintypes as wt
from functools import cache

_PREFIX = "ElainaDesktopPetSource/Agent/v1/"
_GENERIC = 1  # CRED_TYPE_GENERIC
_LOCAL_MACHINE = 2  # CRED_PERSIST_LOCAL_MACHINE, same user on this computer
_NOT_FOUND = 1168
_MAX_CHARS = 1024


def valid_key(value) -> bool:
    """Only non-empty printable ASCII without whitespace may enter the bearer header."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= _MAX_CHARS
        and value.isascii()
        and value.isprintable()
        and " " not in value
    )


def _target(provider):
    if not isinstance(provider, str) or provider not in ("DeepSeek", "OpenAI"):
        raise ValueError("不支持的模型服务。")
    return _PREFIX + provider


class _Credential(ct.Structure):
    # wincred.h CREDENTIALW. Both opaque pointer fields retain native alignment.
    _fields_ = [
        ("Flags", wt.DWORD),
        ("Type", wt.DWORD),
        ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR),
        ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD),
        ("CredentialBlob", ct.c_void_p),
        ("Persist", wt.DWORD),
        ("AttributeCount", wt.DWORD),
        ("Attributes", ct.c_void_p),
        ("TargetAlias", wt.LPWSTR),
        ("UserName", wt.LPWSTR),
    ]


@cache
def _api():
    if sys.platform != "win32":
        raise OSError("仅 Windows 支持系统凭据管理器。")
    api = ct.WinDLL("advapi32.dll", use_last_error=True)
    ptr = ct.POINTER(_Credential)
    api.CredReadW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(ptr))
    api.CredReadW.restype = wt.BOOL
    api.CredWriteW.argtypes = (ptr, wt.DWORD)
    api.CredWriteW.restype = wt.BOOL
    api.CredDeleteW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD)
    api.CredDeleteW.restype = wt.BOOL
    api.CredFree.argtypes = (ct.c_void_p,)
    api.CredFree.restype = None
    return api


class KeyStore:
    """One generic credential per service. Only the native API handles are cached."""

    def __init__(self, enabled: bool = False):
        self.enabled = enabled

    def get(self, provider: str) -> str:
        target = _target(provider)
        if not self.enabled:
            return ""
        api = _api()
        ptr = ct.POINTER(_Credential)()
        if not api.CredReadW(target, _GENERIC, 0, ct.byref(ptr)):
            code = ct.get_last_error()
            if code == _NOT_FOUND:
                return ""
            raise OSError(code, "无法读取 Windows 凭据。")
        try:
            entry = ptr.contents
            size = entry.CredentialBlobSize
            if not entry.CredentialBlob or not 0 < size <= 2 * _MAX_CHARS or size % 2:
                raise OSError("已保存的凭据格式有误，请重新填写。")
            value = ct.string_at(entry.CredentialBlob, size).decode("utf-16-le", errors="replace")
            if not valid_key(value):
                raise OSError("已保存的凭据格式有误，请重新填写。")
            return value
        finally:
            api.CredFree(ptr)

    def set(self, provider: str, key: str) -> None:
        target = _target(provider)
        if not valid_key(key):
            raise ValueError("密钥应为 1 至 1024 个可打印 ASCII 字符，不能含空格。")
        if not self.enabled:
            raise OSError("此会话未启用凭据管理器。")
        api = _api()
        # Keep the byte count explicit. The UTF-16LE blob excludes the terminal NUL.
        buf = ct.create_string_buffer(key.encode("utf-16-le"))
        try:
            entry = _Credential(
                Type=_GENERIC,
                TargetName=target,
                UserName=provider,
                Persist=_LOCAL_MACHINE,
                CredentialBlob=ct.addressof(buf),
                CredentialBlobSize=ct.sizeof(buf) - 1,
            )
            if not api.CredWriteW(ct.byref(entry), 0):
                raise OSError(ct.get_last_error(), "无法写入 Windows 凭据。")
        finally:
            ct.memset(buf, 0, ct.sizeof(buf))

    def remove(self, provider: str) -> None:
        target = _target(provider)
        if not self.enabled:
            raise OSError("此会话未启用凭据管理器。")
        if not _api().CredDeleteW(target, _GENERIC, 0):
            code = ct.get_last_error()
            if code != _NOT_FOUND:
                raise OSError(code, "无法移除 Windows 凭据。")
