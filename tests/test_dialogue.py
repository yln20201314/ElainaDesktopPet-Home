"""Integration tests use the temporary profile and never record or contact a provider."""

import json

import pytest
from PySide6.QtWidgets import QMessageBox

from src.state_machine import PetState


def send(chat, text):
    chat.input.setText(text)
    chat.send_message()


def test_memory_survives_restart_without_chat_journal_or_backup(panel, pet, tmp_path):
    from src.memories import MemoryStore

    panel.navigate(5)
    chat = panel.chat_pane
    send(chat, "今天只想说说话")
    assert not pet.companion.memories.path.exists()
    send(chat, "记住，我喜欢喝热可可")
    send(chat, "请记住 我喜欢喝热可可")
    store = MemoryStore(tmp_path / "memories-v1.json")
    assert store.items == ("我喜欢喝热可可",)
    assert "说说话" not in store.path.read_text(encoding="utf8")
    chat.clear()
    send(chat, "我喜欢什么？")
    assert "喝热可可" in chat.history.toPlainText()
    assert pet.companion.flush()
    out = tmp_path / "export.json"
    pet.companion.export_to(out)
    pet.companion.import_from(out)
    assert "热可可" not in out.read_text(encoding="utf8")
    assert all("热可可" not in f.read_text(encoding="utf8") for f in tmp_path.glob("journal*.json"))
    with pytest.raises(ValueError):
        pet.companion.export_to(store.path)
    assert MemoryStore(store.path).items == store.items


@pytest.mark.parametrize(
    "raw",
    [b"!", b"x" * 40000, b'{"v":1,"items":[1]}', b'{"v":2,"items":[]}'],
    ids=["bad", "oversize", "number", "future"],
)
def test_corrupt_memories_never_get_overwritten(tmp_path, raw):
    from src.memories import MemoryStore

    path = tmp_path / "memories-v1.json"
    path.write_bytes(raw)
    store = MemoryStore(path)
    assert store.warning and store.items == ()
    with pytest.raises(ValueError):
        store.add("测试")
    assert path.read_bytes() == raw


def test_memory_limits_and_write_failure_are_transactional(tmp_path, monkeypatch):
    from src import memories

    path = tmp_path / "memories-v1.json"
    store = memories.MemoryStore(path)
    for bad in ("", "  ", "带\n换行", "🌠" * (memories.MAX_CHARS + 1), "\x00", "密\udfff码"):
        with pytest.raises(ValueError):
            store.add(bad)
    for i in range(memories.MAX_COUNT):
        store.add(str(i))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        store.add("不能覆盖旧值")

    def fail(*args):
        raise OSError("full")

    monkeypatch.setattr(memories, "atomic_write", fail)
    with pytest.raises(OSError):
        store.remove(0)
    assert store.items[0] == "0" and path.read_bytes() == before


def test_memory_manager_add_edit_delete_clear_and_cancel(panel, pet, monkeypatch):
    panel.navigate(5)
    chat = panel.chat_pane
    chat.memory_button.click()
    editor = chat.editor
    assert editor.isVisible()
    editor.draft.setText("午后散步")
    editor.save_button.click()
    assert pet.companion.memories.items == ("午后散步",)
    editor.entries.setCurrentRow(0)
    editor.edit_button.click()
    assert editor.draft.text() == "午后散步"
    editor.draft.setText("晚上散步")
    editor.save_button.click()
    editor.draft.setText("看星星")
    editor.save_button.click()
    assert pet.companion.memories.items == ("晚上散步", "看星星")
    editor.entries.setCurrentRow(1)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    editor.erase_button.click()
    assert len(pet.companion.memories.items) == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    editor.erase_button.click()
    assert pet.companion.memories.items == ("晚上散步",)
    editor.empty_button.click()
    assert pet.companion.memories.items == ()
    editor.back_button.click()
    assert chat.input.isVisible()


