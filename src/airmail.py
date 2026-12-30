"""A small, local time-attack game. No global input or background timer."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from .artwork import artwork_path
from .effects import sparkle

WIDTH, HEIGHT = 900, 440
RIDER = 143
DURATION = 40
UP = (Qt.Key_Up, Qt.Key_W)
DOWN = (Qt.Key_Down, Qt.Key_S)


@dataclass
class Delivery:
    x: float
    y: float
    points: int


class Flight:
    """A score can only be settled once, on crossing the final time step."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.elapsed = self.velocity = 0.0
        self.remainder = 0.0
        self.y = self.target = HEIGHT / 2
        self.score = 0
        self.combo = 0
        self.wave = 0
        self.next_wave = 0.25
        self.items = []
        self.sparks = []
        self.state = "ready"

    def launch(self):
        if self.state in ("ready", "paused"):
            self.state = "running"

    def pause(self):
        if self.state == "running":
            self.state = "paused"

    def spawn(self):
        self.wave += 1
        y = self.rng.uniform(80, HEIGHT - 80)
        points = 3 if self.wave % 5 == 0 else 1
        self.items.append(Delivery(WIDTH + 25, y, points))
        if self.wave % 3 != 1:
            # Offset storms from the matching mail so a safe route always exists.
            offset = self.rng.uniform(110, 135)
            self.items.append(Delivery(WIDTH + 30, y + (offset if y < HEIGHT / 2 else -offset), -2))
        self.next_wave += 1.04 - 0.36 * (self.elapsed / DURATION)

    def advance(self, dt, direction=0):
        if self.state != "running" or dt <= 0:
            return False
        # Carry the fractional update into the next render frame. Collisions
        # and acceleration use the same integration step on all monitors.
        self.remainder += min(dt, DURATION - self.elapsed)
        while self.remainder >= 0.01 - 1e-9 and self.elapsed < DURATION - 1e-8:
            self._advance(0.01, direction)
            self.remainder -= 0.01
        if self.elapsed < DURATION and self.elapsed + self.remainder >= DURATION - 1e-9:
            self._advance(DURATION - self.elapsed, direction)
            self.remainder = 0.0
        if self.elapsed >= DURATION - 1e-8:
            self.elapsed = DURATION
            self.state = "finished"
            return True
        return False

    def _advance(self, dt, direction):
        self.elapsed += dt
        if direction:
            self.target += direction * 430 * dt
        self.target = min(HEIGHT - 59, max(59, self.target))
        # Damped steering keeps the rider controllable at low refresh rates.
        self.velocity += (200 * (self.target - self.y) - 26 * self.velocity) * dt
        self.velocity = min(590, max(-590, self.velocity))
        self.y = min(HEIGHT - 57, max(57, self.y + self.velocity * dt))
        speed = 255 + 125 * self.elapsed / DURATION
        if self.elapsed >= self.next_wave and self.elapsed + (WIDTH + 25 - RIDER) / speed < DURATION:
            self.spawn()
        keep = []
        for item in self.items:
            item.x -= speed * dt
            if ((item.x - RIDER) / 51) ** 2 + ((item.y - self.y) / 41) ** 2 < 1:
                self.combo = self.combo + 1 if item.points > 0 else 0
                points = item.points + (1 if self.combo and self.combo % 5 == 0 else 0)
                self.score = max(0, self.score + points)
                self.sparks.append((self.elapsed, item.y, points))
                continue
            if item.x > -36:
                keep.append(item)
            elif item.points > 0:
                self.combo = 0
        self.items = keep
        self.sparks = [s for s in self.sparks if self.elapsed - s[0] < 0.65]


def glow(p, radius, color):
    g = QRadialGradient(0, 0, radius)
    g.setColorAt(0, color)
    g.setColorAt(1, Qt.transparent)
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawEllipse(QPointF(), radius, radius)


