from __future__ import annotations

import math
import time


class FocusTimer:
    """Small monotonic countdown model, independent from the pet UI loop."""

    def __init__(self):
        self.deadline: float | None = None
        self.label: str | None = None

    @property
    def active(self) -> bool:
        return self.deadline is not None

    def start(self, duration_seconds: float, label: str, *, now: float | None = None) -> None:
        duration_seconds = float(duration_seconds)
        if not math.isfinite(duration_seconds) or duration_seconds <= 0:
            raise ValueError("duration_seconds must be a positive finite number")
        label = str(label).strip()
        if not label:
            raise ValueError("label must not be empty")
        self.deadline = (time.monotonic() if now is None else float(now)) + duration_seconds
        self.label = label

    def remaining_seconds(self, *, now: float | None = None) -> int:
        if self.deadline is None:
            return 0
        current = time.monotonic() if now is None else float(now)
        return max(0, math.ceil(self.deadline - current))

    def finish_if_due(self, *, now: float | None = None) -> str | None:
        if self.deadline is None or self.remaining_seconds(now=now) > 0:
            return None
        label = self.label
        self.cancel()
        return label

    def cancel(self) -> str | None:
        label = self.label
        self.deadline = None
        self.label = None
        return label
