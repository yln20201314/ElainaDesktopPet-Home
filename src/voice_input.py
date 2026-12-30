"""One Windows dictation request at a time. Speech only becomes an editable draft."""

from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

ERRORS = {
    3: "未找到普通话识别引擎。请安装 Windows 简体中文语音包，或使用键盘输入。",
    4: "无法启动中文识别，请检查系统语音包和 .NET Framework。",
    5: "无法打开麦克风，请检查默认输入设备与 Windows 麦克风隐私设置。",
    6: "没有听清，请再试一次，或使用键盘输入。",
    7: "听写超时，已停止使用麦克风。",
    8: "系统未安装中文语音包。",
}
MISSING = "缺少本地听写组件，请重新解压完整程序，或使用键盘输入。"


def helper_path():
    root = Path(__file__).resolve().parents[1]
    folder = root if getattr(sys, "frozen", False) else root / "build/voice"
    return folder / "ElainaVoice.exe"


def speech_environment():
    source = QProcessEnvironment.systemEnvironment()
    result = QProcessEnvironment()
    for key in (
        "SystemRoot",
        "WINDIR",
        "ProgramData",
        "ProgramFiles",
        "CommonProgramFiles",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "SystemDrive",
    ):
        if source.contains(key):
            result.insert(key, source.value(key))
    return result


class Dictation(QObject):
    changed = Signal(bool)
    draft = Signal(str)
    notice = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.limit = QTimer(self)
        self.limit.setSingleShot(True)
        self.limit.timeout.connect(lambda: self.stop(ERRORS[7]))

    @property
    def active(self):
        return self.process is not None

    def listen(self):
        if self.active:
            return
        helper = helper_path()
        if not helper.is_file():
            self.notice.emit(MISSING)
            return
        proc = self.process = QProcess(self)
        proc.setProcessEnvironment(speech_environment())
        proc.setWorkingDirectory(str(helper.parent))
        proc.setStandardErrorFile(QProcess.nullDevice())
        proc.finished.connect(lambda code, status: self.finished(proc, code, status))
        proc.errorOccurred.connect(lambda err: self.failed(proc, err))
        self.limit.start(14000)
        self.changed.emit(True)
        proc.start(str(helper), ["--listen"])

    def failed(self, proc, error):
        if proc is self.process and error == QProcess.FailedToStart:
            self.stop(MISSING)

    def release(self, proc):
        self.process = None
        self.limit.stop()
        proc.deleteLater()
        self.changed.emit(False)

    def stop(self, reason="已取消听写。"):
        if self.process is None:
            return
        proc = self.process
        self.release(proc)
        proc.kill()
        if proc.state() != QProcess.NotRunning:
            proc.waitForFinished(200)
        self.notice.emit(reason)

    def finished(self, proc, code, status):
        if proc is not self.process:
            return
        raw = bytes(proc.readAllStandardOutput())
        self.release(proc)
        if status != QProcess.NormalExit or code != 0:
            self.notice.emit(ERRORS.get(code, ERRORS[4]))
            return
        try:
            text = " ".join(raw.decode("utf8").split())
        except UnicodeError:
            text = ""
        if not text or not text.isprintable():
            self.notice.emit(ERRORS[6])
            return
        self.draft.emit(text)