@pytest.mark.parametrize("provider", ["", "Ollama", "OpenAI", "DeepSeek"])
def test_memory_queries_stay_local_and_private_in_all_modes(panel, pet, monkeypatch, provider):
    from src.chat_dialog import PROVIDERS

    panel.navigate(5)
    chat = panel.chat_pane
    if provider in PROVIDERS:
        monkeypatch.setenv(PROVIDERS[provider][0], "test-only")
        chat.setup.cloud = provider
    chat.mode.setCurrentIndex(1 if provider in PROVIDERS else 2 if provider else 0)
    assert chat.provider() == provider
    monkeypatch.setattr(chat.network, "post", lambda *a: pytest.fail("private memory left device"))
    said = []
    monkeypatch.setattr(pet.companion, "speak", said.append)
    send(chat, "记住：我喜欢草莓面包")
    send(chat, "你记得我喜欢什么吗？")
    send(chat, "查看记忆")
    send(chat, "忘记所有记忆")
    assert "草莓面包" in chat.history.toPlainText()
    assert not chat.messages and all("草莓面包" not in line for line in said)
    assert pet.companion.memories.items == ("我喜欢草莓面包",)


def test_private_todo_never_spoken_and_chat_can_control_only_pet(panel, pet, monkeypatch):
    panel.navigate(5)
    chat = panel.chat_pane
    pet.companion.data.add("机密事项")
    said = []
    monkeypatch.setattr(pet.companion, "speak", said.append)
    send(chat, "今天的待办")
    assert "机密事项" in chat.history.toPlainText()
    assert all("机密事项" not in line for line in said)
    send(chat, "坐下")
    pet.player.update(900)
    assert pet.state_machine.current == PetState.SIT
    send(chat, "我不想让你睡觉")
    assert pet.state_machine.current == PetState.SIT
    send(chat, "睡觉。")
    assert pet.state_machine.current == PetState.SLEEP
    send(chat, "醒醒")
    pet.player.update(2200)
    assert pet.state_machine.current == PetState.IDLE
    pet.companion.data.errands.clear()


def test_transient_windows_file_lock_retries_without_losing_old_data(tmp_path, monkeypatch):
    from src import journal

    path = tmp_path / "samples.json"
    path.write_bytes(b"old")
    calls = []
    replace = journal.os.replace

    def busy(source, dest):
        calls.append(1)
        if len(calls) < 3:
            assert path.read_bytes() == b"old"
            error = PermissionError()
            error.winerror = 5
            raise error
        replace(source, dest)

    monkeypatch.setattr(journal.os, "replace", busy)
    journal.atomic_write(path, b"new")
    assert len(calls) == 3 and path.read_bytes() == b"new"


def test_voice_helper_never_opens_audio_on_invalid_input_and_supports_offline_check(monkeypatch):
    import subprocess
    from src.voice_input import helper_path, speech_environment

    helper = helper_path()
    if not helper.is_file():
        pytest.skip("developer tree without optional Windows speech helper")
    monkeypatch.setenv("ELAINA_SOURCE_DEEPSEEK_API_KEY", "test-only")
    clean = speech_environment()
    assert not clean.contains("ELAINA_SOURCE_DEEPSEEK_API_KEY")
    env = {k: clean.value(k) for k in clean.keys()}

    def run(*args):
        return subprocess.run(
            [str(helper), *args],
            capture_output=True,
            timeout=18,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=env,
        )

    assert run().returncode == 2
    assert run("--listen", "unexpected").returncode == 2
    probe = run("--check")
    assert probe.returncode in (0, 3, 4)
    assert not probe.stdout and not probe.stderr
    if probe.returncode == 0:
        proof = run("--self-test")
        assert proof.returncode in (0, 8)
        if proof.returncode == 0:
            assert proof.stdout.decode("utf8").strip()
        assert not proof.stderr


