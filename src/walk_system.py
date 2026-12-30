from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
import random
from pathlib import Path

from .artwork import artwork_exists


class WalkDirection(str, Enum):
    LEFT = "LEFT"
    RIGHT = "RIGHT"

    @property
    def key(self): return self.value.lower()
    @property
    def sign(self): return -1 if self is WalkDirection.LEFT else 1


class WalkPhase(str, Enum):
    RIGHT_FOOT_FORWARD = "RIGHT_FOOT_FORWARD"
    LEFT_FOOT_FORWARD = "LEFT_FOOT_FORWARD"

    def opposite(self):
        return WalkPhase.LEFT_FOOT_FORWARD if self is WalkPhase.RIGHT_FOOT_FORWARD else WalkPhase.RIGHT_FOOT_FORWARD

    @property
    def key(self): return self.value.lower()


@dataclass(frozen=True)
class WalkFrame:
    phase: WalkPhase
    variant: str


@dataclass
class WalkSession:
    direction: WalkDirection
    target_steps: int
    next_phase: WalkPhase = WalkPhase.RIGHT_FOOT_FORWARD
    completed_steps: int = 0
    last_phase: WalkPhase | None = None
    last_variant: str | None = None
    start_time: float = 0.0
    distance_walked: float = 0.0
    stop_reason: str | None = None
    current_variant: str | None = None

    @property
    def active(self): return self.stop_reason is None and self.completed_steps < self.target_steps
    def record_step(self, frame: WalkFrame):
        self.last_phase = frame.phase
        self.last_variant = frame.variant
        self.current_variant = frame.variant
        self.completed_steps += 1
        self.next_phase = frame.phase.opposite()
        if self.completed_steps >= self.target_steps:
            self.stop_reason = "TARGET_STEPS_COMPLETE"
    def add_distance(self, pixels: float): self.distance_walked += abs(pixels)
    def stop(self, reason: str): self.stop_reason = reason


class WalkFrameBag:
    def __init__(self, frames, *, rng=None, mode="shuffle_bag"):
        self.frames = list(dict.fromkeys(frames))
        self.rng = rng or random.Random()
        self.mode = mode
        self._bag = []
        self._index = 0
        self.last_frame = None
    def _refill(self):
        self._bag=list(self.frames); self.rng.shuffle(self._bag)
        if len(self._bag)>1 and self.last_frame is not None and self._bag[0]==self.last_frame:
            idx=next((i for i,v in enumerate(self._bag) if v != self.last_frame),None)
            if idx is not None: self._bag[0],self._bag[idx]=self._bag[idx],self._bag[0]
    def next(self):
        if not self.frames: raise LookupError("empty WalkFrameBag")
        if self.mode == "ordered_cycle":
            value = self.frames[self._index]
            self._index = (self._index + 1) % len(self.frames)
            self.last_frame = value
            return value
        if not self._bag: self._refill()
        value=self._bag.pop(0); self.last_frame=value; return value
    def reset(self): self._bag=[]; self._index=0; self.last_frame=None


class WalkAssetMap:
    def __init__(self, data: dict):
        self.data=data
        self.bags={}
        for direction in ("left","right"):
            section = self.data.get("walk", {}).get(direction, {})
            self.bags[direction]=WalkFrameBag(
                self.walk_pool(WalkDirection.LEFT if direction=="left" else WalkDirection.RIGHT),
                mode=section.get("mode", "shuffle_bag"),
            )
    @classmethod
    def load(cls,path:Path): return cls(json.loads(path.read_text(encoding='utf-8')))
    def resolve_missing_frames(self, asset_root: Path):
        """Use the existing numbered frames when a configured sequence is stale."""
        import logging
        for category, names in (("walk", ("left", "right")), ("turn", ("left_to_right", "right_to_left"))):
            for name in names:
                section = self.data.get(category, {}).get(name, {})
                configured = (self.walk_pool(WalkDirection.LEFT if name == "left" else WalkDirection.RIGHT)
                              if category == "walk" else list(section.get("frames", [])))
                if configured and all(artwork_exists(asset_root / frame) for frame in configured):
                    continue
                directory = asset_root / "walk" / name if category == "walk" else asset_root / "walk" / "turn" / name
                fallback = sorted((p for p in directory.glob("*.png") if p.stem.isdecimal()), key=lambda p: int(p.stem))
                paths = [p.relative_to(asset_root).as_posix() for p in fallback]
                if not paths:
                    paths = [p for p in configured if artwork_exists(asset_root / p)]
                logging.warning("Walk assets for %s/%s are incomplete; using %d available frames", category, name, len(paths))
                if category == "walk":
                    self.data.setdefault(category, {}).setdefault(name, {})["variants"] = paths
                else:
                    self.data.setdefault(category, {}).setdefault(name, {})["frames"] = paths
        for direction in WalkDirection:
            section = self.data.get("walk", {}).get(direction.key, {})
            self.bags[direction.key] = WalkFrameBag(
                self.walk_pool(direction), mode=section.get("mode", "shuffle_bag")
            )
    def walk_pool(self,direction:WalkDirection):
        raw=self.data.get('walk',{}).get(direction.key,{})
        if 'variants' in raw: return list(raw['variants'])
        result=[]
        for group in raw.values():
            if isinstance(group,dict): result.extend(group.get('variants',[]))
        return list(dict.fromkeys(result))
    def next_walk(self,direction:WalkDirection): return self.bags[direction.key].next()
    def variants(self,direction:WalkDirection,phase:WalkPhase):
        # Compatibility for older tests; normal Walk now uses direction-only pools.
        return self.walk_pool(direction)
    def turn_frames(self,name:str): return list(self.data.get('turn',{}).get(name,{}).get('frames',[]))
    def turn_fps(self,name:str):
        turn = self.data.get('turn',{}).get(name,{})
        if turn.get('frame_duration_ms'):
            return 1000.0 / float(turn['frame_duration_ms'])
        return float(turn.get('fps', 8))


class WalkDirector:
    def __init__(self, assets: WalkAssetMap, *, rng=None):
        self.assets=assets; self.rng=rng or random.Random()
        for bag in self.assets.bags.values(): bag.rng=self.rng
    def choose(self,session:WalkSession,forced_phase:WalkPhase|None=None)->WalkFrame:
        variant=self.assets.next_walk(session.direction)
        phase=forced_phase or session.next_phase
        return WalkFrame(phase,variant)
    def new_session(self,direction:WalkDirection,min_steps:int,max_steps:int,now:float=0.0,target_steps:int|None=None):
        target=target_steps if target_steps is not None else self.rng.randint(min_steps,max_steps)
        return WalkSession(direction=direction,target_steps=target,start_time=now)

def turn_name_for(direction:WalkDirection)->str:
    return 'left_to_right' if direction is WalkDirection.LEFT else 'right_to_left'
