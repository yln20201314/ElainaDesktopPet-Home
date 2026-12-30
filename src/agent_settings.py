"""Connection settings are local to this device, separate from exported journals."""

from __future__ import annotations

import json
import os

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .agent import MAX_REPLY, OLLAMA, PROVIDERS, cloud_model, model_name, models, secret_like
from .agent_credentials import KeyStore, valid_key
from .journal import atomic_write
from .style import PURPLE, box, button, label, row, symbol

FILENAME = "agent-v1.json"
LOCAL = "Ollama"
SERVICES = (*PROVIDERS, LOCAL)
MODEL_LIST = {"OpenAI": "https://api.openai.com/v1/models", "DeepSeek": "https://api.deepseek.com/models"}


def request(manager, url, *, body=None, key=""):
    req = QNetworkRequest(QUrl(url))
    req.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
    req.setAttribute(QNetworkRequest.CookieLoadControlAttribute, QNetworkRequest.Manual)
    req.setAttribute(QNetworkRequest.CookieSaveControlAttribute, QNetworkRequest.Manual)
    if key:
        if not valid_key(key) or (
            url not in MODEL_LIST.values() and url not in (meta[1] for meta in PROVIDERS.values())
        ):
            raise ValueError
        req.setRawHeader(b"Authorization", b"Bearer " + key.encode("ascii"))
    if body is None:
        return manager.get(req)
    req.setHeader(QNetworkRequest.ContentTypeHeader, "application/json")
    return manager.post(req, json.dumps(body, ensure_ascii=False).encode("utf8"))


def read_bytes(reply):
    if (
        reply.error() != QNetworkReply.NoError
        or reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) != 200
    ):
        raise ValueError
    raw = bytes(reply.readAll())
    if len(raw) > MAX_REPLY:
        raise ValueError
    return raw