def test_real_voice_to_draft_without_mic_provider_or_unintended_send(panel, pet, monkeypatch):
    from PySide6.QtCore import QProcess
    from PySide6.QtTest import QTest
    from src import voice_input

    if not voice_input.helper_path().is_file():
        pytest.skip("optional .NET bridge is not built")
    panel.navigate(5)
    chat = panel.chat_pane
    monkeypatch.setenv("ELAINA_SOURCE_OPENAI_API_KEY", "offline-test")
    chat.setup.cloud = "OpenAI"
    chat.mode.setCurrentIndex(1)
    assert chat.provider() == "OpenAI"
    monkeypatch.setattr(chat.network, "post", lambda *a: pytest.fail("draft was sent"))

    class SyntheticProcess(QProcess):
        def start(self, program, args):
            assert args == ["--listen"]
            assert not self.processEnvironment().contains("ELAINA_SOURCE_OPENAI_API_KEY")
            super().start(program, ["--self-test"])

    monkeypatch.setattr(voice_input, "QProcess", SyntheticProcess)
    before = chat.history.toPlainText()
    chat.input.setText("你看，")
    chat.voice_button.click()
    assert chat.dictation.active and pet.companion.listening
    chat.send_message()
    assert not chat.input.isEnabled() and not chat.send_button.isEnabled()
    for _ in range(180):
        if not chat.dictation.active:
            break
        QTest.qWait(100)
    assert not chat.dictation.active and not pet.companion.listening
    assert chat.input.isEnabled() and chat.send_button.isEnabled()
    assert chat.history.toPlainText() == before and not chat.reply
    if not chat.input.text().startswith("你看，") or chat.input.text() == "你看，":
        assert "语音包" in chat.status.text() or "识别" in chat.status.text()
    else:
        assert "确认" in chat.status.text()


@pytest.mark.parametrize("stop", ["button", "page", "mode", "hide", "editor", "timeout", "quiet"])
def test_voice_aborts_on_context_change_without_microphone(panel, pet, monkeypatch, stop, tmp_path):
    from PySide6.QtCore import QProcess
    from src import voice_input

    class SimulatedProcess(QProcess):
        killed = False

        def start(self, program, args):
            assert args == ["--listen"]

        def kill(self):
            self.killed = True

    monkeypatch.setattr(voice_input, "QProcess", SimulatedProcess)
    monkeypatch.setattr(voice_input, "helper_path", lambda: tmp_path / "simulated")
    (tmp_path / "simulated").touch()
    panel.navigate(5)
    chat = panel.chat_pane
    chat.input.setText("草稿")
    chat.voice_button.click()
    process = chat.dictation.process
    assert process and chat.dictation.active and chat.dictation.limit.isActive()
    if stop == "button":
        chat.voice_button.click()
    elif stop == "page":
        panel.navigate(0)
    elif stop == "mode":
        chat.mode.setCurrentIndex(2)
    elif stop == "hide":
        panel.hide()
    elif stop == "editor":
        chat.memory_button.click()
    elif stop == "timeout":
        chat.dictation.limit.timeout.emit()
    elif stop == "quiet":
        pet.companion.option("silent", True)
    assert process.killed and not chat.dictation.active and not pet.companion.listening
    assert not chat.dictation.limit.isActive()
    process.finished.emit(0, QProcess.NormalExit)
    if stop != "mode":
        assert chat.input.text() == "草稿"
    assert chat.send_button.isEnabled() and chat.input.isEnabled()


def test_missing_voice_helper_keeps_text_chat(panel, tmp_path, monkeypatch):
    from src import voice_input

    monkeypatch.setattr(voice_input, "helper_path", lambda: tmp_path / "missing")
    panel.navigate(5)
    chat = panel.chat_pane
    chat.voice_button.click()
    assert "组件" in chat.status.text()
    assert not chat.dictation.active and chat.input.isEnabled()
    send(chat, "你是谁")
    assert "魔女" in chat.history.toPlainText()