def letter(p, points):
    if points < 0:
        glow(p, 38, QColor("#e68198"))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#6d548f"))
        for x, y, r in ((-13, 2, 12), (0, -5, 16), (15, 0, 11)):
            p.drawEllipse(QPointF(x, y), r, r)
        bolt = QPainterPath(QPointF(-1, -13))
        for x, y in ((-11, 5), (-1, 4), (-4, 20), (12, -3), (3, -2), (7, -13)):
            bolt.lineTo(x, y)
        bolt.closeSubpath()
        p.fillPath(bolt, QColor("#fff062"))
        return
    gold = points == 3
    glow(p, 42, QColor("#ffe498" if gold else "#c5a0ff"))
    p.setPen(QPen(QColor("#895631" if gold else "#8464ad"), 1.5))
    p.setBrush(QColor("#ffd568" if gold else "#fffcfa"))
    p.drawRoundedRect(QRectF(-20, -14, 40, 28), 4, 4)
    p.drawLine(-19, -11, 0, 2)
    p.drawLine(19, -11, 0, 2)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#a7484a" if gold else "#df7496"))
    p.drawEllipse(QPointF(0, 2), 5, 5)
    if gold:
        sparkle(p, 17, -13, 12, QColor("#fff1aa"))
        sparkle(p, 17, -13, 7, QColor("#ffffff"))


def words(p, rect, text, size, color, weight=QFont.DemiBold, align=Qt.AlignCenter):
    font = QFont("Microsoft YaHei UI")
    font.setWeight(weight)
    font.setPixelSize(size)
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QRectF(*rect), align, text)


