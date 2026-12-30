from __future__ import annotations

from dataclasses import dataclass


@dataclass
class EmotionSystem:
    anger: float = 0.0
    happiness: float = 0.0
    sleepiness: float = 0.0
    last_interaction_ms: int = 0
    anger_decay_per_second: float = 7.0
    anger_trigger: float = 32.0
    anger_recover: float = 12.0
    happy_decay_per_second: float = 4.0
    anger_hold_until: float = 0.0

    def tick(self, elapsed_ms: int, *, now_s: float = 0.0) -> None:
        seconds = max(0, elapsed_ms) / 1000.0
        if self.anger > 0 and now_s >= self.anger_hold_until:
            self.anger = max(0.0, self.anger - self.anger_decay_per_second * seconds)
        if self.happiness > 0:
            self.happiness = max(0.0, self.happiness - self.happy_decay_per_second * seconds)
        self.sleepiness = min(100.0, self.sleepiness + seconds * 0.15)

    def tap(self, now_ms: int, strength: float = 12.0) -> None:
        self.last_interaction_ms = now_ms
        self.anger = min(100.0, self.anger + strength)
        self.happiness = max(0.0, self.happiness - 2.0)

    def provoke(self, now_ms: int, strength: float = 12.0, hold_seconds: float = 2.5) -> None:
        self.tap(now_ms, strength)
        self.anger_hold_until = max(self.anger_hold_until, now_ms / 1000.0 + hold_seconds)

    def pet(self, now_ms: int) -> None:
        self.last_interaction_ms = now_ms
        self.happiness = min(100.0, self.happiness + 20.0)
        self.anger = max(0.0, self.anger - 4.0)
        self.sleepiness = max(0.0, self.sleepiness - 6.0)
