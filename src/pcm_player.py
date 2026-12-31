"""Independent 24 kHz mono WaveOut handle. Never changes the system mixer."""

import ctypes as C
import sys

from PySide6.QtCore import QObject, QTimer, Signal


class _Format(C.Structure):
    _pack_ = 1
    _fields_ = [("kind", C.c_uint16), ("channels", C.c_uint16), ("rate", C.c_uint32),
                ("bytes_per_second", C.c_uint32), ("align", C.c_uint16),
                ("bits", C.c_uint16), ("extension", C.c_uint16)]


class _Header(C.Structure):
    _fields_ = [("data", C.c_void_p), ("length", C.c_uint32), ("recorded", C.c_uint32),
                ("user", C.c_size_t), ("flags", C.c_uint32), ("loops", C.c_uint32),
                ("next", C.c_void_p), ("reserved", C.c_size_t)]


class PcmPlayer(QObject):
    finished = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.handle = C.c_void_p()
        self.poll = QTimer(self)
        self.poll.setInterval(30)
        self.poll.timeout.connect(self._poll)

    def play(self, pcm):
        if sys.platform != "win32" or not pcm or len(pcm) % 2:
            raise OSError("PCM")
        self.stop()
        self.lib = C.WinDLL("winmm", winmode=0x800)
        fmt = _Format(1, 1, 24000, 48000, 2, 16, 0)
        if self.lib.waveOutOpen(C.byref(self.handle), -1, C.byref(fmt), 0, 0, 0):
            self.handle = C.c_void_p()
            raise OSError("audio output")
        self.buffer = C.create_string_buffer(pcm)
        self.header = _Header(C.addressof(self.buffer), len(pcm))
        args = self.handle, C.byref(self.header), C.sizeof(_Header)
        if self.lib.waveOutPrepareHeader(*args) or self.lib.waveOutWrite(*args):
            self.stop()
            raise OSError("playback")
        self.poll.start()

    def _poll(self):
        if self.header.flags & 1:  # WHDR_DONE
            self.stop()
            self.finished.emit()

    def stop(self):
        self.poll.stop()
        if self.handle.value:
            self.lib.waveOutReset(self.handle)
            self.lib.waveOutUnprepareHeader(self.handle, C.byref(self.header), C.sizeof(_Header))
            self.lib.waveOutClose(self.handle)
            self.handle = C.c_void_p()
            self.buffer = None
