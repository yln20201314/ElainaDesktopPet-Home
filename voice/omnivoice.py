"""Small binding for the audio.cpp 0.8 C ABI. No server, files or shell for synthesis."""

from __future__ import annotations

import ctypes as C
import os
import wave
from contextlib import ExitStack
from pathlib import Path

import numpy as np

P, S, I, N = C.c_void_p, C.c_char_p, C.c_int, C.c_size_t
F = C.POINTER(C.c_float)


class _Model(C.Structure):
    _fields_ = [(k, S) for k in ("family", "config", "weight", "spec")]


class _Backend(C.Structure):
    _fields_ = [("backend", S), ("device", I), ("threads", I)]


class OmniVoice:
    def __init__(self, root: Path, backend: str, *, steps=20):
        self.close_stack = ExitStack()
        self.steps = steps
        try:
            self.load(root, backend)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.close_stack.close()

    def load(self, root, backend):
        libs = (root / "engine").resolve()
        self.close_stack.enter_context(os.add_dll_directory(str(libs)))
        self.lib = C.CDLL(str(libs / "audiocpp.dll"))
        abi = self.lib.audiocpp_abi_version()
        if not 0x800 <= abi < 0x10000:
            raise RuntimeError("voice runtime version")
        for name, args in {
            "registry_create": (S, P),
            "model_load": (P, S, P, P, P),
            "session_create": (P, S, S, P, P, P),
            "request_set_text": (P, S, S),
            "request_set_option": (P, S, S),
            "request_set_voice_audio": (P, F, N, I, I),
            "session_run": (P, P, P),
            "result_audio": (P, P, P, P, P),
        }.items():
            fn = getattr(self.lib, "audiocpp_" + name)
            fn.argtypes, fn.restype = args, I
        self.lib.audiocpp_request_create.restype = P
        for name in ("registry", "model", "session", "request", "result"):
            fn = getattr(self.lib, "audiocpp_" + name + "_free")
            fn.argtypes, fn.restype = [P], None

        with wave.open(str(root / "sample.wav"), "rb") as wav:
            if not (wav.getnchannels() == 1 and wav.getsampwidth() == 2 and wav.getframerate() == 24000
                    and 24000 <= wav.getnframes() <= 480000):
                raise ValueError("voice sample format")
            self.sample = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32)
            self.sample *= 1 / 32768
        self.transcript = (root / "sample.txt").read_text(encoding="utf-8-sig").strip().encode()
        if not 1 <= len(self.transcript) <= 2000:
            raise ValueError("voice transcript")
        registry, model, self.session = P(), P(), P()
        self.check("registry_create", None, C.byref(registry))
        self.close_stack.callback(self.lib.audiocpp_registry_free, registry)
        spec = _Model(b"omnivoice", None, None, b"embedded")
        self.check("model_load", registry, str(root / "omnivoice.gguf").encode(), C.byref(spec), None, C.byref(model))
        self.close_stack.callback(self.lib.audiocpp_model_free, model)
        index = 0
        if backend == "auto":
            backend, index = preferred_device(libs)
        self.backend = backend
        device = _Backend(backend.encode("ascii"), index, max(1, min(6, (os.cpu_count() or 4) // 2)))
        self.check("session_create", model, b"tts", b"offline", C.byref(device), None, C.byref(self.session))
        self.close_stack.callback(self.lib.audiocpp_session_free, self.session)

    def check(self, name, *args):
        status = getattr(self.lib, "audiocpp_" + name)(*args)
        if status:
            raise RuntimeError(name, status)

    def synthesize(self, text: str) -> bytes:
        """Return mono 24 kHz signed 16-bit PCM for one Japanese segment."""
        with ExitStack() as stack:
            req = self.lib.audiocpp_request_create()
            if not req:
                raise MemoryError
            stack.callback(self.lib.audiocpp_request_free, req)
            self.check("request_set_voice_audio", req, self.sample.ctypes.data_as(F), len(self.sample), 24000, 1)
            self.check("request_set_text", req, text.encode("utf8"), b"ja")
            for name, value in ((b"reference_text", self.transcript), (b"seed", b"1147"),
                                (b"num_inference_steps", str(self.steps).encode("ascii"))):
                self.check("request_set_option", req, name, value)
            result = P()
            self.check("session_run", self.session, req, C.byref(result))
            stack.callback(self.lib.audiocpp_result_free, result)
            samples, frames, rate, channels = F(), N(), I(), I()
            self.check("result_audio", result, C.byref(samples), C.byref(frames), C.byref(rate), C.byref(channels))
            if not (samples and rate.value == 24000 and channels.value == 1 and 2400 <= frames.value <= 24000 * 90):
                raise ValueError("invalid audio")
            pcm = np.ctypeslib.as_array(samples, shape=(frames.value,))
            if not np.isfinite(pcm).all() or np.abs(pcm).max() < 0.004:
                raise ValueError("empty audio")
            return (np.clip(pcm, -1, 1) * 31500).astype("<i2").tobytes()


def preferred_device(libs):
    """Use a discrete Vulkan GPU where possible, then the CPU on integrated-only machines."""
    registry = C.CDLL(str(libs / "ggml.dll"))
    core = C.CDLL(str(libs / "ggml-base.dll"))
    registry.ggml_backend_dev_count.restype = N
    registry.ggml_backend_dev_get.argtypes, registry.ggml_backend_dev_get.restype = [N], P
    core.ggml_backend_dev_name.argtypes, core.ggml_backend_dev_name.restype = [P], S
    core.ggml_backend_dev_type.argtypes = [P]
    core.ggml_backend_dev_memory.argtypes = [P, P, P]
    devices = []
    for i in range(registry.ggml_backend_dev_count()):
        dev = registry.ggml_backend_dev_get(i)
        name = core.ggml_backend_dev_name(dev)
        # GGML_BACKEND_DEVICE_TYPE_GPU = 1. Integrated adapters report IGPU.
        if name.startswith(b"Vulkan") and name[6:].isdigit() and core.ggml_backend_dev_type(dev) == 1:
            free, total = N(), N()
            core.ggml_backend_dev_memory(dev, C.byref(free), C.byref(total))
            if total.value >= 3 * 1024**3:
                devices.append((free.value, int(name[6:])))
    return ("vulkan", max(devices)[1]) if devices else ("cpu", 0)