@pytest.mark.parametrize("provider", ["OpenAI", "DeepSeek"])
def test_ambiguous_private_commands_never_fall_through_to_online(panel, pet, monkeypatch, provider):
    from src.chat_dialog import PROVIDERS

    panel.navigate(5)
    chat = panel.chat_pane
    monkeypatch.setenv(PROVIDERS[provider][0], "offline-test")
    chat.setup.cloud = provider
    chat.mode.setCurrentIndex(1)
    assert chat.provider() == provider
    monkeypatch.setattr(chat.network, "post", lambda *a: pytest.fail("private input left device"))
    for phrase in (
        "记住：私人甲\n私人乙",
        "请，记住我的住址是花园街",
        "帮我 记住，喜欢甜点",
        "你还记得我的偏好吗",
        "请帮我忘记，私人甲",
        "请记 住：这条不要上传",
        "请记下这条隐私",
        "别忘记我的个人信息",
    ):
        send(chat, phrase)
        assert not chat.messages and chat.reply is None
    assert all("\n" not in item for item in pet.companion.memories.items)


def test_late_response_after_focus_lost_does_not_speak(panel, pet, monkeypatch):
    panel.navigate(5)
    chat = panel.chat_pane
    spoken = []
    monkeypatch.setattr(pet.companion, "speak", spoken.append)
    monkeypatch.setattr(panel, "isActiveWindow", lambda: False)
    chat.answer("测试句")
    assert not spoken and "测试句" in chat.history.toPlainText()
    monkeypatch.setattr(panel, "isActiveWindow", lambda: True)
    chat.answer("欢迎回来")
    assert spoken == ["欢迎回来"]


