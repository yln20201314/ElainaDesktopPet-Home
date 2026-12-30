from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from collections import deque


class PetState(str, Enum):
    STARTING = "STARTING"
    IDLE = "IDLE"
    BLINK = "BLINK"
    FLY = "FLY"
    READ = "READ"
    EAT = "EAT"
    WALK_LEFT = "WALK_LEFT"
    WALK_RIGHT = "WALK_RIGHT"
    TURN = "TURN"
    SIT_ENTER = "SIT_ENTER"
    SIT = "SIT"
    SIT_EXIT = "SIT_EXIT"
    SLEEP_ENTER = "SLEEP_ENTER"
    SLEEP = "SLEEP"
    SLEEP_EXIT = "SLEEP_EXIT"
    HAPPY_ENTER = "HAPPY_ENTER"
    HAPPY = "HAPPY"
    HAPPY_EXIT = "HAPPY_EXIT"
    ANGRY_ENTER = "ANGRY_ENTER"
    ANGRY = "ANGRY"
    ANGRY_EXIT = "ANGRY_EXIT"
    DRAGGING = "DRAGGING"
    GRAB_ENTER = "GRAB_ENTER"
    GRAB_HOLD = "GRAB_HOLD"
    DROP_FALL = "DROP_FALL"
    LAND_IMPACT = "LAND_IMPACT"
    FALLEN = "FALLEN"
    GET_UP = "GET_UP"


@dataclass(frozen=True)
class Transition:
    source: PetState
    target: PetState
    reason: str = ""


class StateMachine:
    """Validates transitions and keeps stable-state recovery context."""

    TRANSITIONS = {
        PetState.STARTING: {PetState.IDLE},
        PetState.IDLE: {PetState.FLY, PetState.READ, PetState.EAT, PetState.BLINK, PetState.WALK_LEFT, PetState.WALK_RIGHT, PetState.SIT_ENTER, PetState.SLEEP_ENTER, PetState.HAPPY_ENTER, PetState.ANGRY_ENTER, PetState.DRAGGING},
        PetState.BLINK: {PetState.IDLE},
        PetState.FLY: {PetState.IDLE, PetState.GRAB_ENTER},
        PetState.READ: {PetState.IDLE, PetState.GRAB_ENTER},
        PetState.EAT: {PetState.IDLE, PetState.GRAB_ENTER},
        PetState.WALK_LEFT: {PetState.TURN, PetState.IDLE, PetState.DRAGGING},
        PetState.WALK_RIGHT: {PetState.TURN, PetState.IDLE, PetState.DRAGGING},
        PetState.TURN: {PetState.WALK_LEFT, PetState.WALK_RIGHT, PetState.IDLE},
        PetState.SIT_ENTER: {PetState.SIT, PetState.SIT_EXIT, PetState.DRAGGING, PetState.ANGRY_ENTER},
        PetState.SIT: {PetState.SIT_EXIT, PetState.SLEEP, PetState.BLINK, PetState.HAPPY_ENTER, PetState.ANGRY_ENTER, PetState.DRAGGING},
        PetState.SIT_EXIT: {PetState.IDLE, PetState.SLEEP, PetState.WALK_LEFT, PetState.WALK_RIGHT, PetState.DRAGGING},
        PetState.SLEEP_ENTER: {PetState.SLEEP, PetState.SLEEP_EXIT, PetState.DRAGGING, PetState.ANGRY_ENTER},
        PetState.SLEEP: {PetState.SLEEP_EXIT, PetState.DRAGGING, PetState.ANGRY_ENTER},
        PetState.SLEEP_EXIT: {PetState.IDLE, PetState.SIT, PetState.DRAGGING},
        PetState.HAPPY_ENTER: {PetState.HAPPY, PetState.HAPPY_EXIT, PetState.DRAGGING, PetState.ANGRY_ENTER},
        PetState.HAPPY: {PetState.HAPPY_EXIT, PetState.ANGRY_ENTER, PetState.DRAGGING},
        PetState.HAPPY_EXIT: {PetState.IDLE, PetState.SIT, PetState.DRAGGING},
        PetState.ANGRY_ENTER: {PetState.ANGRY, PetState.ANGRY_EXIT, PetState.DRAGGING},
        PetState.ANGRY: {PetState.ANGRY_EXIT, PetState.DRAGGING},
        PetState.ANGRY_EXIT: {PetState.IDLE, PetState.SIT, PetState.SLEEP, PetState.DRAGGING},
        PetState.DRAGGING: set(PetState),
        PetState.GRAB_ENTER: {PetState.GRAB_HOLD, PetState.DROP_FALL, PetState.DRAGGING},
        PetState.GRAB_HOLD: {PetState.DROP_FALL, PetState.DRAGGING},
        PetState.DROP_FALL: {PetState.LAND_IMPACT, PetState.DRAGGING},
        PetState.LAND_IMPACT: {PetState.FALLEN, PetState.DRAGGING},
        PetState.FALLEN: {PetState.GET_UP, PetState.DRAGGING},
        PetState.GET_UP: {PetState.IDLE, PetState.DRAGGING},
    }

    def __init__(self, initial: PetState = PetState.STARTING):
        self.current = initial
        self.previous_stable = PetState.IDLE
        self.history: deque[Transition] = deque(maxlen=256)

    @property
    def is_stable(self):
        return self.current in {PetState.IDLE, PetState.SIT, PetState.SLEEP, PetState.ANGRY, PetState.HAPPY, PetState.WALK_LEFT, PetState.WALK_RIGHT}

    def can_transition(self, target: PetState) -> bool:
        return target in self.TRANSITIONS.get(self.current, set())

    def request_transition(self, target: PetState, reason: str = "", *, force: bool = False) -> bool:
        if target == self.current:
            return True
        if not force and not self.can_transition(target):
            return False
        if self.is_stable and target not in {PetState.DRAGGING}:
            self.previous_stable = self.current
        elif target in {PetState.SIT, PetState.SLEEP, PetState.HAPPY, PetState.ANGRY, PetState.IDLE, PetState.WALK_LEFT, PetState.WALK_RIGHT}:
            self.previous_stable = target
        transition = Transition(self.current, target, reason)
        self.current = target
        self.history.append(transition)
        return True

    def recovery_state(self) -> PetState:
        return self.previous_stable if self.previous_stable != PetState.DRAGGING else PetState.IDLE
