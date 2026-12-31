"""Agent acceptance tests. No personal credentials, paid calls or desktop operations."""

import json

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtTest import QTest


@pytest.fixture
def chat(panel):
    panel.navigate(5)
    return panel.chat_pane


def send(chat, text):
    chat.input.setText(text)
    chat.send_message()


def assert_latest_visible(history):
    cursor = QTextCursor(history.document())
    cursor.movePosition(QTextCursor.End)
    rect = history.cursorRect(cursor)
    assert 0 <= rect.top() <= rect.bottom() < history.viewport().height()
    bar = history.verticalScrollBar()
    assert bar.value() == bar.maximum()


@pytest.mark.parametrize("size", [(780, 520), (995, 755)])
def test_latest_reply_stays_visible_when_speech_status_changes(chat, panel, size):
    panel.resize(*size)
    for _ in range(8):
        send(chat, "你好")
    QTest.qWait(30)
    assert chat.history.verticalScrollBar().maximum() > 0
    chat.append(True, "你真好")
    chat.answer("谢谢你，我也很高兴遇见你。", speak=False)
    reader = chat.companion.japanese
    for status in ("伊蕾娜正在朗读 · 日语", "正在准备日语朗读，首次加载可能较慢…" * 3, ""):
        reader._status(status)
        QTest.qWait(35)
        assert_latest_visible(chat.history)
    assert chat.history.toPlainText().endswith("谢谢你，我也很高兴遇见你。")


def test_resize_and_speech_preserve_manual_scrolling_until_next_send(chat, panel):
    panel.resize(995, 755)
    for _ in range(12):
        send(chat, "你好")
    QTest.qWait(30)
    bar = chat.history.verticalScrollBar()
    bar.setValue(40)
    chat.companion.japanese._status("正在合成下一句…")
    QTest.qWait(30)
    assert bar.value() == 40
    send(chat, "我喜欢你")
    QTest.qWait(30)
    assert_latest_visible(chat.history)
    panel.resize(780, 520)
    QTest.qWait(40)
    assert_latest_visible(chat.history)


def test_three_modes_and_first_run(chat, pet):
    assert [chat.mode.itemText(i) for i in range(chat.mode.count())] == ["普通模式", "智能模式", "本地模式"]
    assert chat.mode.currentIndex() == 0
    send(chat, "添加待办 整理笔记，然后专注25分钟")
    assert chat.review.isVisible() and not pet.companion.data.errands
    assert not pet.focus_timer.active
    chat.review.confirm.click()
    assert pet.companion.data.errands[0]["text"] == "整理笔记"
    assert pet.focus_timer.active and pet.companion.data.timer["seconds"] == 1500
    assert not chat.review.isVisible()


def test_cancel_stale_plan(chat, panel, pet):
    send(chat, "10分钟后提醒我喝水")
    assert chat.review.isVisible()
    panel.navigate(0)
    panel.navigate(5)
    chat.review.confirm.click()
    assert not pet.companion.data.errands
    send(chat, "专注15分钟")
    chat.mode.setCurrentIndex(1)
    assert not chat.review.isVisible() and not pet.focus_timer.active


def test_private_inputs_and_missing_key(chat, monkeypatch):
    monkeypatch.setattr(chat.network, "post", lambda *_: pytest.fail("unexpected network"))
    chat.mode.setCurrentIndex(1)
    send(chat, "你好")
    assert "Key" in chat.status.text() and chat.input.text() == "你好"
    send(chat, "记住，我喜欢吃芒果")
    send(chat, "添加待办 查收私人邮件")
    assert chat.review.isVisible()
    chat.review.confirm.click()
    send(chat, "今天的待办")
    assert not chat.messages and "私人邮件" in chat.history.toPlainText()


@pytest.mark.parametrize(
    "step",
    [
        {"action": "shell", "value": "x"},
        {"action": "focus", "value": "181"},
        {"action": "organize", "value": "C:\\Users"},
        {"action": "search", "value": "a\nb"},
        {"action": "open", "value": "custom.exe"},
        {"action": "task", "value": "x", "file": "y"},
        {"action": "task", "value": 123},
        {"action": "pet", "value": "reset"},
    ],
)
def test_invalid_tool_plans(step):
    from src.agent import validate_plan

    with pytest.raises(ValueError):
        validate_plan({"steps": [step]})


class Reply(QObject):
    finished = Signal()
    downloadProgress = Signal(int, int)
    aborted = False
    code = 200

    def abort(self):
        self.aborted = True
        self.finished.emit()

    def error(self):
        return QNetworkReply.NoError

    def attribute(self, key):
        return self.code

    def readAll(self):
        return self.data

    def complete(self, data, code=200):
        self.code = code
        self.data = json.dumps(data).encode()
        self.finished.emit()


