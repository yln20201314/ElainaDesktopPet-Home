"""Qt paths for the release artwork. A source checkout still reads loose PNGs."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import QFile, QResource

from .version import AUTHOR_HANDLE, VERSION

PACK = "ElainaArt.rcc"
PREFIX = f"/ElainaDesktopPetSource/{AUTHOR_HANDLE}"
_mounted: Path | None = None


def artwork_path(path: Path) -> str:
    if _mounted is None:
        return str(path)
    rel = path.relative_to(_mounted)
    if ".." in rel.parts or not is_artwork(rel):
        raise ValueError("无效的图像资源路径。")
    return f":{PREFIX}/{rel.as_posix()}"


def artwork_exists(path: Path) -> bool:
    return path.is_file() if _mounted is None else QFile.exists(artwork_path(path))


def is_artwork(path: Path) -> bool:
    return path.parts[:1] == ("assets",) and path.suffix.lower() == ".png"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def mount_artwork(root: Path, expected: str) -> None:
    """Check against the digest bundled in the executable before parsing Qt data."""
    global _mounted
    archive = root / PACK
    message = (
        f"图片资源缺失或与 v{VERSION} 不匹配。请从 @{AUTHOR_HANDLE} 提供的渠道"
        "获取完整压缩包，解压到新文件夹。无需删除个人手帐。"
    )
    try:
        if archive.is_symlink() or digest(archive) != expected:
            raise ValueError(message)
    except OSError as exc:
        raise ValueError(message) from exc
    if not QResource.registerResource(str(archive)):
        raise ValueError(message)
    _mounted = root