class CourierField(QWidget):
    changed = Signal()
    finished = Signal(int)

    def __init__(self, companion):
        super().__init__()
        self.c = companion
        self.sky = QPixmap(artwork_path(companion.pet.root / "assets/scenes/sky.png"))
        self._sky_cache = None
        self._sky_key = None
        self.rider = companion.special_frame("right")
        self._scaled_rider = None
        self.setMinimumSize(430, 303)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("星河邮差。空格起飞或暂停。上下方向键调整飞行高度。")
        self.keys = set()
        self.clock = QTimer(self)
        self.clock.setTimerType(Qt.PreciseTimer)
        self.clock.timeout.connect(self.frame)
        self.run = Flight()
        self.last = 0.0

    def reset(self):
        self.clock.stop()
        self.keys.clear()
        self.run = Flight()
        self.changed.emit()
        self.update()

    def toggle(self):
        if self.run.state == "running":
            self.pause()
            return
        if self.run.state == "finished":
            self.reset()
        self.run.launch()
        self.last = time.monotonic()
        self.clock.start(33 if self.c.data.options["economy"] else 16)
        self.setFocus(Qt.OtherFocusReason)
        self.changed.emit()
        self.update()

    def pause(self):
        self.clock.stop()
        self.keys.clear()
        self.run.pause()
        self.changed.emit()
        self.update()

    def frame(self):
        now = time.monotonic()
        dt = min(0.10, max(0, now - self.last))
        self.last = now
        direction = int(any(k in self.keys for k in DOWN)) - int(any(k in self.keys for k in UP))
        if self.run.advance(dt, direction):
            self.clock.stop()
            self.keys.clear()
            self.finished.emit(self.run.score)
            self.changed.emit()
        self.update()

    def hideEvent(self, event):
        self.pause()
        super().hideEvent(event)

    def focusOutEvent(self, event):
        self.keys.clear()
        super().focusOutEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self.run.state != "running":
            self.toggle()
        else:
            self.setFocus(Qt.MouseFocusReason)
            self.mouseMoveEvent(event)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.run.state == "running":
            self.run.target = event.position().y() * HEIGHT / max(1, self.height())

    def keyPressEvent(self, event):
        if event.key() in UP + DOWN:
            self.keys.add(event.key())
        elif event.key() == Qt.Key_Space:
            if not event.isAutoRepeat():
                self.toggle()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def keyReleaseEvent(self, event):
        if event.key() in UP + DOWN and not event.isAutoRepeat():
            self.keys.discard(event.key())
        else:
            super().keyReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
            rect = QRectF(self.rect())
            clip = QPainterPath()
            clip.addRoundedRect(rect, 16, 16)
            # Scaling and clipping the large panorama is only needed on resize
            # or when the panel moves to a screen with a different DPI.
            dpr = self.devicePixelRatioF()
            key = self.width(), self.height(), dpr
            if self._sky_key != key:
                background = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
                background.setDevicePixelRatio(dpr)
                background.fill(Qt.transparent)
                bg = QPainter(background)
                try:
                    bg.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                    bg.setClipPath(clip)
                    bg.fillRect(rect, QColor("#2e285e"))
                    if not self.sky.isNull():
                        scale = max(rect.width() / self.sky.width(), rect.height() / self.sky.height())
                        w, h = rect.width() / scale, rect.height() / scale
                        bg.drawPixmap(
                            rect, self.sky, QRectF((self.sky.width() - w) / 2, (self.sky.height() - h) / 2, w, h)
                        )
                    bg.fillRect(rect, QColor(25, 12, 65, 36))
                finally:
                    bg.end()
                self._sky_cache, self._sky_key = background, key
            p.drawPixmap(0, 0, self._sky_cache)
            p.setClipPath(clip)
            self.draw_scene(p)
        finally:
            p.end()

    def draw_scene(self, p):
        flight = self.run
        t = flight.elapsed
        sx, sy = self.width() / WIDTH, self.height() / HEIGHT
        scale = min(sx, sy)
        fx = self.c.data.options["effects"]
        if fx:
            p.save()
            for i in range(24):
                x = ((i * 113 - t * (8 + i % 5 * 12)) % WIDTH) * sx
                y = ((i * 79 + 60) % HEIGHT) * sy
                p.setOpacity(0.45 + 0.3 * math.sin(t * 1.5 + i * 27))
                sparkle(p, x, y, (2 + i % 5) * scale, QColor("#fff3c1"))
            p.restore()
        for item in flight.items:
            p.save()
            p.translate(sx * item.x, sy * item.y)
            p.scale(scale, scale)
            if fx:
                p.rotate(7 * math.sin(item.x / 65))
            letter(p, item.points)
            p.restore()

        p.save()
        idle = flight.state == "ready"
        p.translate(sx * (185 if idle else RIDER), sy * flight.y)
        p.scale(scale, scale)
        if fx and not idle:
            for i in range(9):
                u = (t * 1.75 + i / 9) % 1
                p.setOpacity(1 - u)
                sparkle(p, -32 - 85 * u, 15 + 10 * math.sin(i + u * 3), 4 + 7 * u, QColor("#ffe8ac"))
            p.setOpacity(1)
        size = 237 if idle else 112
        pixels = max(1, round(size * scale * self.devicePixelRatioF()))
        if self._scaled_rider is None or self._scaled_rider.width() != pixels:
            self._scaled_rider = self.rider.scaledToWidth(pixels, Qt.SmoothTransformation)
        p.drawPixmap(
            QRectF(-size / 2, -size / 2, size, size), self._scaled_rider, QRectF(self._scaled_rider.rect())
        )
        p.restore()

        for stamp, y, value in flight.sparks:
            elapsed = (t - stamp) / 0.65
            p.save()
            p.setOpacity(1 - elapsed**2)
            words(
                p,
                (sx * (RIDER + 65), sy * (y - 15 - 48 * elapsed), 60, 30),
                f"{value:+}",
                21,
                "#ffef9e" if value > 0 else "#ffc4c0",
            )
            p.restore()

        if not idle:
            for x, width, text in (
                (15, 92, f"剩余 {math.ceil(DURATION - t):02d} 秒"),
                (self.width() - 112, 97, f"{flight.score} 分"),
            ):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(28, 21, 62, 190))
                p.drawRoundedRect(QRectF(x, 14, width, 32), 16, 16)
                words(p, (x, 14, width, 32), text, 15, "#fff7df")
            if flight.combo >= 2:
                words(p, (0, 14, self.width(), 32), f"连续接信  × {flight.combo}", 15, "#fff1af")

        if flight.state != "running":
            title, hint = {
                "ready": ("星河邮差", "接住星空中的来信，避开雷云"),
                "paused": ("中途休息", "按空格或点这里继续"),
                "finished": (f"抵达驿站   ·   {flight.score} 分", "点击开始下一趟旅程"),
            }[flight.state]
            p.setBrush(QColor(32, 21, 66, 199))
            p.setPen(QPen(QColor(223, 205, 255, 110), 1))
            w = min(350, self.width() * 0.59)
            left = self.width() * 0.64 - w / 2
            top = self.height() / 2 - 78
            p.drawRoundedRect(QRectF(left, top, w, 156), 18, 18)
            words(p, (left, top + 15, w, 49), title, 24, "#fff8e7")
            words(p, (left, top + 63, w, 36), hint, 14, "#e5dffc", QFont.Normal)
            caption = {"ready": "点这里出发", "paused": "继续飞行", "finished": "再飞一次"}[flight.state]
            words(p, (left, top + 99, w, 40), caption, 16, "#ffdf98")