def capture(manager, monkeypatch):
    records = []

    def save(req, data=None):
        reply = Reply()
        assert req.attribute(QNetworkRequest.RedirectPolicyAttribute) == QNetworkRequest.ManualRedirectPolicy
        records.append((req, json.loads(bytes(data)) if data else {}, reply))
        return reply

    monkeypatch.setattr(manager, "post", save)
    monkeypatch.setattr(manager, "get", save)
    return records


def setup_cloud(chat, name):
    chat.configure.click()
    cfg = chat.setup
    cfg.provider.setCurrentText(name)
    cfg.key.setText("test-session-value")
    cfg.apply.click()
    assert cfg.key.text() == "" and chat.mode.currentIndex() == 1 and chat.provider() == name


def test_provider_plan_is_not_a_shell(chat, monkeypatch, pet):
    records = capture(chat.network, monkeypatch)
    setup_cloud(chat, "OpenAI")
    send(chat, "帮我做个番茄钟吧")
    req, body, r = records[-1]
    assert req.url().host() == "api.openai.com" and body["tools"]
    assert bytes(req.rawHeader("Authorization")) == b"Bearer test-session-value"
    r.complete(
        {
            "output": [
                {
                    "type": "function_call",
                    "call_id": "call_a",
                    "name": "propose",
                    "arguments": json.dumps({"steps": [{"action": "focus", "value": "25"}]}),
                }
            ]
        }
    )
    assert chat.review.isVisible() and not pet.focus_timer.active
    chat.review.reject.click()
    assert not pet.focus_timer.active and not chat.messages
    send(chat, "试试别的")
    records[-1][-1].complete(
        {"output": [{"type": "function_call", "call_id": "call_b", "name": "exec", "arguments": "{}"}]}
    )
    assert not chat.review.isVisible() and not chat.messages


def test_local_preflight_and_no_cloud_fallback(chat, monkeypatch):
    cloud = capture(chat.network, monkeypatch)
    local = capture(chat.local, monkeypatch)
    chat.mode.setCurrentIndex(2)
    send(chat, "聊聊旅行路线")
    assert local[-1][0].url().path() == "/api/tags"
    local[-1][-1].complete({"models": [{"name": "demo:cloud"}]})
    assert len(local) == 1 and not cloud and chat.input.text() == "聊聊旅行路线"
    send(chat, "再试试旅行")
    local[-1][-1].complete({"models": [{"name": "demo:4b"}]})
    assert local[-1][0].url().path() == "/api/show" and "再试试" not in str(local[-1][1])
    local[-1][-1].complete({"capabilities": ["completion", "tools"]})
    req, body, reply = local[-1]
    assert req.url().path() == "/api/chat" and "tools" in body
    assert all(
        not req.hasRawHeader("Authorization") and req.url().host() == "127.0.0.1" for req, _, _ in local
    )
    reply.complete({"message": {"role": "assistant", "content": "去海边吧。"}})
    assert "去海边吧。" in chat.history.toPlainText() and not cloud


@pytest.mark.parametrize("provider,host", [("OpenAI", "api.openai.com"), ("DeepSeek", "api.deepseek.com")])
def test_key_probe_and_storage_are_separate_from_journal(chat, pet, tmp_path, monkeypatch, provider, host):
    records = capture(chat.network, monkeypatch)
    vault = {}
    cfg = chat.setup
    monkeypatch.setattr(cfg.store, "get", lambda key: vault.get(key, ""))
    monkeypatch.setattr(cfg.store, "set", lambda p, v: vault.update({p: v}))
    monkeypatch.setattr(cfg.store, "remove", lambda p: vault.pop(p, None))
    chat.configure.click()
    cfg.provider.setCurrentText(provider)
    cfg.key.setText("test-session-value")
    cfg.remember.setChecked(True)
    cfg.detect.click()
    req, body, r = records[-1]
    assert req.url().host() == host and req.url().path().endswith("/models")
    assert not body and bytes(req.rawHeader("Authorization")) == b"Bearer test-session-value"
    assert not vault
    r.complete({"data": [{"id": "demo-model"}]})
    assert "验证通过" in cfg.note.text() and cfg.model.findText("demo-model") != -1
    cfg.apply.click()
    assert vault == {provider: "test-session-value"} and not cfg.key.text()
    pet.companion.mark()
    assert pet.companion.flush()
    pet.companion.export_to(tmp_path / "backup.json")
    for path in tmp_path.glob("*.json"):
        assert b"test-session-value" not in path.read_bytes()
    with pytest.raises(ValueError):
        pet.companion.export_to(tmp_path / "agent-v1.json")
    chat.configure.click()
    cfg.forget.click()
    assert not vault and not cfg.key.text()
    cfg.key.setText("test-ephemeral")
    cfg.back.click()
    assert not cfg.key.text()
    assert not cfg.credential(provider)[0]


