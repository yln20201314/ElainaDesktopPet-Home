"""User-scoped named pipe for the optional DeepSeek Harness companion plugin."""

from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer

from .agent import secret_like
from .journal import atomic_write

FLAG = "dsh-enabled-v1.txt"
LINK = "dsh-link-v1.json"
STATES = {
    "idle": "已连接 · 空闲",
    "thinking": "正在思考",
    "working": "正在使用工具",
    "approval": "等你确认或回答",
    "done": "本轮已完成",
    "cancelled": "本轮已停止",
    "failed": "本轮未完成",
}
RESULTS = {
    "accepted": "DSH 已接收。请在 DSH 查看执行结果和审批请求。",
    "expired": "任务码无效或已过期，请在目标会话重新输入 /elaina。",
    "busy": "目标会话已变化，请在空闲的主会话重新配对。",
    "rejected": "任务格式不符合要求，请检查内容后重新配对。",
    "unknown": "送达状态未知，请先到 DSH 核对。没有自动重发。",
}


class DshLink(QObject):
    changed = Signal()
    event = Signal(str)
    notice = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.directory = self.server = self.socket = None
        self.token = self.state = self.pending = self.result = ""
        self.ready = False
        self.buffer = bytearray()
        self.pulse = QTimer(self)
        self.pulse.setInterval(4000)
        self.pulse.timeout.connect(self._ping)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self._drop)

    @property
    def enabled(self):
        return self.server is not None

    @property
    def status(self):
        if not self.enabled:
            return "已关闭"
        if not self.ready:
            return "等待连接 · 请启动 DSH 并启用插件"
        return STATES.get(self.state, STATES["idle"])

    def configure(self, directory: Path):
        self.directory = directory
        # A stale endpoint is never reused after an app restart.
        try:
            (directory / LINK).unlink(missing_ok=True)
            if (directory / FLAG).is_file():
                self.enable(True)
        except OSError:
            self.notice.emit("DSH 本机设置不可用。")

    def enable(self, enabled):
        if not self.directory or bool(enabled) == self.enabled:
            return
        flag = self.directory / FLAG
        if not enabled:
            self.close()
            try:
                flag.unlink(missing_ok=True)
            except OSError:
                self.notice.emit("当前联动已停止，关闭偏好保存失败。")
            return
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.setMaxPendingConnections(3)
        pipe = "ElainaDSH-" + secrets.token_hex(16)
        self.token = secrets.token_hex(32)
        self.server.newConnection.connect(self._accept)
        try:
            if not self.server.listen(pipe):
                raise OSError
            raw = json.dumps({"pipe": pipe, "token": self.token}).encode("ascii")
            atomic_write(self.directory / LINK, raw)
            if not flag.exists():
                atomic_write(flag, b"on")
        except OSError:
            self.close()
            self.notice.emit("无法启动 DSH 联动，请检查本机数据目录。")
        self.changed.emit()

    def _accept(self):
        while self.server and self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            if self.socket is not None:
                sock.abort()
                sock.deleteLater()
                continue
            self.socket = sock
            self.last_seen = time.monotonic()
            sock.setReadBufferSize(8192)
            sock.disconnected.connect(lambda s=sock: self._lost(s))
            sock.readyRead.connect(lambda s=sock: self._read(s))
            self.pulse.start()
            self._read(sock)

    def _lost(self, sock):
        if sock is self.socket:
            self._drop()

    def _drop(self):
        sock, self.socket = self.socket, None
        self.pulse.stop()
        self.deadline.stop()
        self.ready = False
        self.state = ""
        self.buffer.clear()
        if self.pending:
            self.result = RESULTS["unknown"]
        self.pending = ""
        if sock is not None:
            sock.abort()
            sock.deleteLater()
        self.changed.emit()

    def _write(self, obj):
        raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf8")
        if not self.socket or self.socket.write(raw) != len(raw):
            self._drop()
            return False
        return True

    def _ping(self):
        if not self.ready or time.monotonic() - self.last_seen > 15:
            self._drop()
        else:
            self._write({"type": "ping"})

    def _read(self, sock):
        if sock is not self.socket:
            return
        self.buffer.extend(bytes(sock.readAll()))
        try:
            while b"\n" in self.buffer:
                end = self.buffer.index(b"\n")
                if end > 512:
                    raise ValueError
                data = json.loads(self.buffer[:end].decode("utf8"))
                del self.buffer[:end + 1]
                if not isinstance(data, dict) or not self._frame(data):
                    raise ValueError
                self.last_seen = time.monotonic()
            if len(self.buffer) > 512:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            self._drop()

    def _frame(self, data):
        if not self.ready:
            if data.get("type") != "hello" or not secrets.compare_digest(data.get("token", ""), self.token):
                return False
            if not self._write({"type": "ready"}):
                return False
            self.ready = True
            self.state = "idle"
            self.changed.emit()
        elif data == {"type": "pong"}:
            pass
        elif data.get("type") == "state" and data.get("value") in STATES and len(data) == 2:
            if data["value"] != self.state:
                self.state = data["value"]
                self.changed.emit()
                self.event.emit(self.state)
        elif data.get("type") == "ack" and data.get("result") in RESULTS and len(data) == 3:
            if self.pending and data.get("id") == self.pending:
                self.deadline.stop()
                self.pending = ""
                self.result = RESULTS[data["result"]]
                self.changed.emit()
        else:
            return False
        return True

    def submit(self, code, text):
        if (not self.ready or self.pending or not re.fullmatch(r"[0-9]{6}", code)
                or not text.strip() or len(text.encode("utf-16-le")) > 3200
                or re.search(r"[\x00-\x1f\x7f]", text) or secret_like(text)):
            return False
        self.pending = secrets.token_hex(16)
        self.result = ""
        self.deadline.start(8000)
        self.changed.emit()
        return self._write({"type": "task", "id": self.pending, "text": text, "code": code})

    def close(self):
        if self.server:
            self.server.close()
            self.server.deleteLater()
            self.server = None
            try:
                (self.directory / LINK).unlink(missing_ok=True)
            except OSError:
                pass
        self.token = ""
        self._drop()
