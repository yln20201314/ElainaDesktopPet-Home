from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import random

from .emotion_system import EmotionSystem
from .state_machine import PetState


@dataclass(frozen=True)
class BehaviorRequest:
    state: PetState
    reason: str
    priority: int = 0


@dataclass(frozen=True)
class BehaviorStep:
    state: PetState
    clip: str
    reason: str


class BehaviorEngine:
    """Decision layer for autonomous and manually requested actions.

    The engine never writes pixmaps. It returns a legal action plan that the
    window executes through StateMachine and AnimationPlayer.
    """

    def __init__(self, emotion: EmotionSystem, *, rng=None, cooldowns=None, history_size=8, happy_timing=None, angry_timing=None):
        self.emotion = emotion
        self.rng = rng or random.Random()
        self.cooldowns = cooldowns or {"blink": 2.0, "walk": 8.0, "sit": 14.0, "sleep": 50.0, "happy": 7.0}
        self.last_action: dict[str, float] = {}
        self.recent_actions = deque(maxlen=history_size)
        self.last_auto_action_s = -1e9
        self.now_s = 0.0
        self.auto_behavior_enabled = True
        self.auto_walk_enabled = False
        happy_timing = happy_timing or {}
        self.happy_duration_min = float(happy_timing.get("duration_min", 2.5))
        self.happy_duration_max = float(happy_timing.get("duration_max", 5.0))
        self.happy_max_duration = float(happy_timing.get("max_duration", 8.0))
        self.happy_end_time: float | None = None
        self.happy_started_at: float | None = None
        self.happy_extension_pending = 0.0
        angry_timing = angry_timing or {}
        self.angry_duration_min = float(angry_timing.get("duration_min", 2.5))
        self.angry_duration_max = float(angry_timing.get("duration_max", 5.0))
        self.angry_max_duration = float(angry_timing.get("max_duration", 8.0))
        self.anger_end_time: float | None = None
        self.anger_started_at: float | None = None
        self.anger_extension_pending = 0.0
        self.walk_last_time = -1e9

    def tick(self, elapsed_ms: int) -> None:
        self.now_s += max(0, elapsed_ms) / 1000.0
        self.emotion.tick(elapsed_ms, now_s=self.now_s)

    def _available(self, name: str) -> bool:
        return self.now_s - self.last_action.get(name, -1e9) >= self.cooldowns.get(name, 0.0)

    def record(self, name: str) -> None:
        self.last_action[name] = self.now_s
        self.recent_actions.append(name)

    def on_tap(self) -> BehaviorRequest:
        self.emotion.tap(round(self.now_s * 1000))
        self.record("tap")
        if self.emotion.anger >= self.emotion.anger_trigger:
            return BehaviorRequest(PetState.ANGRY_ENTER, "repeated taps", 80)
        return BehaviorRequest(PetState.HAPPY_ENTER, "friendly tap", 30)

    def on_double_tap(self) -> BehaviorRequest:
        self.emotion.pet(round(self.now_s * 1000))
        self.record("pet")
        return BehaviorRequest(PetState.HAPPY_ENTER, "double tap", 35)

    def begin_happy(self, now: float | None = None) -> float:
        """Start the finite HAPPY lifetime using a monotonic clock value."""
        now = self.now_s if now is None else now
        duration = self.rng.uniform(self.happy_duration_min, self.happy_duration_max)
        duration = min(duration, self.happy_max_duration)
        if self.happy_extension_pending:
            duration = min(self.happy_max_duration, duration + self.happy_extension_pending)
            self.happy_extension_pending = 0.0
        self.happy_started_at = now
        self.happy_end_time = now + duration
        return self.happy_end_time

    def extend_happy(self, now: float | None = None, amount: float | None = None) -> float | None:
        """Extend an active HAPPY state without replaying HAPPY_ENTER."""
        now = self.now_s if now is None else now
        amount = amount if amount is not None else self.rng.uniform(0.5, 1.5)
        if self.happy_end_time is None:
            self.happy_extension_pending = min(self.happy_max_duration, self.happy_extension_pending + amount)
            return None
        self.happy_end_time = min(self.happy_started_at + self.happy_max_duration, self.happy_end_time + amount)
        return self.happy_end_time

    def happy_timed_out(self, now: float | None = None) -> bool:
        now = self.now_s if now is None else now
        return self.happy_end_time is not None and now >= self.happy_end_time

    def clear_happy_lifetime(self) -> None:
        self.happy_end_time = None
        self.happy_started_at = None
        self.happy_extension_pending = 0.0

    def begin_angry(self, now: float | None = None) -> float:
        now = self.now_s if now is None else now
        duration = min(self.angry_max_duration, self.rng.uniform(self.angry_duration_min, self.angry_duration_max))
        if self.anger_extension_pending:
            duration = min(self.angry_max_duration, duration + self.anger_extension_pending)
            self.anger_extension_pending = 0.0
        self.walk_last_time = -1e9
        self.anger_started_at = now
        self.anger_end_time = now + duration
        return self.anger_end_time

    def extend_angry(self, now: float | None = None, amount: float | None = None) -> float | None:
        amount = amount if amount is not None else self.rng.uniform(0.5, 1.5)
        if self.anger_end_time is None:
            self.anger_extension_pending = min(self.angry_max_duration, self.anger_extension_pending + amount)
            return None
        self.anger_end_time = min(self.anger_started_at + self.angry_max_duration, self.anger_end_time + amount)
        return self.anger_end_time

    def angry_timed_out(self, now: float | None = None) -> bool:
        now = self.now_s if now is None else now
        return self.anger_end_time is not None and (now >= self.anger_end_time or self.emotion.anger <= self.emotion.anger_recover)

    def clear_angry_lifetime(self) -> None:
        self.anger_end_time = None
        self.anger_started_at = None
        self.anger_extension_pending = 0.0
        self.walk_last_time = -1e9

    def request_action(self, action: str, *, current: PetState, source: str = "user") -> list[BehaviorStep]:
        """Return a transition-safe plan for an explicit action request."""
        action = action.lower().strip()
        if action == "angry":
            self.emotion.provoke(round(self.now_s * 1000), strength=max(12.0, self.emotion.anger_trigger), hold_seconds=2.5)
            if current in {PetState.ANGRY_ENTER, PetState.ANGRY}:
                self.extend_angry()
                self.record(f"{source}:{action}")
                return []
        elif action == "happy":
            self.emotion.pet(round(self.now_s * 1000))
            if current in {PetState.HAPPY_ENTER, PetState.HAPPY}:
                self.extend_happy()
                self.record(f"{source}:{action}")
                return []
        self.record(f"{source}:{action}")

        exits = {
            PetState.SIT: BehaviorStep(PetState.SIT_EXIT, "sit_exit", f"{source}: leave sit"),
            PetState.SIT_ENTER: BehaviorStep(PetState.SIT_EXIT, "sit_exit", f"{source}: cancel sit entry"),
            PetState.SLEEP: BehaviorStep(PetState.SLEEP_EXIT, "sleep_exit", f"{source}: wake sleep"),
            PetState.SLEEP_ENTER: BehaviorStep(PetState.SLEEP_EXIT, "sleep_exit", f"{source}: cancel sleep entry"),
            PetState.HAPPY: BehaviorStep(PetState.HAPPY_EXIT, "happy_exit", f"{source}: leave happy"),
            PetState.HAPPY_ENTER: BehaviorStep(PetState.HAPPY_EXIT, "happy_exit", f"{source}: cancel happy entry"),
            PetState.ANGRY: BehaviorStep(PetState.ANGRY_EXIT, "angry_exit", f"{source}: leave angry"),
            PetState.ANGRY_ENTER: BehaviorStep(PetState.ANGRY_EXIT, "angry_exit", f"{source}: cancel angry entry"),
        }
        if action in {"stand", "reset", "idle"}:
            return [exits[current]] if current in exits else [BehaviorStep(PetState.IDLE, "idle", f"{source}: idle")]
        if action in {"wake", "wakeup"}:
            return [BehaviorStep(PetState.SLEEP_EXIT, "sleep_exit", f"{source}: wake")]
        if action == "sleep" and current in {PetState.SIT, PetState.SIT_ENTER, PetState.SIT_EXIT}:
            return [BehaviorStep(PetState.SLEEP, "sleep", f"{source}: sleep while seated")]

        target = {
            "blink": BehaviorStep(PetState.BLINK, "blink", f"{source}: blink"),
            "walk_left": BehaviorStep(PetState.WALK_LEFT, "walk", f"{source}: walk left"),
            "walk_right": BehaviorStep(PetState.WALK_RIGHT, "walk", f"{source}: walk right"),
            "turn": BehaviorStep(PetState.TURN, "turn", f"{source}: turn"),
            "sit": BehaviorStep(PetState.SIT_ENTER, "sit_enter", f"{source}: sit"),
            "sleep": BehaviorStep(PetState.SLEEP_ENTER, "sleep_enter", f"{source}: sleep"),
            "happy": BehaviorStep(PetState.HAPPY_ENTER, "happy_enter", f"{source}: happy"),
            "angry": BehaviorStep(PetState.ANGRY_ENTER, "angry_enter", f"{source}: angry"),
        }.get(action)
        if target is None:
            raise ValueError(f"Unknown action: {action}")
        if current == target.state or (action == "sleep" and current in {PetState.SLEEP, PetState.SLEEP_ENTER}) or (action == "sit" and current in {PetState.SIT, PetState.SIT_ENTER}):
            return []
        return [exits[current], target] if current in exits else [target]

    def can_auto_walk(self, now: float, cooldown: float) -> bool:
        return now - self.walk_last_time >= cooldown

    def record_auto_walk(self, now: float) -> None:
        self.walk_last_time = now

    def choose_idle_activity(self, current: PetState, *, allow_blink: bool = True) -> BehaviorRequest | None:
        if self.auto_behavior_enabled and self.emotion.anger >= self.emotion.anger_trigger and current not in {PetState.ANGRY, PetState.ANGRY_ENTER}:
            return BehaviorRequest(PetState.ANGRY_ENTER, "anger threshold", 80)
        candidates = []
        if current in {PetState.IDLE, PetState.SIT}:
            if allow_blink and self._available("blink"): candidates.append(("blink", PetState.BLINK, 0.28))
            # Walking has its own screen-aware scheduler in PetWindow. Keeping
            # it out of this generic idle picker avoids two competing timers
            # starting movement with different cooldown and direction rules.
            if self.auto_behavior_enabled and current == PetState.IDLE and self._available("sit"): candidates.append(("sit", PetState.SIT_ENTER, 0.16))
            if self.auto_behavior_enabled and current == PetState.IDLE and self._available("sleep"): candidates.append(("sleep", PetState.SLEEP_ENTER, 0.08))
        if not candidates or self.now_s - self.last_auto_action_s < 4.5:
            return None
        candidates = [(name, state, weight * (0.25 if name in self.recent_actions else 1.0)) for name, state, weight in candidates]
        total = sum(weight for _, _, weight in candidates)
        pick = self.rng.random() * total
        for name, state, weight in candidates:
            pick -= weight
            if pick <= 0:
                self.record(name)
                self.last_auto_action_s = self.now_s
                return BehaviorRequest(state, f"autonomous {name}")
        return None