@pytest.mark.parametrize("provider", ["DeepSeek", "OpenAI"])
def test_calculator_tool_continuation_and_budget(chat, monkeypatch, provider):
    records = capture(chat.network, monkeypatch)
    setup_cloud(chat, provider)
    send(chat, "请算一个乘法")

    def calculation():
        args = json.dumps({"left": "137", "operator": "*", "right": "49"})
        if provider == "OpenAI":
            return {
                "output": [
                    {"type": "function_call", "name": "calculate", "arguments": args, "call_id": "id_1"}
                ]
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "type": "function",
                                "id": "id_1",
                                "function": {"name": "calculate", "arguments": args},
                            }
                        ],
                    }
                }
            ]
        }

    records[-1][-1].complete(calculation())
    assert len(records) == 2 and "6713" in str(records[-1][1]) and "id_1" in str(records[-1][1])
    assert chat.reply and not chat.messages
    records[-1][-1].complete(
        {"output_text": "结果是 6713"}
        if provider == "OpenAI"
        else {"choices": [{"message": {"content": "结果是 6713"}}]}
    )
    assert len(chat.messages) == 2 and chat.messages[1]["content"] == "结果是 6713"
    send(chat, "再试一次")
    for _ in range(4):
        records[-1][-1].complete(calculation())
    assert len(records) == 6 and not chat.reply and len(chat.messages) == 2


def test_ui_file_selection_preview_cancel_move_and_undo(chat, monkeypatch, tmp_path, pet):
    from PySide6.QtWidgets import QFileDialog

    folder = tmp_path / "example"
    folder.mkdir()
    src = folder / "测试.txt"
    src.write_bytes(b"sample")
    target = folder / "伊蕾娜整理" / "文档" / src.name
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(folder.absolute()))
    for cancel in (True, False):
        send(chat, "整理桌面")
        assert not chat.review.confirm.isEnabled()
        chat.review.choose.click()
        assert "测试.txt" in chat.review.details.toPlainText() and not target.exists()
        if cancel:
            chat.review.reject.click()
            assert src.exists()
        else:
            chat.review.confirm.click()
    assert not src.exists() and target.read_bytes() == b"sample"
    assert "测试.txt" not in chat.history.toPlainText()
    src.write_bytes(b"conflict")
    send(chat, "撤销整理")
    chat.review.confirm.click()
    assert chat.review.previous and src.read_bytes() == b"conflict" and target.read_bytes() == b"sample"
    src.unlink()
    send(chat, "撤销整理")
    chat.review.confirm.click()
    assert chat.review.previous is None
    assert src.read_bytes() == b"sample" and not target.exists()
    assert not pet.companion.data.events


def test_local_cloud_alias_stops_before_disclosing_input(chat, monkeypatch):
    local = capture(chat.local, monkeypatch)
    chat.mode.setCurrentIndex(2)
    send(chat, "只允许本地看")
    local[-1][-1].complete({"models": [{"name": "innocent:4b"}]})
    local[-1][-1].complete({"capabilities": ["tools"], "remote_host": "cloud"})
    assert len(local) == 2 and "只允许本地看" not in str([r[1] for r in local])
    assert not chat.messages and chat.reply is None


def test_non_tool_local_model_and_command_text_never_execute(chat, monkeypatch, pet):
    local = capture(chat.local, monkeypatch)
    chat.mode.setCurrentIndex(2)
    send(chat, "介绍番茄工作法")
    local[-1][-1].complete({"models": [{"name": "demo:3b"}]})
    local[-1][-1].complete({"capabilities": ["completion"]})
    assert "tools" not in local[-1][1]
    local[-1][-1].complete({"message": {"content": '{"steps":[{"action":"focus","value":"30"}]}'}})
    assert not chat.review.isVisible() and not pet.focus_timer.active


def test_no_side_effect_for_duplicate_or_cancelled_actions(chat, pet, monkeypatch):
    calls = []
    monkeypatch.setattr("src.agent_review.launch", lambda name: calls.append(name) or True)
    monkeypatch.setattr("src.agent_review.browse", lambda query: calls.append(query) or True)
    send(chat, "打开计算器")
    chat.review.reject.click()
    assert not calls
    send(chat, "打开记事本，然后搜索 小镇风景")
    chat.review.confirm.click()
    chat.review.confirm.click()
    assert calls == ["notepad", "小镇风景"]
    send(chat, "每天08:30提醒我喝水")
    chat.review.confirm.click()
    assert pet.companion.data.errands[-1]["minute"] == 510
    send(chat, "休息5分钟")
    chat.review.confirm.click()
    send(chat, "专注25分钟")
    chat.review.confirm.click()
    assert pet.companion.data.timer["seconds"] == 300


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_secrets_blocked_before_routing_in_any_mode(chat, pet, mode, monkeypatch):
    chat.setup.session.update({"DeepSeek": "example-private-value", "OpenAI": "second-key-value"})
    monkeypatch.setenv("ELAINA_SOURCE_OPENAI_API_KEY", "env-example-123456")
    chat.mode.setCurrentIndex(mode)
    for key in ("sk-abcdefghijklmnop", "example-private-value", "second-key-value", "env-example-123456"):
        for prefix in ("记住，我的密钥是", "添加待办 我的密钥是", "搜索 我的密钥是", "你好这是"):
            send(chat, prefix + key)
            assert "拦截" in chat.status.text() and not chat.input.text()
            assert key not in chat.history.toPlainText() and not chat.review.isVisible()
    assert not chat.messages and not pet.companion.memories.items and not pet.companion.data.errands
    with pytest.raises(ValueError, match="密钥"):
        pet.companion.memories.add("我的密钥是sk-abcdefghijklmnop")


