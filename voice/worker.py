"""Offline translation and speech worker. One request at a time, on private pipes."""

from __future__ import annotations

import json
import os
import re
import struct
import sys
from pathlib import Path

MAX_TEXT = 4096
MAX_CHUNK = 66


def phrases(text, size):
    text = re.sub(r"\x00|[\x01-\x09\x0b-\x1f]", " ", text)
    text = re.sub(r"[\[\]<>*#\x60]", "", text)
    for paragraph in re.split(r"[\r\n]+", text):
        pending = ""
        for part in re.split(r"(?<=[。！？?!])", paragraph.strip()):
            if pending and len(pending + part) > size:
                yield pending.strip()
                pending = ""
            pending += part
            while len(pending) > size:
                cut = max(pending.rfind(c, size // 2, size) for c in "，、,；： ") + 1
                cut = cut or size
                yield pending[:cut].strip()
                pending = pending[cut:]
        if pending.strip():
            yield pending.strip()


class Translator:
    def __init__(self, root):
        from ctranslate2 import Translator as Marian
        from sentencepiece import SentencePieceProcessor

        directory = root / "translation"
        self.model = Marian(str(directory), intra_threads=4, compute_type="int8")
        self.encoder = SentencePieceProcessor(model_proto=(directory / "source.spm").read_bytes())
        self.tokens = json.loads((directory / "shared_vocabulary.json").read_text(encoding="utf8"))
        if len(self.tokens) != len(self.encoder):
            raise ValueError("translation vocabulary mismatch")

    def translate(self, text):
        for line in phrases(text, 48):
            if not line:
                continue
            if re.search(r"[ぁ-ヿ]", line) and not re.search(r"[这们说没吗还对个]", line):
                yield line
                continue
            # OPUS sepvoc uses different source and target strings with shared numeric
            # indices. Giving Mandarin strings to CTranslate2's target lookup loses words.
            ids = self.encoder.encode(line.replace("伊蕾娜", "イレイナ"))
            tokens = [self.tokens[i] for i in ids] + ["</s>"]
            result, = self.model.translate_batch(
                [tokens], beam_size=3, max_decoding_length=min(140, 4 * len(tokens) + 16),
                no_repeat_ngram_size=5, disable_unk=True,
            )
            japanese = "".join(result.hypotheses[0]).replace("▁", " ").strip()
            if "伊蕾娜" in line:
                japanese = japanese.replace("イライナ", "イレイナ").replace("イレーナ", "イレイナ")
            if not japanese:
                raise ValueError("empty translation")
            yield from phrases(japanese, MAX_CHUNK)


class Voice:
    def __init__(self, root, cpu=False):
        self.root = root
        self.cpu = cpu
        self.engine = None
        self.translator = None

    def close(self):
        if self.engine:
            self.engine.close()
            self.engine = None

    def generate(self, mode, text):
        from omnivoice import OmniVoice

        if mode == "zh":
            if not self.translator:
                self.translator = Translator(self.root)
            segments = self.translator.translate(text)
        else:
            segments = phrases(text, MAX_CHUNK)
        for segment in segments:
            if not segment or not re.search(r"\w", segment):
                continue
            try:
                if not self.engine:
                    self.engine = OmniVoice(self.root, "cpu" if self.cpu else "auto")
                    if self.engine.backend == "cpu":
                        self.cpu = True
                        self.engine.steps = 14
                pcm = self.engine.synthesize(segment)
            except (RuntimeError, OSError, MemoryError, ValueError):
                if self.cpu:
                    raise
                self.close()
                self.cpu = True
                self.engine = OmniVoice(self.root, "cpu", steps=14)
                pcm = self.engine.synthesize(segment)
            yield pcm


def serve(source, output, voice):
    """Little-endian length + raw PCM. Only render the next part on request."""
    while line := source.readline(65537):
        if len(line) > 65536 or not line.endswith(b"\n"):
            return 2
        command = json.loads(line)
        mode, text = command["language"], command["text"]
        if mode not in ("zh", "ja") or not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT:
            return 2
        for pcm in voice.generate(mode, text):
            output.write(struct.pack("<I", len(pcm)))
            output.write(pcm)
            output.flush()
            if source.readline(2) != b"\n":
                return 0
        output.write(b"\0\0\0\0")
        output.flush()
    return 0


def main():
    # Deliberately expose neither the Chinese reply nor decoded audio on the command line.
    root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
    os.chdir(root)
    if sys.argv[1:] not in (["--pipe"], ["--pipe", "--cpu"]):
        return 2
    voice = Voice(Path("."), "--cpu" in sys.argv)
    try:
        return serve(sys.stdin.buffer, sys.stdout.buffer, voice)
    except (Exception, KeyboardInterrupt):
        return 3
    finally:
        voice.close()


if __name__ == "__main__":
    raise SystemExit(main())
