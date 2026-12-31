"""Offline by default. Network requests are cancellable and scoped to one chat."""

from __future__ import annotations

import html
import json
import random
from datetime import datetime

from PySide6.QtCore import QTimer, Qt
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkRequest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QMenu,
    QStackedLayout,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .agent import (
    MAX_REPLY,
    MAX_ROUNDS,
    OLLAMA,
    PROVIDERS,
    ToolCall,
    calculate,
    local_plan,
    models,
    payload,
    read_reply,
    remote,
    response_text as response_text,
    validate_plan,
)
from .agent_credentials import valid_key
from .agent_review import Review
from .agent_settings import AgentSettings, LOCAL, read_bytes, request
from .dsh_pane import DshPane
from .memories import SAVE_ERROR
from .memory_editor import MemoryEditor
from .state_machine import PetState
from .style import PURPLE, box, button, label, row
from .voice_input import Dictation

MAX_MESSAGE = 1600
TASK_WORDS = ("待办", "清单", "任务")
PET_COMMANDS = {
    "坐下": ("sit", "好，我在这里坐一会儿。"),
    "睡觉": ("sleep", "晚安。明天见。"),
    "醒醒": ("wake", "早呀！我刚刚梦见了一个面包做的城市。"),
    "唤醒": ("wake", "我醒啦。"),
    "起身": ("stand", "我们继续出发吧。"),
}


def _local_reply(message: str, journal=None):
    text = message.strip().lower()
    if any(k in text for k in ("几点", "时间", "几号", "星期")):
        now = datetime.now()
        return (
            f"今天是 {now.month} 月 {now.day} 日，星期{'一二三四五六日'[now.weekday()]}。现在是 {now:%H:%M}。"
        )
    if journal:
        if any(k in text for k in ("状态", "饿吗", "心情如何", "亲密度")):
            return f"饱腹 {journal.food}，心情 {journal.mood}，精力 {journal.energy}。我们已经有 {journal.bond} 点亲密度啦！"
        if any(k in text for k in TASK_WORDS):
            active = [e["text"] for e in journal.errands if not e["done"]]
            return (
                f"还有 {len(active)} 件事，先从「{active[0]}」开始好吗？"
                if active
                else "清单已经空了！今天要去哪里逛逛？"
            )
    rules = (
        (("你好", "嗨", "在吗", "hello"), ("当然在。今天想去哪儿？", "欢迎回来！我刚好烤了面包。")),
        (
            ("累", "困", "休息", "压力", "烦", "难过"),
            ("先坐一会儿吧。我把帽檐借给你挡挡太阳。", "走得慢一点也没关系。我在这里陪你。"),
        ),
        (("走路", "动作", "走走"), ("右键打开互动动作，选好方向，我就出发。",)),
        (("晚安", "睡觉"), ("晚安。今晚就让星星替我守着书签吧。",)),
        (("早安", "早上"), ("早上好！第一站，街角刚开门的面包店。",)),
        (
            ("旅行", "故事", "旅途"),
            (
                "有座小镇用钟声报天气。我住的那晚，雨叮叮当当地下了一整夜。",
                "有间旅馆接受故事抵房费。那晚我一口气讲到天亮，白省了。",
            ),
        ),
        (
            ("专注", "工作", "学习", "提醒"),
            ("试试「专注25分钟」或「10分钟后提醒我喝水」，等你确认我就开始。",),
        ),
        (("谢谢", "感谢", "喜欢"), ("那就用一块草莓蛋糕答谢我吧。开玩笑的！",)),
        (("再见", "拜拜"), ("下次见。我会记好我们走过的路。",)),
        (("你是谁", "伊蕾娜"), ("一位恰好旅行到你桌面的魔女。没错，就是我。",)),
    )
    for words, replies in rules:
        if any(word in text for word in words):
            return random.choice(replies)
    return random.choice(
        (
            "后来呢？我想听听你会怎么选。",
            "我把书合上了，慢慢说吧。",
            "我还没太听懂。也可以问我时间、状态或待办。",
        )
    )


class ConversationHistory(QTextBrowser):
    """Keep the last reply visible as the speech and status rows change height."""

    def resizeEvent(self, event):
        bar = self.verticalScrollBar()
        following = bar.value() == bar.maximum()
        super().resizeEvent(event)
        if following:
            bar.setValue(bar.maximum())


