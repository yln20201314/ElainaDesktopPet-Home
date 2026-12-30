"""Unit tests use an in-memory WinCred double, never the signed-in user's credentials."""

import ctypes as ct
import secrets
from types import SimpleNamespace

import pytest

from src import agent_credentials as vault


@pytest.fixture(autouse=True)
def no_native_access(monkeypatch):
    monkeypatch.setattr(vault, "_api", lambda: pytest.fail("unexpected Credential Manager access"))


def test_validation_and_disabled_store():
    store = vault.KeyStore()
    assert store.get("OpenAI") == ""
    for value in ("!", "x" * 1024, "".join(chr(i) for i in range(33, 127))):
        assert vault.valid_key(value)
    for value in ("", None, True, b"opaque", "汉", "x y", "\n", "\0", "\x7f", "a" * 1025):
        assert not vault.valid_key(value)
        with pytest.raises(ValueError):
            store.set("OpenAI", value)
    with pytest.raises(OSError):
        store.set("OpenAI", "dummy")
    with pytest.raises(OSError):
        store.remove("DeepSeek")


def test_only_explicit_providers_are_allowed():
    for store in (vault.KeyStore(), vault.KeyStore(enabled=True)):
        for name in ("", "OpenAI\0", "openai", "Ollama", "../other", None, []):
            with pytest.raises(ValueError):
                store.get(name)
            with pytest.raises(ValueError):
                store.set(name, "dummy")
            with pytest.raises(ValueError):
                store.remove(name)


@pytest.fixture
def fake_api(monkeypatch):
    records = {}
    allocations = []
    api = SimpleNamespace(error=1168, records=records, allocations=allocations)

    def write(src, flags):
        entry = ct.cast(src, ct.POINTER(vault._Credential)).contents
        assert flags == entry.Flags == 0 and entry.Type == 1 and entry.Persist == 2
        assert entry.TargetName == "ElainaDesktopPetSource/Agent/v1/" + entry.UserName
        if api.error != 1168:
            return False
        records[entry.TargetName] = ct.string_at(entry.CredentialBlob, entry.CredentialBlobSize)
        return True

    def read(target, kind, flags, out):
        assert kind == 1 and flags == 0
        if target not in records:
            return False
        blob = ct.create_string_buffer(records[target])
        result = vault._Credential()
        result.CredentialBlob = ct.addressof(blob)
        result.CredentialBlobSize = len(records[target])
        allocations.append((result, blob))
        ct.cast(out, ct.POINTER(ct.POINTER(vault._Credential)))[0] = ct.pointer(result)
        return True

    def delete(target, kind, flags):
        assert kind == 1 and flags == 0
        return records.pop(target, None) is not None

    def free(ptr):
        entry, _ = allocations.pop()
        assert ct.addressof(entry) == ct.addressof(ptr.contents)

    api.CredReadW, api.CredWriteW, api.CredDeleteW, api.CredFree = read, write, delete, free
    monkeypatch.setattr(vault, "_api", lambda: api)
    monkeypatch.setattr(ct, "get_last_error", lambda: api.error, raising=False)
    return api


def test_provider_isolation_replacement_and_idempotent_removal(fake_api):
    first, second = vault.KeyStore(True), vault.KeyStore(True)
    assert first.get("DeepSeek") == ""
    value = secrets.token_hex(512)
    first.set("DeepSeek", value)
    assert secrets.compare_digest(second.get("DeepSeek"), value)
    first.set("OpenAI", "test")
    second.set("DeepSeek", "new")
    assert first.get("DeepSeek") == "new"
    first.remove("DeepSeek")
    second.remove("DeepSeek")
    assert second.get("DeepSeek") == "" and second.get("OpenAI") == "test"
    assert not fake_api.allocations


def test_corrupt_entries_fail_closed_and_always_free(fake_api):
    store = vault.KeyStore(True)
    target = "ElainaDesktopPetSource/Agent/v1/OpenAI"
    for invalid in (b"", b"x", b"\x00\xd8", b"x\x00" * 1025, "a\rb".encode("utf-16-le")):
        fake_api.records[target] = invalid
        with pytest.raises(OSError):
            store.get("OpenAI")
        assert not fake_api.allocations


def test_read_write_delete_errors_are_visible_without_exposing_the_key(fake_api):
    fake_api.error = 5
    store = vault.KeyStore(True)
    with pytest.raises(OSError):
        store.get("OpenAI")
    with pytest.raises(OSError):
        store.remove("OpenAI")
    value = secrets.token_hex(16)
    with pytest.raises(OSError) as failure:
        store.set("OpenAI", value)
    assert value not in str(failure.value) and not fake_api.records
