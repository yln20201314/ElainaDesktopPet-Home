"""In-memory, top-level file plans for folders selected in the local user interface.

No model arguments, content reads, recursive operations, or overwrite fallbacks.
The UI keeps the preview local and calls Plan.apply only after confirmation.
"""

from __future__ import annotations

import ctypes
import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

_OUTPUT = "伊蕾娜整理"
_EXTENSIONS = {
    suffix: group
    for group, suffixes in {
        "图片": ".jpg .jpeg .png .webp .gif .bmp .heic .avif .tif .tiff",
        "文档": ".pdf .txt .doc .docx .xls .xlsx .ppt .pptx .md .rtf .csv .odt .ods .odp",
        "音频": ".wav .mp3 .flac .aac .m4a .opus .ogg .wma",
        "视频": ".mp4 .mkv .avi .mov .wmv .webm .m4v .flv",
        "压缩包": ".zip .7z .rar .tar .gz .xz .bz2",
    }.items()
    for suffix in suffixes.split()
}
_UNSAFE = (
    stat.FILE_ATTRIBUTE_HIDDEN
    | stat.FILE_ATTRIBUTE_SYSTEM
    | stat.FILE_ATTRIBUTE_REPARSE_POINT
    | stat.FILE_ATTRIBUTE_OFFLINE
    | stat.FILE_ATTRIBUTE_DEVICE
    | stat.FILE_ATTRIBUTE_TEMPORARY
)
_Move = tuple[Path, Path]
_Stamp = tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _Batch:
    root: Path
    moves: tuple[_Move, ...]
    _identity: tuple[int, int] = field(repr=False)
    _stamps: tuple[_Stamp, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Plan(_Batch):
    skipped: int

    def apply(self) -> Result:
        return _run(self, undo=False)


@dataclass(frozen=True, slots=True)
class Result(_Batch):
    failed: int
    # Only undo can have unfinished moves. Their direction and file stamps
    # match the original apply result, so the same preview can be used again.
    retry: Result | None = field(default=None, repr=False)

    def undo(self) -> Result:
        return _run(self, undo=True)


def _protected(root: Path) -> bool:
    if _OUTPUT in root.parts or root == Path.home():
        return True
    if os.name == "nt":
        if root.parts[1].casefold() in {
            "windows",
            "program files",
            "program files (x86)",
            "programdata",
            "boot",
            "recovery",
            "system volume information",
            "$recycle.bin",
        }:
            return True
        for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA"):
            if os.environ.get(name) and root.is_relative_to(os.environ[name]):
                return True
        if os.environ.get("LOCALAPPDATA"):
            local = Path(os.environ["LOCALAPPDATA"])
            if root.is_relative_to(local) and not root.is_relative_to(local / "Temp"):
                return True
    runtime = Path(sys.executable).parent
    if runtime != runtime.parent and root.is_relative_to(runtime):
        return True
    if getattr(sys, "frozen", False):
        return False
    project = Path(__file__).resolve().parents[1]
    return root == project or any(
        root.is_relative_to(project / p)
        for p in ("src", "assets", "config", "dist", "native", "tests", "tools", "docs", "licenses")
    )


def _directory(path: Path, *, ancestor=False) -> tuple[int, int]:
    info = path.lstat()
    forbidden = stat.FILE_ATTRIBUTE_REPARSE_POINT if ancestor else _UNSAFE
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & forbidden:
        raise ValueError("请选择普通本机文件夹。")
    return info.st_dev, info.st_ino


def _root_id(path: Path) -> tuple[int, int]:
    for parent in reversed(path.parents):
        _directory(parent, ancestor=True)
    return _directory(path)


def _reserved(name: str) -> bool:
    """Validate one Windows component, including on Python 3.10–3.12."""
    if ":" in name:
        return True
    native = getattr(os.path, "isreserved", None)
    if native is not None:
        return native(name)
    if name.endswith((" ", ".")) or any(ord(ch) < 32 or ch in '<>"|?*/\\' for ch in name):
        return True
    stem = name.partition(".")[0].rstrip(" ").upper()
    return stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} or (
        len(stem) == 4 and stem[:3] in ("COM", "LPT") and stem[-1] in "123456789¹²³"
    )