def test_author_links_only_open_or_copy_on_request(panel, app, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    opened = []
    copied = []

    class FakeClipboard:
        def setText(self, text):
            copied.append(text)

    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    monkeypatch.setattr(QApplication, "clipboard", lambda: FakeClipboard())
    panel.navigate(4)
    panel.task.setText("保留我的草稿")
    panel.author_button.click()
    app.processEvents()
    page = panel.author
    assert page.isVisible() and not opened and not copied
    for name in ("抖音", "B 站", "GitHub"):
        page.copy_buttons[name].click()
        page.open_buttons[name].click()
    assert copied == ["yln201314999", "1736824114", "yln20201314"]
    assert opened == [
        "https://www.douyin.com/search/yln201314999",
        "https://space.bilibili.com/1736824114",
        "https://github.com/yln20201314",
    ]
    QTest.keyClick(page.back, Qt.Key_Escape)
    assert panel.current == 4 and panel.task.isVisible() and panel.task.text() == "保留我的草稿"


@pytest.mark.parametrize("theme", ["light", "night"])
def test_author_and_dialogue_compact_layout(panel, app, theme):
    panel.resize(780, 520)
    panel.c.option("theme", theme)
    panel.author_button.click()
    for _ in range(3):
        app.processEvents()
    assert panel.author.horizontalScrollBar().maximum() == 0
    assert panel.author.verticalScrollBar().maximum() == 0
    assert panel.author_button.geometry().right() < panel.author_button.parentWidget().width()
    panel.author.back.click()
    panel.navigate(5)
    chat = panel.chat_pane
    app.processEvents()
    assert chat.minimumSizeHint().width() <= chat.width()
    chat.memory_button.click()
    app.processEvents()
    assert chat.editor.minimumSizeHint().width() <= chat.width()
    assert chat.editor.entries.height() > 75


def test_named_recall_food_and_drink_respect_deletion_without_changing_settings(panel, pet):
    panel.navigate(5)
    chat = panel.chat_pane
    name = pet.companion.data.options["nickname"]
    for line in ("记住我叫小星", "记住，我喜欢喝红茶", "记住，我喜欢吃苹果"):
        send(chat, line)
    chat.clear()
    send(chat, "我叫什么名字？")
    assert "小星" in chat.history.toPlainText()
    assert pet.companion.data.options["nickname"] == name
    chat.clear()
    send(chat, "我喜欢喝什么？")
    assert "红茶" in chat.history.toPlainText() and "苹果" not in chat.history.toPlainText()
    pet.companion.memories.remove(1)
    chat.clear()
    send(chat, "我喜欢喝什么？")
    assert "红茶" not in chat.history.toPlainText() and "苹果" not in chat.history.toPlainText()


def test_chat_voice_toggle_is_opt_in_and_tracks_settings(panel, pet, monkeypatch):
    panel.navigate(5)
    chat = panel.chat_pane
    sample = []
    monkeypatch.setattr(pet.companion, "speak", sample.append)
    assert not chat.read_aloud.isChecked()
    chat.read_aloud.click()
    assert pet.companion.data.options["voice"] and len(sample) == 1
    panel.navigate(7)
    assert panel._checks["voice"].isChecked()
    panel._checks["voice"].click()
    assert not chat.read_aloud.isChecked() and not pet.companion.data.options["voice"]


def test_release_guard_refuses_missing_voice_and_unrelated_executables(tmp_path, monkeypatch):
    from tools import package_release

    internal = tmp_path / "_internal"
    internal.mkdir()
    voice = internal / "ElainaVoice.exe"
    (tmp_path / "ElainaDesktopPetSource.exe").touch()
    (internal / package_release.PACK).touch()
    for name in ("LICENSE", "CREDITS.txt"):
        (tmp_path / name).write_bytes((package_release.ROOT / name).read_bytes())
    with pytest.raises(RuntimeError):
        package_release.validate_bundle(tmp_path)
    voice.touch()
    monkeypatch.setattr(package_release, "VOICE", voice)
    package_release.validate_bundle(tmp_path)
    extra = internal / "other.exe"
    extra.touch()
    with pytest.raises(RuntimeError):
        package_release.validate_bundle(tmp_path)
    extra.unlink()
    (internal / "memories-v1.json").write_text("{}", encoding="utf8")
    with pytest.raises(RuntimeError):
        package_release.validate_bundle(tmp_path)


@pytest.mark.parametrize("provider", ["DeepSeek", "OpenAI"])
def test_post_after_memory_commands_contains_no_notes_or_journal(panel, monkeypatch, provider):
    from src.chat_dialog import PROVIDERS
    from PySide6.QtCore import QObject, Signal

    class Pending(QObject):
        finished = Signal()
        downloadProgress = Signal(int, int)

        def abort(self):
            self.finished.emit()

    sent = []

    def fake_post(request, body):
        sent.append(json.loads(bytes(body)))
        return Pending()

    panel.navigate(5)
    chat = panel.chat_pane
    monkeypatch.setenv(PROVIDERS[provider][0], "offline-test")
    monkeypatch.setattr(chat.network, "post", fake_post)
    chat.setup.cloud = provider
    chat.mode.setCurrentIndex(1)
    assert chat.provider() == provider
    panel.j.add("不要上传的任务")
    send(chat, "记住，我喜欢草莓奶茶")
    send(chat, "查看记忆")
    send(chat, "你还记得我喜欢什么吗？")
    send(chat, "说个故事吧")
    assert len(sent) == 1
    messages = sent[0].get("input", sent[0].get("messages"))
    assert [item for item in messages if item["role"] != "system"] == [
        {"role": "user", "content": "说个故事吧"}
    ]
    assert "草莓奶茶" not in str(sent) and "不要上传的任务" not in str(sent)
    chat.cancel()

def test_invisible_qa_panel_does_not_request_desktop_focus(panel, pet, monkeypatch):
    calls = []
    monkeypatch.setattr(panel, "activateWindow", lambda: calls.append("activate"))
    monkeypatch.setattr(panel, "raise_", lambda: calls.append("raise"))
    pet.companion.open(5)
    assert panel.chat_pane.isVisible()
    assert not calls