def test_secret_in_model_output_is_not_displayed_or_executed(chat, monkeypatch):
    records = capture(chat.network, monkeypatch)
    setup_cloud(chat, "OpenAI")
    for secret in ("sk-abcdefghijklmnop", "test-session-value"):
        send(chat, "说明一下")
        records[-1][-1].complete({"output_text": "返回" + secret})
        assert secret not in chat.history.toPlainText() and not chat.messages
        send(chat, "来个计划")
        records[-1][-1].complete(
            {
                "output": [
                    {
                        "type": "function_call",
                        "name": "propose",
                        "call_id": "call_x",
                        "arguments": {"steps": [{"action": "search", "value": "返回" + secret}]},
                    }
                ]
            }
        )
        assert not chat.review.isVisible() and not chat.messages


def test_rejected_walk_stops_the_following_app_launch(chat, pet, monkeypatch):
    monkeypatch.setattr("src.agent_review.launch", lambda *_: pytest.fail("opened after rejected walk"))
    pet._reset_state()
    pet._on_pet_action("walk_left")
    before = pet.walk_session
    assert before
    send(chat, "向右走，然后打开记事本")
    assert chat.review.isVisible()
    chat.review.confirm.click()
    assert pet.walk_session is before and "结束当前动作" in chat.history.toPlainText()


def test_double_click_send_does_not_confirm_search(chat, app, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    monkeypatch.setattr("src.agent_review.browse", lambda *_: pytest.fail("unconfirmed search"))
    chat.input.setText("搜索 清晨星空")
    app.processEvents()
    pos = chat.send_button.mapTo(chat, chat.send_button.rect().center())
    QTest.mouseClick(chat.send_button, Qt.LeftButton)
    app.processEvents()
    assert chat.review.isVisible()
    target = chat.childAt(pos)
    assert target is not chat.review.confirm
    if target:
        QTest.mouseClick(target, Qt.LeftButton, pos=target.mapFrom(chat, pos))
    assert not chat.messages


def test_more_offline_phrases(chat):
    from src.agent import Step

    send(chat, "请帮我设置一个25分钟的番茄钟，然后提醒我10分钟后喝水")
    assert chat.review.steps == (Step("focus", "25"), Step("remind", "10|喝水"))
    chat.review.reject.click()
    send(chat, "记住，我是" + "甲" * 120)
    assert "120" in chat.status.text()


def test_paste_key_in_manual_editors_is_rejected(chat, panel, pet):
    chat.setup.session["OpenAI"] = "custom-test-value"
    for key in ("sk-abcdefghijklmnop", "custom-test-value"):
        chat.show_memories()
        chat.editor.draft.setText("我的密钥是" + key)
        chat.editor.save()
        assert not pet.companion.memories.items and not chat.editor.draft.text()
        chat.back_to_chat()
        panel.navigate(4)
        panel.task.setText("提醒我使用" + key)
        panel.add_task()
        assert not pet.companion.data.errands and not panel.task.text()
        panel.navigate(5)


@pytest.mark.parametrize("result", [True, False, (True, 123), (False, 0)])
def test_detached_launch_uses_only_the_selected_system_app(monkeypatch, result):
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows program paths")
    from pathlib import Path
    from src import agent_review

    from unittest.mock import Mock

    process = Mock()
    process.startDetached.return_value = result

    monkeypatch.setenv("ELAINA_SOURCE_OPENAI_API_KEY", "dummy-credential")
    monkeypatch.setattr(agent_review, "QProcess", lambda: process)
    assert agent_review.launch("calculator") == (result[0] if isinstance(result, tuple) else result)
    path = Path(process.setProgram.call_args.args[0])
    assert path.is_absolute() and path.name == "calc.exe"
    assert path.parent.name.lower() == "system32"
    assert not process.setProcessEnvironment.call_args.args[0].contains("ELAINA_SOURCE_OPENAI_API_KEY")
    process.startDetached.assert_called_once_with()
    process.setArguments.assert_not_called()
