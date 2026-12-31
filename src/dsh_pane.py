"""Manual, single-use handoff to a user-selected DSH session."""

import re
import hashlib
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from .style import PURPLE, button, label, row


def plugin_directory():
    return Path(__file__).resolve().parents[1] / "plugins" / "dsh-elaina-pet"


PLUGIN_FILES = ("cordis.patch.yml", "events.js", "index.js", "LICENSE", "package.json", "README.md")


def install_copy(directory):
    # Local pnpm packages may be linked. Offer a disposable copy, so changing
    # or removing a link cannot remove files from the app or a source checkout.
    source = plugin_directory()
    files = {name: (source / name).read_bytes() for name in PLUGIN_FILES}
    version = hashlib.sha256(b"".join(files.values())).hexdigest()[:12]
    base = directory / "dsh-plugins"
    base.mkdir(exist_ok=True, parents=True)
    for path in base.glob("elaina-" + version + "-*"):
        if (path.is_dir() and not path.is_symlink() and not path.is_junction()
                and {item.name for item in path.iterdir()} == set(files)
                and all((path / k).is_file() and not (path / k).is_symlink()
                        and (path / k).read_bytes() == v for k, v in files.items())):
            return path
    path = Path(tempfile.mkdtemp(prefix="elaina-" + version + "-", dir=base))
    for name, content in files.items():
        (path / name).write_bytes(content)
    return path


def copy_plugin_path(companion):
    if not companion.dsh.directory:
        companion.feedback.emit("离线自检不安装 DSH 插件。")
        return
    try:
        path = install_copy(companion.dsh.directory)
    except OSError:
        companion.feedback.emit("无法准备插件目录，请检查文件和本机数据目录。")
        return
    QApplication.clipboard().setText(str(path))
    companion.feedback.emit("已复制插件路径，请粘贴到 DSH 的「插件 → 添加插件」。")


class DshPane(QWidget):
    def __init__(self, chat):
        super().__init__()
        self.chat = chat
        self.link = chat.companion.dsh
        self.snapshot = None
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.reset)
        self.lockout = QTimer(self)
        self.lockout.setSingleShot(True)
        self.lockout.timeout.connect(lambda: self.confirm.setEnabled(True))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.connection = label("", 13, PURPLE, wrap=True)
        layout.addWidget(row(label("DSH 任务", 18, bold=True), self.connection, None,
                             button("返回对话", chat.back_to_chat)))
        layout.addWidget(label(
            "在 DSH 的目标会话输入 /elaina，领取两分钟内有效的一次性任务码。只发送下方内容。"
            "任务会进入该会话，沿用其模型、费用和工具权限。请在 DSH 查看结果及审批。",
            13, "#695d80", wrap=True))
        self.code = QLineEdit()
        self.code.setAccessibleName("一次性任务码")
        self.code.setPlaceholderText("6 位任务码")
        self.code.setMaxLength(6)
        self.code.setFixedWidth(126)
        self.code.setEchoMode(QLineEdit.Password)
        self.code.setInputMethodHints(Qt.ImhDigitsOnly | Qt.ImhSensitiveData)
        self.task = QPlainTextEdit()
        self.task.setAccessibleName("仅发给 DSH 的任务")
        self.task.setPlaceholderText("写一条任务，例如“检查当前项目的测试结果，先给我改进建议”。切页后草稿会清空。")
        self.task.setStyleSheet("QPlainTextEdit {border:1px solid #bbaed8;border-radius:10px;padding:8px;}")
        self.task.setTabChangesFocus(True)
        self.task.setMinimumHeight(46)
        self.feedback = label("", 13, "#695d80", wrap=True)
        self.review = button("检查任务", self.prepare, "primary")
        self.confirm = button("确认发送", self.send, "primary")
        self.edit = button("修改", self.unlock)
        layout.addWidget(self.task, 1)
        layout.addWidget(self.feedback)
        layout.addWidget(row(self.code, self.confirm, None, self.edit, self.review))
        self.link.changed.connect(self.sync)
        self.sync()

    def reset(self):
        self.code.clear()
        self.task.clear()
        self.unlock()

    def unlock(self):
        self.expiry.stop()
        self.lockout.stop()
        self.snapshot = None
        self.code.setReadOnly(False)
        self.task.setReadOnly(False)
        self.confirm.hide()
        self.edit.hide()
        self.review.show()
        self.feedback.setText(self.link.result or "请勿填写密钥。发送后请在 DSH 中管理任务。")

    def sync(self):
        self.connection.setText("整体状态 · " + self.link.status)
        ready = self.link.ready and not self.link.pending
        if not ready:
            self.reset()
        self.review.setEnabled(ready)
        self.task.setEnabled(ready)
        self.code.setEnabled(ready)
        if self.link.pending:
            self.feedback.setText("等待目标会话接收…")
        elif not self.snapshot:
            self.feedback.setText(self.link.result or "请勿填写密钥。发送后请在 DSH 中管理任务。")

    def prepare(self):
        text = self.task.toPlainText().strip()
        code = self.code.text()
        if not self.link.ready or self.link.pending or self.snapshot:
            return
        if not re.fullmatch(r"[0-9]{6}", code):
            self.feedback.setText("请从 DSH 的目标会话领取六位任务码。")
            return
        if not text or len(text.encode("utf-16-le")) > 3200 or re.search(r"[\x00-\x1f\x7f]", text):
            self.feedback.setText("请输入一行任务，最多 1600 个字符。")
            return
        if self.chat.setup.contains_key(text):
            self.task.clear()
            self.feedback.setText("已拦截疑似密钥。不要把密钥作为任务发送。")
            return
        self.snapshot = (self.link.socket, code, text)
        self.expiry.start(120000)
        self.task.setReadOnly(True)
        self.code.setReadOnly(True)
        self.review.hide()
        self.edit.show()
        self.confirm.show()
        self.confirm.setEnabled(False)
        self.lockout.start(500)
        self.feedback.setText("请核对上方全文及领取任务码的会话。确认后将提交给 DSH 执行。")

    def send(self):
        if (not self.snapshot or not self.confirm.isEnabled() or not self.isVisible()
                or not self.expiry.isActive() or self.window().isMinimized() or not self.window().isActiveWindow()):
            return
        sock, code, text = self.snapshot
        unchanged = (self.link.socket is sock and self.code.text() == code and
                     text == self.task.toPlainText().strip() and not self.chat.setup.contains_key(text))
        self.reset()
        if not unchanged or not self.link.submit(code, text):
            self.feedback.setText(self.link.result or "会话或任务发生变化，请重新检查。")

    def hideEvent(self, event):
        self.reset()
        super().hideEvent(event)