def _root(folder: Path) -> tuple[Path, tuple[int, int]]:
    if (
        not isinstance(folder, Path)
        or not folder.is_absolute()
        or folder.parent == folder
        or ".." in folder.parts
    ):
        raise ValueError("请选择本机文件夹，不能选择整个磁盘。")
    if os.name == "nt" and (
        len(folder.drive) != 2
        or not folder.drive.endswith(":")
        or any(_reserved(part) for part in folder.parts[1:])
        or ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) not in (2, 3)
    ):
        raise ValueError("请选择本机文件夹。")
    # Check every component before resolving 8.3 aliases, including junctions.
    identity = _root_id(folder)
    root = folder.resolve(strict=True)
    if _protected(root) or _root_id(root) != identity:
        raise ValueError("请避开应用、系统和整理结果目录。")
    return root, identity


def _change_time(path: Path) -> int:
    """Detect in-place edits even when an editor restores the original mtime."""
    if os.name != "nt":
        return path.lstat().st_ctime_ns
    # On Windows st_ctime can mean creation time. Open attributes only, with
    # FILE_FLAG_OPEN_REPARSE_POINT. Do not follow links or load file contents.
    import _winapi

    handle = _winapi.CreateFile(str(path), 0x80, 1 | 4, 0, _winapi.OPEN_EXISTING, 0x00200000, 0)
    try:
        # FILE_BASIC_INFO holds four LARGE_INTEGER timestamps, then flags + padding.
        info = (ctypes.c_int64 * 5)()
        if not ctypes.windll.kernel32.GetFileInformationByHandleEx(
            ctypes.c_void_p(handle), 0, info, ctypes.sizeof(info)
        ):
            raise ctypes.WinError()
        return info[3]
    finally:
        _winapi.CloseHandle(handle)


def _stamp(path: Path) -> _Stamp:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & _UNSAFE
    ):
        raise ValueError("文件不可整理。")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, _change_time(path)


def _target(root: Path, source: Path) -> Path:
    group = _EXTENSIONS.get(source.suffix.lower())
    if (
        not group
        or source.parent != root
        or source.name.startswith((".", "~$"))
        or not source.name.isprintable()
        or (os.name == "nt" and _reserved(source.name))
    ):
        raise ValueError("跳过不支持的文件。")
    return root / _OUTPUT / group / source.name


def _check_destination(path: Path, *, create=False):
    for parent in (path.parent.parent, path.parent):
        try:
            _directory(parent)
        except FileNotFoundError:
            if not create:
                return
            parent.mkdir()
            _directory(parent)
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise FileExistsError("同名文件已存在。")


def scan(folder: Path) -> Plan:
    """Preview only. Even the category directories are created at apply time."""
    root, identity = _root(folder)
    moves, stamps = [], []
    skipped = 0
    for source in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        try:
            target = _target(root, source)
            stamp = _stamp(source)
            _check_destination(target)
        except (OSError, ValueError):
            skipped += 1
            continue
        moves.append((source, target))
        stamps.append(stamp)
    return Plan(root, tuple(moves), identity, tuple(stamps), skipped)


def _rename(source: Path, target: Path):
    # Never use replace or a copy/delete fallback. Protect even a destination
    # that appears between preview, verification and the rename itself.
    if os.name == "nt":
        source.rename(target)
    elif sys.platform.startswith("linux"):
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if not rename or rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            raise OSError("无法安全移动文件。")
    else:
        raise OSError("当前平台不支持安全移动。")


def _run(batch: _Batch, *, undo: bool) -> Result:
    moved, stamps = [], []
    pending, original_stamps = [], []
    for (flat, grouped), expected in zip(batch.moves, batch._stamps, strict=True):
        source, target = (grouped, flat) if undo else (flat, grouped)
        try:
            if _root_id(batch.root) != batch._identity or grouped != _target(batch.root, flat):
                raise ValueError("目录已变化。")
            if not undo:
                if _stamp(source) != expected:
                    continue
                _check_destination(target, create=True)
                if _root_id(batch.root) != batch._identity:
                    continue
            # Directory creation may take time. Check again just before rename.
            _directory(grouped.parent.parent)
            _directory(grouped.parent)
            if _stamp(source) != expected:
                raise ValueError("文件已变化。")
            _rename(source, target)
        except (OSError, ValueError):
            if undo:
                pending.append((flat, grouped))
                original_stamps.append(expected)
            continue
        moved.append((source, target))
        # Rename itself can change metadata. Keep the original file identity and
        # payload timestamps. If post-move metadata is unavailable, deny undo.
        try:
            stamps.append((*expected[:-1], _change_time(target)))
        except OSError:
            stamps.append(())
    retry = None
    if pending:
        retry = Result(batch.root, tuple(pending), batch._identity, tuple(original_stamps), 0)
    return Result(
        batch.root, tuple(moved), batch._identity, tuple(stamps), len(batch.moves) - len(moved), retry
    )
