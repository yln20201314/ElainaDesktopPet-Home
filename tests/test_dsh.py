import json
import time

import pytest
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest

from src.dsh_link import FLAG, LINK, RESULTS
from src.state_machine import PetState


def spin(app, condition):
    end = time.monotonic() + 3
    while not condition() and time.monotonic() < end:
        app.processEvents()
        QTest.qWait(4)
    assert condition()


def write(client, frame):
    client.write((json.dumps(frame) + "\n").encode("utf8"))
    client.flush()


def attach(app, pet, directory):
    dsh = pet.companion.dsh
    if not dsh.enabled:
        dsh.configure(directory)
        dsh.enable(True)
    link = json.loads((directory / LINK).read_text())
    client = QLocalSocket()
    client.connectToServer(link["pipe"])
    spin(app, lambda: client.state() == QLocalSocket.ConnectedState)
    client.write(b'{"type": "hell')
    client.flush()
    app.processEvents()
    assert not dsh.ready
    client.write(('o", "token": "' + link["token"] + '"}\n').encode())
    client.flush()
    spin(app, lambda: dsh.ready and client.canReadLine())
    assert json.loads(bytes(client.readLine())) == {"type": "ready"}
    return client


def test_disabled_by_default_distinct_profile_and_reserved_export_paths(tmp_path, pet, app):
    c = pet.companion
    d = c.dsh
    assert not d.enabled and not (tmp_path / LINK).exists()
    d.configure(tmp_path)
    assert not d.enabled
    client = attach(app, pet, tmp_path)
    first = (tmp_path / LINK).read_bytes()
    for file in (LINK, FLAG, "voice-choice-v1.txt"):
        with pytest.raises(ValueError):
            c.export_to(tmp_path / file)
    assert (tmp_path / LINK).read_bytes() == first
    d.close()
    assert (tmp_path / FLAG).exists() and not (tmp_path / LINK).exists()
    d.configure(tmp_path)
    assert d.enabled and (tmp_path / LINK).read_bytes() != first
    d.enable(False)
    assert not (tmp_path / FLAG).exists() and not (tmp_path / LINK).exists()
    client.abort()


def test_fragmented_frames_wrong_ack_and_no_replay(app, pet, tmp_path):
    d = pet.companion.dsh
    client = attach(app, pet, tmp_path)
    changes = []
    d.event.connect(changes.append)
    for _ in range(2):
        write(client, {"type": "state", "value": "working"})
    spin(app, lambda: d.state == "working")
    assert changes == ["working"]
    assert not d.submit("123456", "sk-" + "x" * 28)
    assert d.submit("123456", "只发这句话")
    assert not d.submit("123456", "禁止重复")
    spin(app, client.canReadLine)
    frame = json.loads(bytes(client.readLine()))
    assert set(frame) == {"type", "text", "code", "id"} and frame["text"] == "只发这句话"
    write(client, {"type": "ack", "id": "other", "result": "accepted"})
    QTest.qWait(20)
    assert d.pending
    client.abort()
    spin(app, lambda: not d.ready)
    assert d.result == RESULTS["unknown"] and not d.pending
    client = attach(app, pet, tmp_path)
    QTest.qWait(30)
    assert client.bytesAvailable() == 0
    write(client, {"type": "state", "value": "not-supported"})
    spin(app, lambda: not d.ready)
    assert changes == ["working"]


def test_task_review_separate_from_chat_and_two_step_send(app, panel, pet, tmp_path, monkeypatch):
    d = pet.companion.dsh
    client = attach(app, pet, tmp_path)
    panel.navigate(5)
    chat = panel.chat_pane
    chat.input.setText("聊天草稿不发给 DSH")
    assert chat.mode.count() == 3
    chat.dsh_button.click()
    page = chat.dsh_page
    assert chat.pages.currentWidget() is page
    before = chat.history.toPlainText()
    page.code.setText("123456")
    page.task.setPlainText("sk-" + "f" * 28)
    page.review.click()
    assert not page.task.toPlainText() and not page.snapshot
    page.task.setPlainText("整理一份报告")
    page.review.click()
    assert page.snapshot and not page.confirm.isEnabled()
    assert not client.canReadLine()
    page.edit.click()
    page.review.click()
    assert not page.confirm.isEnabled()
    QTest.qWait(570)
    monkeypatch.setattr(panel, "isActiveWindow", lambda: True)
    page.confirm.click()
    spin(app, client.canReadLine)
    sent = json.loads(bytes(client.readLine()))
    assert sent["text"] == "整理一份报告"
    assert d.pending and not page.code.text() and not page.task.toPlainText()
    write(client, {"type": "ack", "result": "accepted", "id": sent["id"]})
    spin(app, lambda: not d.pending)
    assert "已接收" in page.feedback.text()
    assert not client.canReadLine() and chat.history.toPlainText() == before
    assert chat.input.text() == "聊天草稿不发给 DSH" and not chat.messages
    page.code.setText("101010")
    page.task.setPlainText("不要发送")
    page.review.click()
    panel.navigate(0)
    assert not page.snapshot and not page.task.toPlainText() and not page.code.text()
    panel.navigate(5)
    assert chat.pages.currentWidget() is chat.conversation
    assert not client.canReadLine()
    client.abort()


def test_quiet_and_protected_interactions(pet, monkeypatch):
    c = pet.companion
    calls = []
    monkeypatch.setattr(pet, "_show_bubble", calls.append)
    monkeypatch.setattr(pet, "_request_debug_action", calls.append)
    pet._hide_bubble()
    c.data.options["silent"] = True
    c.dsh_reaction("done")
    c.data.options["silent"] = False
    pet._press_active = True
    c.dsh_reaction("done")
    pet._press_active = False
    pet._bubble_important = True
    c.dsh_reaction("approval")
    pet._bubble_important = False
    pet.state_machine.request_transition(PetState.SLEEP, "test", force=True)
    c.dsh_reaction("failed")
    assert not calls
    pet.state_machine.request_transition(PetState.IDLE, "test", force=True)
    c.dsh_reaction("done")
    assert calls[0] == "happy" and "完成" in calls[1]


def test_wrong_token_and_oversize(app, pet, tmp_path):
    link = pet.companion.dsh
    link.configure(tmp_path)
    link.enable(True)
    info = json.loads((tmp_path / LINK).read_bytes())
    client = QLocalSocket()
    client.connectToServer(info["pipe"])
    spin(app, lambda: client.state() == QLocalSocket.ConnectedState)
    write(client, {"type": "hello", "token": "wrong"})
    spin(app, lambda: client.state() == QLocalSocket.UnconnectedState)
    assert not link.ready
    client = attach(app, pet, tmp_path)
    client.write(b"x" * 600)
    client.flush()
    spin(app, lambda: not link.ready)


def test_plugin_link_cannot_modify_distributed_sources(tmp_path):
    from src.dsh_pane import install_copy, plugin_directory
    path = install_copy(tmp_path)
    assert path.is_relative_to(tmp_path) and install_copy(tmp_path) == path
    before = (plugin_directory() / "index.js").read_bytes()
    assert (path / "index.js").read_bytes() == before
    (path / "index.js").write_bytes(b"")
    replacement = install_copy(tmp_path)
    assert replacement != path and (replacement / "index.js").read_bytes() == before
    assert (plugin_directory() / "index.js").read_bytes() == before