class ChatPane(QWidget):
    def __init__(self, companion):
        super().__init__()
        self.companion = companion
        self.network = QNetworkAccessManager(self)
        self.local = QNetworkAccessManager(self)
        self.local.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        self.turn = None
        self.reply = None
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self.cancel("请求超时，请稍后再试。"))
        self.messages = []
        self.mode = QComboBox()
        self.mode.addItems(["普通模式", "智能模式", "本地模式"])
        self.mode.setAccessibleName("Agent 运行模式")
        self.mode.currentTextChanged.connect(self.clear)
        self.read_aloud = QCheckBox("朗读")
        self.read_aloud.setToolTip("在个性设置中选择伊蕾娜日语或系统中文。勿扰时静音。")
        self.read_aloud.clicked.connect(lambda active: companion.option("voice", active))
        self.read_aloud.setChecked(companion.data.options["voice"])
        companion.changed.connect(self.sync_voice)
        self.history = ConversationHistory()
        self.history.setOpenLinks(False)
        self.history.setAccessibleName("当前对话")
        self.history.document().setMaximumBlockCount(150)
        self.status = label("", 13, "#695d80", wrap=True)
        self.input = QLineEdit()
        self.input.setToolTip(f"每条消息最多 {MAX_MESSAGE} 个字符")
        self.input.setPlaceholderText("写给伊蕾娜，按 Enter 发送…")
        self.input.returnPressed.connect(self.send_message)
        self.send_button = button("发送", self.send_message, "primary", "arrow")
        self.dictation = Dictation(self)
        self.voice_button = button("听写", self.toggle_listening, "light", "mic")
        self.voice_button.setToolTip("点击后用默认麦克风本地识别一句普通话。只填入草稿，不自动发送。")
        self.dictation.changed.connect(self.listening_changed)
        self.dictation.notice.connect(self.status.setText)
        self.dictation.draft.connect(self.accept_draft)
        self.cancel_button = button("停止", self.cancel)
        self.pages = QStackedLayout(self)
        self.conversation = QWidget()
        self.pages.addWidget(self.conversation)
        self.setup = AgentSettings(self)
        self.review = Review(self)
        self.pages.addWidget(self.setup)
        self.pages.addWidget(self.review)
        self.configure = button("连接设置", self.open_settings, "light", "settings")
        self.editor = MemoryEditor(companion.memories, self.setup.contains_key)
        self.pages.addWidget(self.editor)
        self.dsh_page = DshPane(self)
        self.pages.addWidget(self.dsh_page)
        self.editor.back.connect(self.back_to_chat)
        self.editor.redacted.connect(self.reset_history)
        self.memory_button = button("记忆本", self.show_memories, "light", "book")
        self.memory_button.setToolTip("查看、编辑或忘记你主动保存的本机记忆")
        layout = QVBoxLayout(self.conversation)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(11)
        layout.addWidget(
            row(
                self.mode,
                self.configure,
                None,
                self.read_aloud,
                self.memory_button,
                button("清空对话", self.clear, "flat"),
                gap=7,
            )
        )
        self.dsh_button = button("DSH 任务", self.open_dsh)
        self.dsh_button.setFixedWidth(100)
        self.dsh_button.setVisible(companion.dsh.enabled)
        companion.dsh.changed.connect(self.sync_dsh)
        layout.addWidget(row(self.status, self.dsh_button))
        self.speech_state = label("", 12, "#695d80", wrap=True)
        self.stop_reading = button("停止朗读", companion.stop_voice, "flat")
        self.speech_bar = row(self.speech_state, None, self.stop_reading)
        layout.addWidget(self.speech_bar)
        companion.japanese.changed.connect(self.sync_voice)
        self.sync_voice()
        self.content = QStackedWidget()
        self.welcome, intro = box(card=True, pad=(12, 6, 12, 6), gap=7)
        self.portrait = QLabel()
        self.portrait.setAlignment(Qt.AlignCenter)
        self.portrait.setStyleSheet("background:transparent;")
        self.portrait.setPixmap(
            companion.pet.assets.pixmap("happy", 3).scaled(
                240, 240, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        )
        self.portrait.setScaledContents(True)
        self.portrait.setFixedSize(108, 108)
        self.hello = label("伊蕾娜  ·  桌面 Agent", 18, bold=True)
        self.tip = label("", 13, "#695d80", wrap=True)
        self.tip.setAlignment(Qt.AlignCenter)
        self.try_action = button("", self.first_action, "light", "wand", PURPLE)
        intro.addStretch()
        intro.addWidget(self.portrait, 0, Qt.AlignCenter)
        intro.addWidget(self.hello, 0, Qt.AlignCenter)
        intro.addWidget(self.tip)
        intro.addWidget(self.try_action, 0, Qt.AlignCenter)
        intro.addStretch()
        self.content.addWidget(self.welcome)
        self.content.addWidget(self.history)
        layout.addWidget(self.content, 1)
        self.examples = button("更多指令", kind="flat")
        menu = QMenu(self.examples)
        for example in (
            "记住，我喜欢红茶",
            "查看状态",
            "今天的待办",
            "添加待办 整理笔记，然后专注25分钟",
            "每天09:00提醒我喝水",
            "休息5分钟",
            "星光魔法",
            "飞行",
            "打开计算器",
            "打开记事本",
            "搜索 星座观测指南",
            "整理桌面",
            "撤销整理",
        ):
            menu.addAction(example, lambda checked=False, t=example: self.fill(t))
        self.examples.setMenu(menu)
        self.chips = row(
            button("专注 25 分钟", lambda: self.fill("专注25分钟"), "light", "clock"),
            button("提醒喝水", lambda: self.fill("10分钟后提醒我喝水")),
            button("整理桌面", lambda: self.fill("整理桌面")),
            None,
            self.examples,
            gap=6,
        )
        layout.addWidget(self.chips)
        layout.addWidget(row(self.input, self.voice_button, self.cancel_button, self.send_button))
        self.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "portrait"):
            height = event.size().height()
            self.portrait.setVisible(height >= 382)
            side = max(60, min(132, height - 318))
            self.portrait.setFixedSize(side, side)
            self.tip.setVisible(height >= 350)
            self.hello.setVisible(height >= 302)
            self.chips.setVisible(height >= 310)

    def first_action(self):
        if self.provider():
            self.open_settings()
        else:
            self.fill("添加待办 整理笔记，然后专注25分钟")

    def fill(self, text):
        if self.reply is None and not self.dictation.active:
            self.input.setText(text)
            self.input.setFocus()

    def provider(self):
        return ("", self.setup.cloud, LOCAL)[self.mode.currentIndex()]

    def open_settings(self):
        self.cancel()
        self.companion.stop_panel_voice()
        self.setup.open()
        self.pages.setCurrentWidget(self.setup)

    def append(self, user, text):
        self.content.setCurrentWidget(self.history)
        color, name = ("#398f94", "你") if user else ("#9770c5", "伊蕾娜")
        body = html.escape(text).replace("\n", "<br>")
        self.history.append(
            f'<p style="margin-bottom:14px;"><b style="color:{color}">{name}</b>'
            f' &nbsp; <span style="color:#8e859f;font-size:12px">{datetime.now():%H:%M}</span><br>{body}</p>'
        )
        self.history.verticalScrollBar().setValue(self.history.verticalScrollBar().maximum())

    def sync_dsh(self):
        self.dsh_button.setVisible(self.companion.dsh.enabled)
        self.dsh_button.setToolTip(self.companion.dsh.status)
        if not self.companion.dsh.enabled:
            self.leave_dsh()

    def open_dsh(self):
        if (not self.companion.dsh.enabled or self.pages.currentWidget() is not self.conversation
                or self.reply is not None or self.turn is not None or self.dictation.active):
            return
        self.cancel()
        self.companion.stop_panel_voice()
        self.dsh_page.reset()
        self.pages.setCurrentWidget(self.dsh_page)
        self.dsh_page.code.setFocus()

    def leave_dsh(self):
        if self.pages.currentWidget() is self.dsh_page:
            self.dsh_page.reset()
            self.pages.setCurrentWidget(self.conversation)

    def show_memories(self):
        self.cancel()
        self.companion.stop_panel_voice()
        self.editor.refresh()
        self.pages.setCurrentWidget(self.editor)
        self.editor.draft.setFocus()

    def back_to_chat(self):
        self.editor.reset_draft()
        self.pages.setCurrentWidget(self.conversation)
        self.input.setFocus()

    def hideEvent(self, event):
        self.leave_dsh()
        self.cancel()
        self.setup.reset()
        if self.pages.currentWidget() in (self.setup, self.review):
            self.pages.setCurrentWidget(self.conversation)
        self.companion.stop_panel_voice()
        super().hideEvent(event)

    def clear(self, *_):
        self.cancel()
        self.input.clear()
        self.reset_history()

    def reset_history(self):
        self.messages.clear()
        self.history.clear()
        self.companion.stop_panel_voice()
        self.append(False, f"{self.companion.data.options['nickname']}，今天的旅途还顺利吗？")
        self.content.setCurrentWidget(self.welcome)
        provider = self.provider()
        if provider == LOCAL:
            self.tip.setText("连接这台电脑上运行的 Ollama，和我一起安排今天的计划。")
            self.try_action.setText("选择本机模型")
        elif provider:
            self.tip.setText(f"用你自己的 {provider} 账号和我聊天。发起操作前，我会先给你看计划。")
            self.try_action.setText("设置模型和 API Key")
        else:
            self.tip.setText("旅行者，今天想从哪件小事开始？")
            self.try_action.setText("试试「添加待办，然后专注」")
        self.status.setText(self.hint())

    def hint(self):
        provider = self.provider()
        if not provider:
            return "离线陪伴  ·  试试「坐下」「记住，我喜欢红茶」。计时、提醒和整理文件会先请你确认。"
        name = self.setup.model_for(provider)
        if provider == LOCAL:
            return f"Ollama  ·  {name or '自动选择本机模型'}  ·  只连接本机。点「连接设置」检测模型。"
        try:
            key, source = self.setup.credential(provider)
        except OSError:
            return "无法读取系统凭据，请在「连接设置」中重新填写 API Key。"
        if not key:
            return f"{provider}  ·  点击「连接设置」填写自己的 API Key，或切回普通模式。"
        return f"{provider}  ·  {name}  ·  {source}。当前消息与最近 6 轮模型对话将联网发送，可能产生费用。"

    def sync_voice(self):
        self.read_aloud.setChecked(self.companion.data.options["voice"])
        jp = self.companion.japanese
        self.read_aloud.setText("日语朗读" if jp.mode != "system" else "朗读")
        self.speech_state.setText(jp.status)
        self.speech_bar.setVisible(bool(jp.status))

    def toggle_listening(self):
        if self.dictation.active:
            self.dictation.stop()
        elif (
            self.reply is None
            and self.isVisible()
            and self.conversation.isVisible()
            and not self.window().isMinimized()
            and not self.companion.pet.isolated
        ):
            self.companion.stop_voice()
            self.dictation.listen()

    def listening_changed(self, active):
        self.dsh_button.setEnabled(not active)
        self.companion.listening = active
        self.read_aloud.setEnabled(not active)
        self.voice_button.setText("取消听写" if active else "听写")
        self.send_button.setEnabled(not active)
        self.input.setEnabled(not active)
        self.chips.setEnabled(not active)
        if active:
            self.status.setText("正在听，请说一句普通话。只在本机识别，最长 14 秒，可随时取消。")
        else:
            self.input.setFocus()

    def accept_draft(self, text):
        draft = self.input.text() + text
        if len(draft) > MAX_MESSAGE:
            self.status.setText(f"合并后超过 {MAX_MESSAGE} 字，已保留原草稿。请缩短后再试。")
            return
        self.input.setText(draft)
        provider = self.provider()
        self.status.setText(
            "听写已填入草稿，请确认后发送。"
            + (f"发送给 {provider} 会联网，可能产生费用。" if provider in PROVIDERS else "")
        )

    def busy(self, active):
        self.dsh_button.setEnabled(not active)
        self.voice_button.setEnabled(not active)
        self.chips.setEnabled(not active)
        self.send_button.setEnabled(not active)
        self.input.setEnabled(not active)
        self.cancel_button.setVisible(active)
        if not active:
            self.input.setFocus()

    def cancel(self, message=""):
        self.dictation.stop()
        self.turn = None
        self.setup.abort_probe()
        self.review.discard()
        if self.pages.currentWidget() is self.review:
            self.pages.setCurrentWidget(self.conversation)
        self.timeout.stop()
        if self.reply is not None:
            reply, self.reply = self.reply, None
            reply.abort()
            reply.deleteLater()
        self.busy(False)
        self.status.setText(message or self.hint())

    def send_message(self):
        text = self.input.text().strip()
        if (
            not text
            or self.reply is not None
            or self.dictation.active
            or self.pages.currentWidget() is not self.conversation
        ):
            return
        if len(text) > MAX_MESSAGE:
            self.status.setText(f"每条消息最多 {MAX_MESSAGE} 个字符，请缩短后再发送。")
            return
        if self.setup.contains_key(text):
            self.input.clear()
            self.status.setText("检测到疑似密钥，已拦截。请在「连接设置」的 API Key 栏填写。")
            return
        provider = self.provider()
        try:
            private = self.companion.memories.reply(text)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        except OSError:
            self.status.setText(SAVE_ERROR)
            return
        if private is not None:
            self.input.clear()
            self.append(True, text)
            self.answer(private, speak=False)
            return
        simple = text.rstrip("。！!")
        command = PET_COMMANDS.get(simple)
        undo = simple in ("撤销整理", "撤销上次整理")
        try:
            plan = () if command or undo else local_plan(text)
        except ValueError:
            self.status.setText(
                "请检查指令。一次最多 4 步，专注 1 至 180 分钟，提醒 1 至 1440 分钟，文件整理请单独发送。"
            )
            return
        private_task = any(word in text for word in TASK_WORDS)
        local_query = simple in ("查看状态", "我的状态", "现在几点", "几点了", "你饿吗", "现在几点了")
        if command or plan or undo or private_task or local_query or not provider:
            self.input.clear()
            self.append(True, text)
            if command:
                self.answer(self.do_action(*command))
            elif undo:
                self.review.undo()
            elif plan:
                self.review.show_plan(plan, "本机指令")
            else:
                self.answer(_local_reply(text, self.companion.data), speak=not private_task)
            return
        if self.companion.pet.isolated:
            self.status.setText("离线自检不会连接模型。")
            return
        if provider in PROVIDERS:
            try:
                key, _ = self.setup.credential(provider)
            except OSError:
                key = ""
            if not valid_key(key):
                self.status.setText("请先在「连接设置」里填写有效的 API Key。")
                return
            if key in text:
                self.input.clear()
                self.status.setText("已拦截包含密钥的消息。")
                return
        self.append(True, text)
        self.busy(True)
        self.turn = dict(
            provider=provider,
            text=text,
            model=self.setup.model_for(provider),
            inputs=[*self.messages[-12:], dict(role="user", content=text)],
            rounds=0,
            tools=True,
            thinking=False,
        )
        if provider == LOCAL:
            self.status.setText("正在核对本机模型…")
            self.track(request(self.local, OLLAMA + "/api/tags"), "tags", 6000)
        else:
            self.ask()

    def track(self, reply, stage, timeout):
        self.reply = reply
        reply.finished.connect(lambda: self.finished(reply, stage))
        reply.downloadProgress.connect(
            lambda n, _: self.cancel("回复过长，已停止。") if n > MAX_REPLY and reply is self.reply else None
        )
        self.timeout.start(timeout)

    def ask(self):
        turn = self.turn
        name = turn["provider"]
        body = payload(
            name, turn["inputs"], turn["model"], with_tools=turn["tools"], thinking=turn["thinking"]
        )
        self.status.setText(f"正在等待 {name} 回复…" if not turn["rounds"] else "已在本机计算，正在整理结果…")
        if name == LOCAL:
            if not turn["rounds"]:
                self.status.setText(f"{turn['model']} 正在本机处理，首次加载可能较慢。可随时点「停止」。")
            self.track(request(self.local, OLLAMA + "/api/chat", body=body), "model", 180000)
        else:
            try:
                key, _ = self.setup.credential(name)
                reply = (
                    request(self.network, PROVIDERS[name][1], body=body, key=key) if valid_key(key) else None
                )
            except (ValueError, OSError):
                reply = None
            if reply is None:
                self.cancel("请检查连接设置中的 API Key。")
                return
            self.track(reply, "model", 45000)

    def finished(self, reply, stage):
        if reply is not self.reply or not self.turn:
            return
        self.reply = None
        self.timeout.stop()
        reply.deleteLater()
        turn = self.turn
        name = turn["provider"]
        code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        try:
            raw = read_bytes(reply)
            if stage == "tags":
                available = models(json.loads(raw))
                if not turn["model"] and len(available) == 1:
                    turn["model"] = available[0]
                if turn["model"] not in available:
                    self.cancel(
                        "请选择已安装的本机模型。点「连接设置」→「检测本机」，不会自动下载或切到云端。"
                    )
                    return
                self.track(
                    request(self.local, OLLAMA + "/api/show", body={"model": turn["model"]}), "show", 6000
                )
                return
            if stage == "show":
                info = json.loads(raw)
                if (
                    not isinstance(info, dict)
                    or remote(info)
                    or not isinstance(info.get("capabilities"), list)
                ):
                    self.cancel("无法确认这是本机模型，已停止。请更新 Ollama 并选择本地模型。")
                    return
                turn["tools"] = "tools" in info["capabilities"]
                turn["thinking"] = "thinking" in info["capabilities"]
                self.ask()
                return
            result = read_reply(name, raw)
            if isinstance(result, ToolCall):
                if not turn["tools"] or turn["rounds"] >= MAX_ROUNDS:
                    raise ValueError
                if result.name == "calculate":
                    value = calculate(result.arguments)
                    turn["inputs"].extend(result.result(name, value))
                    turn["rounds"] += 1
                    self.ask()
                    return
                plan = validate_plan(result.arguments)
                if any(self.setup.contains_key(step.value) for step in plan):
                    raise ValueError
                self.turn = None
                self.busy(False)
                self.input.clear()
                self.review.show_plan(plan, name + " 建议")
                return
            if self.setup.contains_key(result):
                raise ValueError
        except (IndexError, ValueError, AttributeError, KeyError, TypeError, RecursionError, ArithmeticError):
            if name == LOCAL:
                error = "未连接到本机 Ollama，或模型回复无效。请在「连接设置」中检测本机。"
            elif code in (401, 403):
                error = "服务拒绝访问，请检查 API Key 和模型权限。"
            elif code in (429, 402):
                error = "服务暂时限制请求，请检查调用额度或稍后再试。"
            else:
                error = "连接失败或回复格式不受支持。请检查网络、服务和模型名。"
            if code == 200 and stage == "model":
                error = "模型回复或操作计划无效，已停止，未执行任何桌面操作。"
            self.cancel(error)
            return
        self.messages = self.messages[-10:] + [
            dict(role="user", content=turn["text"]),
            dict(role="assistant", content=result),
        ]
        self.turn = None
        self.busy(False)
        self.input.clear()
        self.answer(result)

    def do_action(self, action, accepted):
        pet = self.companion.pet
        if pet._paused_at is not None or not pet.isVisible():
            return "先把我显示出来并继续动作吧。"
        state = pet.state_machine.current
        if state in {
            PetState.DRAGGING,
            PetState.DROP_FALL,
            PetState.LAND_IMPACT,
            PetState.FALLEN,
            PetState.GET_UP,
            PetState.GRAB_ENTER,
            PetState.GRAB_HOLD,
        }:
            return "等我落稳再试吧。"
        if action == "wake" and state not in {PetState.SLEEP, PetState.SLEEP_ENTER}:
            return "我已经醒着啦。"
        if action == "stand":
            if state not in {PetState.SIT, PetState.SIT_ENTER}:
                return "坐下后说「起身」，睡着后说「醒醒」就好。"
            return pet._request_sit_stand(chat_reply=True) or accepted
        # answer() owns speech for direct chat commands, including its privacy checks.
        line = pet._on_pet_action(action, chat_reply=True)
        return "等我结束当前动作再试吧。" if line is False else line or accepted

    def answer(self, answer, *, speak=True):
        self.append(False, answer)
        self.status.setText(self.hint())
        if (
            speak
            and self.conversation.isVisible()
            and self.window().isActiveWindow()
            and not self.window().isMinimized()
        ):
            if not self.setup.contains_key(answer):
                self.companion.speak(answer if self.companion.japanese.mode != "system" else answer[:250])
