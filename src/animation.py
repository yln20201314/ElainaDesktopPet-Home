from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AnimationClip:
    name: str
    source: str
    sequence: tuple[int, ...]
    fps: float = 8.0
    frame_duration_ms: int | None = None
    loop: bool = False
    loop_start: int = 0
    loop_end: int | None = None
    ping_pong: bool = False
    hold_frame: int | None = None
    hold_duration: float = 0.0
    repeat_count: int | None = None
    anchor: tuple[float, float] = (0.5, 1.0)
    offset_x: int = 0
    offset_y: int = 0
    per_frame_offset: dict[int, tuple[int, int]] = field(default_factory=dict)
    priority: int = 0
    interruptible: bool = True
    reversible: bool = False
    next_state: str | None = None

    def __post_init__(self):
        if not self.sequence:
            raise ValueError(f"AnimationClip {self.name!r} needs at least one frame")
        if self.fps <= 0:
            raise ValueError("fps must be positive")
        if self.frame_duration_ms is not None and self.frame_duration_ms <= 0:
            raise ValueError("frame_duration_ms must be positive")
        if self.loop_end is not None and self.loop_end < self.loop_start:
            raise ValueError("loop_end must be >= loop_start")
        if self.repeat_count is not None and self.repeat_count < 1:
            raise ValueError("repeat_count must be >= 1")

    @property
    def duration_ms(self) -> int:
        if self.frame_duration_ms is not None:
            return self.frame_duration_ms
        return max(1, round(1000 / self.fps))

    def expanded_sequence(self) -> tuple[int, ...]:
        frames = list(self.sequence)
        if not self.ping_pong or len(frames) < 2:
            return tuple(frames)
        return tuple(frames + frames[-2:0:-1])


class AnimationPlayer:
    """Single authoritative animation clock. It emits frames through callbacks."""

    def __init__(self, clips: dict[str, AnimationClip]):
        self.clips = clips
        self.current: AnimationClip | None = None
        self.index = 0
        self.completed_loops = 0
        self.elapsed_ms = 0
        self.on_frame = None
        self.on_pixmap = None
        self.on_finished = None
        self._coalescing_frames = False
        self._pending_frame = None

    @property
    def current_frame(self) -> int | None:
        if not self.current:
            return None
        sequence = self.current.expanded_sequence()
        return sequence[min(self.index, len(sequence) - 1)]

    def play(self, name: str, *, restart: bool = True) -> None:
        clip = self.clips[name]
        if not restart and self.current and self.current.name == name:
            return
        self.current = clip
        self.index = 0
        self.completed_loops = 0
        self.elapsed_ms = 0
        self._emit_frame()

    def present_pixmap(self, pixmap, metadata=None) -> None:
        if self.on_pixmap:
            self.on_pixmap(pixmap, metadata)

    def stop(self) -> None:
        self.current = None
        self.index = 0
        self.elapsed_ms = 0

    def update(self, elapsed_ms: int, *, coalesce_frames: bool = False) -> bool:
        """Advance the timeline; optionally emit only the final frame for rendering.

        Completion callbacks still run at each clip boundary. Coalescing is for
        presentation callbacks that do not drive animation state themselves.
        """
        if not self.current:
            return False
        self.elapsed_ms += max(0, elapsed_ms)
        changed = False
        self._coalescing_frames = coalesce_frames
        self._pending_frame = None
        try:
            while self.current and self.elapsed_ms >= self.current.duration_ms:
                duration = self.current.duration_ms
                self.elapsed_ms -= duration
                changed = True
                sequence = self.current.expanded_sequence()
                if self.index + 1 < len(sequence):
                    self.index += 1
                    self._emit_frame()
                elif self.current.loop and (self.current.repeat_count is None or self.completed_loops + 1 < self.current.repeat_count):
                    self.completed_loops += 1
                    self.index = min(max(0, self.current.loop_start), len(sequence) - 1)
                    self._emit_frame()
                else:
                    finished = self.current
                    self.current = None
                    remaining_ms = self.elapsed_ms
                    if self.on_finished:
                        self.on_finished(finished)
                    if self.current:
                        self.elapsed_ms += remaining_ms
        finally:
            pending = self._pending_frame
            self._pending_frame = None
            self._coalescing_frames = False
            if pending is not None and self.on_frame:
                self.on_frame(*pending)
        return changed

    def _emit_frame(self):
        if self.on_frame and self.current:
            frame = (self.current, self.current_frame)
            if self._coalescing_frames:
                self._pending_frame = frame
            else:
                self.on_frame(*frame)
