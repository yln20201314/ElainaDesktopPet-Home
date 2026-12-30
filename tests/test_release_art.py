"""Regression checks for release provenance and offline artwork reads."""

import hashlib
from pathlib import Path

import pytest

from src import artwork
from src.version import AUTHOR_HANDLE, VERSION
from tools import package_release


def test_reject_unverified_artwork_before_registering(tmp_path):
    missing = hashlib.sha256(b"expected").hexdigest()
    for data in (None, b"bad archive"):
        if data is not None:
            (tmp_path / artwork.PACK).write_bytes(data)
        with pytest.raises(ValueError, match=AUTHOR_HANDLE):
            artwork.mount_artwork(tmp_path, missing)


def test_mounted_artwork_has_no_loose_fallback(tmp_path, monkeypatch):
    image = tmp_path / "assets" / "scenes" / "unlisted.png"
    image.parent.mkdir(parents=True)
    image.touch()
    assert artwork.artwork_exists(image)
    monkeypatch.setattr(artwork, "_mounted", tmp_path)
    assert not artwork.artwork_exists(image)
    assert artwork.artwork_path(image).startswith(f":/ElainaDesktopPetSource/{AUTHOR_HANDLE}/")
    with pytest.raises(ValueError):
        artwork.artwork_path(tmp_path / "assets/../a.png")


def test_release_rejects_loose_png_missing_pack_or_rewritten_credit(tmp_path, monkeypatch):
    internal = tmp_path / "_internal"
    internal.mkdir()
    helper = internal / "ElainaVoice.exe"
    helper.touch()
    monkeypatch.setattr(package_release, "VOICE", helper)
    credits = tmp_path / "CREDITS.txt"
    credits.write_bytes((package_release.ROOT / credits.name).read_bytes())
    with pytest.raises(RuntimeError, match="artwork"):
        package_release.validate_bundle(tmp_path)
    (internal / artwork.PACK).touch()
    with pytest.raises(RuntimeError, match="license"):
        package_release.validate_bundle(tmp_path)
    (tmp_path / "LICENSE").write_bytes((package_release.ROOT / "LICENSE").read_bytes())
    package_release.validate_bundle(tmp_path)
    loose = internal / "one.png"
    loose.touch()
    with pytest.raises(RuntimeError, match="artwork"):
        package_release.validate_bundle(tmp_path)
    loose.unlink()
    credits.write_text("incorrect")
    with pytest.raises(RuntimeError, match="attribution"):
        package_release.validate_bundle(tmp_path)


def test_attribution_is_consistent():
    root = Path(__file__).resolve().parents[1]
    for rel in ("CREDITS.txt", "README.md", "tools/version.txt", "licenses/NOTICE.txt"):
        text = (root / rel).read_text(encoding="utf-8")
        assert AUTHOR_HANDLE in text and VERSION in text
    assert AUTHOR_HANDLE in (root / "native/VoiceInput.cs").read_text(encoding="utf-8")


def test_source_uses_separate_settings_and_credentials(pet):
    from src import agent, agent_credentials

    assert pet.startup_manager.value_name == "ElainaDesktopPetSource"
    assert agent_credentials._PREFIX == "ElainaDesktopPetSource/Agent/v1/"
    for service, (key, *_) in agent.PROVIDERS.items():
        assert key == f"ELAINA_SOURCE_{service.upper()}_API_KEY"
    assert package_release.EXE == "ElainaDesktopPetSource.exe"
