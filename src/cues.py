"""Opt-in short WAV cues. Never change the system volume or play a default alert."""

import logging
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    import winsound


class Sounds:
    def __init__(self, root: Path):
        self.paths = {name: root / f"assets/audio/{name}.wav" for name in ("chime", "magic")}
        self.until = 0.0

    def play(self, name):
        if sys.platform != "win32" or (name == "magic" and time.monotonic() < self.until):
            return
        try:
            winsound.PlaySound(
                str(self.paths[name]), winsound.SND_FILENAME | winsound.SND_NODEFAULT | winsound.SND_ASYNC
            )
            self.until = time.monotonic() + (1.8 if name == "chime" else 1.3)
        except (RuntimeError, OSError):
            logging.warning("Cannot access the sound output")

    def stop(self):
        if sys.platform == "win32" and time.monotonic() < self.until:
            try:
                winsound.PlaySound(None, 0)
            except (RuntimeError, OSError):
                logging.warning("Cannot stop audio")
        self.until = 0.0
