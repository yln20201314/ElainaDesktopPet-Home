"""Offline Japanese reading. Never sends replies to a server or writes them to a file."""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from shiboken6 import isValid

from .agent import secret_like
from .journal import atomic_write
from .pcm_player import PcmPlayer
from .voice_input import speech_environment
from .voice_lines import LINES
from .voice_pack import approved

PREFERENCE = "voice-choice-v1.txt"
MAX_AUDIO = 90 * 48000
MAX_TEXT = 4096


def pack_directory():
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return root / "voice-ja"


def phrase_file(root, message):
    key = hashlib.sha256((message + "\n" + LINES[message]).encode("utf8")).hexdigest()[:20]
    return root / "phrases" / (key + ".wav")


def valid_pack(root):
    files = [
        "ElainaSpeech.exe", "sample.wav", "sample.txt", "omnivoice.gguf",
        "translation/source.spm", "translation/model.bin", "translation/config.json",
        "translation/shared_vocabulary.json", "engine/audiocpp.dll",
    ]
    return root.is_dir() and all((root / f).is_file() for f in files)


def read_clip(path):
    with wave.open(str(path), "rb") as f:
        if (f.getnchannels(), f.getframerate(), f.getsampwidth()) != (1, 24000, 2):
            raise ValueError("unsupported voice clip")
        size = f.getnframes() * 2
        if not 4800 <= size <= MAX_AUDIO:
            raise ValueError("voice duration")
        pcm = f.readframes(f.getnframes())
        if len(pcm) != size:
            raise ValueError("incomplete voice clip")
        return pcm


class JapaneseVoice(QObject):
    changed = Signal()
    notice = Signal(str)
    finished = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.root = None
        self.preference = None
        self.mode = "system"
        self.status = ""
        self.player = PcmPlayer(self)
        self.player.finished.connect(self._finished_audio)
        self.process = None
        self.player_busy = False
        self.buffer = bytearray()
        self.next_pcm = None
        self.pending = False
        self.request = b""
        self.force_cpu = False
        self.began = False
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self._failure)
        self.release = QTimer(self)
        self.release.setSingleShot(True)
        self.release.timeout.connect(self._unload)

    def configure(self, directory, root=None):
        self.root = root or pack_directory()
        self.preference = directory / PREFERENCE
        try:
            saved = self.preference.read_bytes() if self.preference.stat().st_size <= 16 else b""
        except OSError:
            saved = b""
        if valid_pack(self.root) and saved != b"system":
            self.mode = "cpu" if saved == b"cpu" else "auto"
            self.force_cpu = self.mode == "cpu"
        self.changed.emit()

    @property
    def available(self):
        return self.root is not None and valid_pack(self.root)

    def choose(self, mode):
        if mode not in {"system", "auto", "cpu"} or not self.preference:
            return False
        if mode != "system" and not self.available:
            self.notice.emit("未找到日语语音包，请把完整的 voice-ja 文件夹放到程序旁。")
            return False
        try:
            atomic_write(self.preference, mode.encode("ascii"))
        except OSError:
            self.notice.emit("保存音色选择失败，请检查手帐目录。")
            return False
        self.stop(unload=True)
        self.mode = mode
        self.force_cpu = mode == "cpu"
        self.changed.emit()
        return True

    def _status(self, text):
        self.status = text
        self.changed.emit()

    def say(self, message):
        if not message.strip() or secret_like(message):
            return
        self.stop()
        if not self.available or self.mode == "system":
            self.notice.emit("日语语音包不可用，请检查 voice-ja 文件夹。")
            return
        if message in LINES:
            try:
                pcm = read_clip(phrase_file(self.root, message))
            except (OSError, EOFError, ValueError, wave.Error):
                pass
            else:
                self._play(pcm)
                return
        language = "ja" if message in LINES else "zh"
        text = LINES.get(message, message)[:MAX_TEXT]
        self.request = (json.dumps({"language": language, "text": text}, ensure_ascii=False) + "\n").encode()
        self.began = False
        self._send()

    def _send(self):
        self.pending = True
        self.release.stop()
        self.timeout.start(150000)
        self._status("正在准备日语朗读，首次加载可能较慢…" if not self.process else "正在合成日语…")
        if not self.process:
            if not approved(self.root):
                self.stop()
                self.notice.emit("语音程序校验不符，已停止合成。请从原版包重新解压 voice-ja。")
                return
            proc = self.process = QProcess(self)
            env = speech_environment()
            env.insert("PYINSTALLER_RESET_ENVIRONMENT", "1")
            proc.setProcessEnvironment(env)
            proc.setWorkingDirectory(str(self.root))
            proc.setStandardErrorFile(QProcess.nullDevice())
            proc.readyReadStandardOutput.connect(lambda: self._read(proc))
            proc.finished.connect(lambda *_: self._ended(proc))
            proc.errorOccurred.connect(lambda *_: self._ended(proc))
            proc.start(str(self.root / "ElainaSpeech.exe"), ["--pipe"] + (["--cpu"] if self.force_cpu else []))
        if self.process and self.process.write(self.request) < 0:
            self._failure()

    def _ended(self, proc):
        if self.process is not proc or not isValid(self.release):
            return
        self._unload()
        if not self.pending:
            return
        if not self.force_cpu and not self.began and self.request:
            self.force_cpu = True
            self._send()
        else:
            self._failure()

    def _read(self, proc):
        if proc is not self.process or not self.pending:
            return
        self.buffer.extend(bytes(proc.readAllStandardOutput()))
        if len(self.buffer) < 4:
            return
        size, = struct.unpack_from("<I", self.buffer)
        if size > MAX_AUDIO or size % 2 or len(self.buffer) > size + 4:
            self._failure()
            return
        if len(self.buffer) < size + 4:
            return
        pcm = bytes(self.buffer[4:])
        self.buffer.clear()
        self.timeout.stop()
        if not pcm:
            self.pending = False
            self.request = b""
            self.release.start(120000)
            if not self.player_busy:
                self._complete()
        elif self.player_busy:
            self.next_pcm = pcm
        else:
            self._play(pcm)

    def _play(self, pcm):
        try:
            self.player.play(pcm)
        except (OSError, RuntimeError):
            self.stop()
            self.notice.emit("未能播放日语语音，请检查声音输出设备。")
            return
        self.began = self.player_busy = True
        self._status("伊蕾娜正在朗读 · 日语")
        if self.pending and self.process:
            self.timeout.start(150000)
            self.process.write(b"\n")

    def _finished_audio(self):
        self.player_busy = False
        if self.next_pcm is not None:
            pcm, self.next_pcm = self.next_pcm, None
            self._play(pcm)
        elif self.pending:
            self._status("正在合成下一句…")
        else:
            self._complete()

    def _complete(self):
        # Neither cancellation nor a pause between segments is a finished reply.
        self._status("")
        self.finished.emit()

    def _failure(self):
        self.stop(unload=True)
        self.notice.emit("日语合成未完成。请检查语音包，或在个性设置中切换到 CPU 模式。")

    def _unload(self):
        proc, self.process = self.process, None
        self.release.stop()
        self.buffer.clear()
        if proc:
            if proc.state() != QProcess.NotRunning:
                proc.kill()
                proc.waitForFinished(1500)
            proc.deleteLater()

    def stop(self, *, unload=False):
        self.timeout.stop()
        self.player.stop()
        self.player_busy = False
        self.next_pcm = None
        self.request = b""
        if self.pending or unload:
            self.pending = False
            self._unload()
        if self.status:
            self._status("")
