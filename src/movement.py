from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MovementController:
    direction: int = 1
    speed: float = 0.0
    target_speed: float = 0.0
    acceleration: float = 420.0
    deceleration: float = 700.0
    max_speed: float = 42.0
    edge_margin: int = 8
    _remainder: float = 0.0

    def start(self, direction: int):
        self.direction = 1 if direction >= 0 else -1
        self.target_speed = self.max_speed

    def stop(self):
        self.target_speed = 0.0
        self.speed = 0.0
        self._remainder = 0.0

    def tick(self, elapsed_ms: int, x: int, min_x: int, max_x: int):
        dt = max(0, elapsed_ms) / 1000.0
        rate = self.acceleration if self.target_speed > self.speed else self.deceleration
        delta = rate * dt
        if self.speed < self.target_speed: self.speed = min(self.target_speed, self.speed + delta)
        else: self.speed = max(self.target_speed, self.speed - delta)
        displacement = self.direction * self.speed * dt + self._remainder
        whole_pixels = round(displacement)
        self._remainder = displacement - whole_pixels
        new_x = x + whole_pixels
        at_edge = (new_x <= min_x and self.direction < 0) or (new_x >= max_x and self.direction > 0)
        if at_edge:
            new_x = max(min_x, min(max_x, new_x))
            self._remainder = 0.0
        return new_x, at_edge