class AgentSettings(QWidget):
    def __init__(self, chat):
        super().__init__()
        self.chat = chat
        self.isolated = chat.companion.pet.isolated
        self.store = KeyStore(
            enabled=getattr(chat.companion.pet, "allow_credentials", False) and not self.isolated
        )
        self.session = {}
        # Process-local fingerprints avoid retaining a second copy of saved keys.
        self._seen_keys = set()
        self.cloud = "DeepSeek"
        self.names = {}
        self.path = None
        self.warning = ""
        if chat.companion.store:
            self.path = chat.companion.store.path.with_name(FILENAME)
            self.load()
        self.pending = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.abort_probe)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.back = button("返回对话", self.leave, "flat")
        layout.addWidget(row(symbol("settings"), label("Agent 连接设置", 18, bold=True), None, self.back))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.scroll, 1)
        body, stack = box(gap=12, pad=(0, 0, 4, 0))
        self.scroll.setWidget(body)
        form, g = box(card=True, pad=18, gap=12)
        stack.addWidget(form)
        self.provider = QComboBox()
        self.provider.addItems(SERVICES)
        self.provider.setAccessibleName("模型服务")
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.NoInsert)
        self.model.setMinimumContentsLength(12)
        self.model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.model.setAccessibleName("模型名")
        self.provider.currentTextChanged.connect(self.refresh)
        self.detect = button("检测本机", self.probe)
        self.provider.setMinimumWidth(115)
        fields_row = row(
            label("服务", bold=True), self.provider, label("模型", bold=True), self.model, self.detect
        )
        fields_row.layout().setStretch(3, 1)
        g.addWidget(fields_row)
        self.info = label("", 13, "#695d80", wrap=True)
        g.addWidget(self.info)
        self.credentials, fields = box(gap=9)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setAccessibleName("API Key")
        self.key.setPlaceholderText("粘贴你自己的 API Key")
        self.key.textEdited.connect(self.key_edited)
        self.key.setInputMethodHints(Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText)
        self.forget = button("移除密钥", self.remove, "flat")
        self.remember = QCheckBox("记住新密钥，保存到本机 Windows 凭据管理器")
        fields.addWidget(row(label("API Key", 14, bold=True), self.key, self.forget))
        fields.addWidget(self.remember)
        fields.addWidget(
            label(
                "不勾选时，新密钥仅本次运行有效。留空沿用原密钥。更换服务会清除未保存的输入。",
                12,
                "#766e89",
                wrap=True,
            )
        )
        self.note = label("", 13, PURPLE, wrap=True)
        g.addWidget(self.credentials)
        g.addWidget(self.note)
        privacy, lines = box(card=True, pad=18, gap=8)
        lines.addWidget(row(symbol("wand", size=19), label("伊蕾娜能做什么", 15, bold=True), None))
        lines.addWidget(
            label(
                "三种模式都能管理待办、开始专注、打开计算器或记事本、用浏览器搜索和整理文件。操作前会列出步骤，等你确认。",
                13,
                "#695d80",
                wrap=True,
            )
        )
        lines.addWidget(
            label(
                "记忆本、文件清单和录音留在本机。普通模式不调用模型，本地模式只连接 Ollama。智能模式的费用由你所选的服务商收取。",
                13,
                "#695d80",
                wrap=True,
            )
        )
        stack.addWidget(privacy)
        stack.addStretch()
        self.apply = button("应用并切换", self.save, "primary", "check")
        layout.addWidget(row(label("切换时将清空会话与草稿", 12, "#766e89"), None, self.apply))

    def load(self):
        try:
            with self.path.open("rb") as src:
                raw = src.read(4097)
            if len(raw) > 4096:
                raise ValueError
            data = json.loads(raw)
            if (
                not isinstance(data, dict)
                or data.get("version") != 1
                or data.get("cloud") not in PROVIDERS
                or not isinstance(data.get("models"), dict)
                or any(
                    k not in SERVICES or not model_name(v, local=k == LOCAL)
                    for k, v in data["models"].items()
                )
            ):
                raise ValueError
            self.cloud = data["cloud"]
            self.names = data["models"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, RecursionError):
            self.warning = "连接配置无法读取，已使用默认值。下次应用将更新模型设置。"

    def model_for(self, name):
        return self.names.get(name) or ("" if name == LOCAL else cloud_model(name))

    def contains_key(self, text):
        if secret_like(text) or any(key in text for key in self.session.values()):
            return True
        if not self.isolated:
            for env, _, _ in PROVIDERS.values():
                value = os.environ.get(env, "").strip()
                if len(value) >= 8 and value in text:
                    return True
        # Only check credentials already used in this process. Do not read
        # Windows credentials in ordinary mode or to inspect a different service.
        return any(
            hash(text[i : i + size]) == expected
            for size, expected in self._seen_keys
            for i in range(len(text) - size + 1)
        )

    def credential(self, name):
        if self.isolated or name not in PROVIDERS:
            return "", ""
        if name in self.session:
            return self.session[name], "本次运行"
        value = self.store.get(name)
        if value:
            self._seen_keys.add((len(value), hash(value)))
            return value, "Windows 凭据管理器"
        value = os.environ.get(PROVIDERS[name][0], "").strip()
        return (value, "环境变量") if valid_key(value) else ("", "")

    def open(self):
        self.provider.setCurrentText(self.chat.provider() or self.cloud)
        self.refresh()
        self.scroll.verticalScrollBar().setValue(0)

    def refresh(self, *_):
        self.abort_probe()
        self.key.clear()
        self.remember.setChecked(False)
        p = self.provider.currentText()
        local = p == LOCAL
        self.detect.setText("检测本机" if local else "验证密钥")
        self.detect.setToolTip("查询本机已安装的模型" if local else "只向所选服务查询模型列表，不发送对话")
        self.credentials.setVisible(not local)
        self.model.clear()
        self.model.lineEdit().setPlaceholderText("自动选择唯一的本地模型" if local else "留空使用默认模型")
        if not local:
            self.model.addItem(PROVIDERS[p][2])
        self.model.setEditText(self.model_for(p))
        if local:
            self.info.setText(
                "连接 127.0.0.1:11434。先运行 Ollama 并安装本地模型，再点「检测本机」。不下载模型，不使用云端 Key。"
            )
            self.note.setText(
                self.warning or "支持工具调用的模型可提出操作计划。其他模型仍可聊天和使用内置指令。"
            )
            return
        self.info.setText(
            f"使用 {p} 官方接口。发送聊天可能产生费用。当前消息和最近 6 轮模型对话会提交给所选服务。"
        )
        try:
            _, source = self.credential(p)
        except OSError:
            source = "凭据读取失败，请重新填写"
        self.forget.setEnabled(bool(source) and source != "环境变量")
        self.note.setText(
            self.warning or (f"当前来源 · {source}" if source else "还没有密钥。应用设置不会调用付费接口。")
        )

    def save(self):
        p = self.provider.currentText()
        model = self.model.currentText().strip()
        key = self.key.text().strip() if p != LOCAL else ""
        if model and (
            not model_name(model, local=p == LOCAL) or self.contains_key(model) or (key and key in model)
        ):
            self.note.setText("请检查模型名。本地模式只支持本机模型，API Key 请填入下方专用框。")
            return
        if key and not valid_key(key):
            self.note.setText("密钥格式有误，请检查空格、长度及特殊字符。")
            return
        try:
            if key:
                if self.remember.isChecked():
                    self.store.set(p, key)
                    self.session.pop(p, None)
                else:
                    self.session[p] = key
                self._seen_keys.add((len(key), hash(key)))
            elif p != LOCAL and not self.credential(p)[0]:
                self.note.setText("请先填写 API Key。只使用普通模式和本地模式时无需密钥。")
                return
        except (OSError, ValueError):
            self.note.setText("无法使用 Windows 凭据管理器。请重新填写，取消勾选后仅本次使用。")
            return
        self.key.clear()
        if p != LOCAL:
            self.cloud = p
        if model:
            self.names[p] = model
        else:
            self.names.pop(p, None)
        failure = False
        if self.path:
            try:
                atomic_write(
                    self.path, json.dumps(dict(version=1, cloud=self.cloud, models=self.names)).encode()
                )
                self.warning = ""
            except OSError:
                failure = True
        self.leave()
        self.chat.mode.setCurrentIndex(2 if p == LOCAL else 1)
        self.chat.clear()
        if failure:
            self.chat.status.setText("本次设置已生效。模型偏好未写入磁盘，请检查目录权限。")

    def remove(self):
        p = self.provider.currentText()
        if p not in PROVIDERS:
            return
        try:
            if p in self.session:
                self.session.pop(p)
            else:
                self.store.remove(p)
        except OSError:
            self.note.setText("未能移除系统凭据，请在 Windows 凭据管理器中检查。")
            return
        self.chat.clear()
        self.refresh()
        self.note.setText("已移除当前密钥。" + self.note.text())

    def leave(self):
        self.reset()
        self.chat.pages.setCurrentWidget(self.chat.conversation)
        self.chat.input.setFocus()

    def reset(self):
        self.abort_probe()
        self.key.clear()
        self.remember.setChecked(False)

    def abort_probe(self):
        self.timer.stop()
        if self.pending is not None:
            reply, self.pending = self.pending, None
            reply.abort()
            reply.deleteLater()
            self.detect.setEnabled(True)
            self.note.setText("连接超时，请稍后再试。")

    def key_edited(self):
        self.abort_probe()
        self.note.setText("验证密钥仅查询模型列表。应用后才会使用新设置。")

    def probe(self):
        if self.pending is not None or self.isolated:
            return
        p = self.provider.currentText()
        if p == LOCAL:
            self.note.setText("正在读取本机模型列表…")
            reply = request(self.chat.local, OLLAMA + "/api/tags")
        else:
            try:
                key = self.key.text().strip() or self.credential(p)[0]
                if not valid_key(key):
                    raise ValueError
                reply = request(self.chat.network, MODEL_LIST[p], key=key)
            except (ValueError, OSError):
                self.note.setText("请先填写有效的 API Key。")
                return
            self.note.setText(f"正在向 {p} 查询可用模型…")
        self.detect.setEnabled(False)
        self.pending = reply
        reply.finished.connect(lambda: self.probed(reply))
        reply.downloadProgress.connect(
            lambda n, _: self.abort_probe() if n > MAX_REPLY and reply is self.pending else None
        )
        self.timer.start(5000 if p == LOCAL else 15000)

    def probed(self, reply):
        if self.pending is not reply:
            return
        self.timer.stop()
        self.pending = None
        self.detect.setEnabled(True)
        reply.deleteLater()
        if self.provider.currentText() != LOCAL:
            self.cloud_result(reply)
            return
        try:
            available = models(json.loads(read_bytes(reply)))
        except (TypeError, ValueError, RecursionError):
            self.note.setText("未连接到 Ollama。请确认本机服务已启动，再点「检测本机」。")
            return
        previous = self.model.currentText()
        self.model.clear()
        self.model.addItems(available)
        if previous in available:
            self.model.setCurrentText(previous)
        self.note.setText(
            f"找到 {len(available)} 个本机模型，请选择后应用。"
            if available
            else "没有找到可用的本机模型。请在 Ollama 里先安装模型。"
        )

    def cloud_result(self, reply):
        try:
            data = json.loads(read_bytes(reply))["data"]
            if not isinstance(data, list):
                raise ValueError
            draft = self.key.text().strip()
            names = sorted(
                {
                    m["id"]
                    for m in data
                    if isinstance(m, dict)
                    and model_name(m.get("id"))
                    and not self.contains_key(m["id"])
                    and not (draft and draft in m["id"])
                }
            )
        except (KeyError, TypeError, ValueError, RecursionError):
            self.note.setText("无法查询模型。请检查网络、密钥以及读取模型列表的权限。")
            return
        current = self.model.currentText()
        self.model.clear()
        self.model.addItems(names)
        self.model.setEditText(current)
        self.note.setText(f"验证通过 · 读取到 {len(names)} 个模型。请使用支持工具调用的对话模型。")
