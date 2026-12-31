"""Check the optional helper and all native/Python code before sending it a reply."""

import hashlib
from pathlib import Path

# Maintainers can rebuild the helper and replace this digest after inspecting the build.
APPROVED_RUNTIME = "cb926fcfc4505d5d60f0b4294243a27bb38a43f63851a24243976b73fa0bb8ff"


def runtime_digest(root: Path):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix().lower()):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("unexpected link")
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix().lower()
        if name.startswith(("phrases/", "licenses/", "translation/")) and path.suffix.lower() in (
            ".txt", ".wav", ".md", ".json", ".spm", ".bin"
        ):
            continue
        if name in {"sample.wav", "sample.txt", "omnivoice.gguf", "readme.txt"}:
            continue
        digest.update(name.encode("utf8") + b"\0")
        with path.open("rb") as file:
            digest.update(hashlib.file_digest(file, "sha256").digest())
    return digest.hexdigest()


def approved(root):
    try:
        return runtime_digest(root) == APPROVED_RUNTIME
    except (OSError, ValueError):
        return False
