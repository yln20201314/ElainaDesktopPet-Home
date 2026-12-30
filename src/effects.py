"""An independent, input-transparent layer over the existing frame renderer."""

from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from .journal import AURAS


def sparkle(p, x, y, radius, color):
    path = QPainterPath()
    path.moveTo(x, y - radius)
    for sx, sy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        path.quadTo(x, y, x + radius * sx, y + radius * sy)
    p.fillPath(path, color)


def page_turn(p, u):
    """Draw a thin paper leaf rotating on the spine of the reading sprite."""
    p.save()
    u = (1 - cos(pi * u)) / 2
    lift = sin(pi * u)
    x = 166 + (58 if u < 0.5 else 52) * cos(pi * u)
    y = 231 - 8 * u - 34 * lift
    curl = 12 * sin(2 * pi * u)
    sheet = QPainterPath(QPointF(166, 249))
    sheet.cubicTo(167 + curl, 237 - 24 * lift, x + curl, y - 5, x, y)
    sheet.lineTo(x + lift * 6, y + 6 + lift * 6)
    sheet.cubicTo(x + curl, y + 1 + lift * 8, 169 + curl, 244 - 12 * lift, 166, 249)
    highlight = QLinearGradient(163, 249, x, y)
    highlight.setColorAt(0, QColor("#b57f60"))
    highlight.setColorAt(0.42, QColor("#ffe8c9"))
    highlight.setColorAt(0.85, QColor("#fffbea"))
    highlight.setColorAt(1, QColor("#f0c899"))
    p.setOpacity(min(1, lift * 4))
    p.setPen(QPen(QColor("#ae7356"), 0.85))
    p.setBrush(highlight)
    p.drawPath(sheet)
    p.restore()


def tea_steam(p, t):
    p.save()
    for i in range(3):
        phase = (t * 0.8 + 0.33 * i) % 1
        x = 185 + 12 * i + 3 * sin(t * 5 + i)
        y = 174 - 34 * phase
        steam = QPainterPath(QPointF(x, y))
        steam.cubicTo(x - 8, y - 7, x + 7, y - 11, x, y - 20)
        p.setPen(QPen(QColor(255, 253, 244, round(172 * sin(pi * phase))), 3, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(steam)
    p.restore()


class Effects(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.t = self.remaining = 0.0
        self.kind = "star"
        self.aura = "none"
        self.pose = None
        self.pose_time = 0.0
        self.turn = None
        self.origin = (0.32, 0.35)
        self.hide()

    def burst(self, kind="star", origin=(0.32, 0.35)):
        self.kind, self.remaining, self.origin = kind, 1.45, origin

    def tick(self, elapsed, options, aura, flying=False, pose=None):
        if not options["effects"]:
            self.remaining = 0
            aura = "none"
            pose = None
        self.pose_time = self.pose_time + elapsed if self.pose == pose else 0.0
        self.pose = pose
        phase = (self.pose_time - 3) % 12
        self.turn = phase / 1.15 if pose == "read" and phase < 1.15 else None
        self.aura = aura
        self.t += elapsed
        self.remaining = max(0, self.remaining - elapsed)
        self.flying = flying and options["effects"]
        active = self.remaining > 0 or aura != "none" or self.flying or self.turn is not None or self.pose == "tea"
        if active:
            self.setGeometry(self.parentWidget().rect())
            if self.isHidden():
                self.show()
                self.raise_()
            self.update()
        elif not self.isHidden():
            self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / 400, self.height() / 400)
        p.setPen(Qt.NoPen)
        if self.turn is not None:
            page_turn(p, self.turn)
        elif self.pose == "tea":
            tea_steam(p, self.pose_time)
        if self.aura != "none":
            color = QColor(AURAS[self.aura][2])
            for i in range(16):
                part = (self.t * (0.12 + i % 4 * 0.015) + i * 0.618) % 1
                x = 34 + i % 5 * 21 + 15 * sin(part * 6.28 + i * 7)
                if i % 2:
                    x = 400 - x
                y = 15 + 370 * part
                p.save()
                p.setOpacity(sin(pi * part))
                p.translate(x, y if self.aura in ("petals", "snow") else 400 - y)
                r = 4 + i % 5
                p.rotate(self.t * 42 + i * 63)
                if self.aura == "petals":
                    p.setBrush(color)
                    p.drawEllipse(QRectF(-r, -r * 0.48, r * 2, r * 0.96))
                    p.setBrush(QColor("#fff0f7"))
                    p.drawEllipse(QRectF(-r, -1, r, 2))
                elif self.aura == "snow":
                    p.setPen(QPen(color, 1.8))
                    for _ in range(3):
                        p.drawLine(0, -r, 0, r)
                        p.rotate(60)
                elif self.aura == "fireflies":
                    glow = QRadialGradient(0, 0, r * 2)
                    glow.setColorAt(0, QColor("#ffffea"))
                    glow.setColorAt(0.22, color)
                    glow.setColorAt(1, Qt.transparent)
                    p.setBrush(glow)
                    p.drawEllipse(QPointF(), r * 2, r * 2)
                else:
                    sparkle(p, 0, 0, r * 1.6, color)
                p.restore()
        if self.flying or (self.remaining and self.kind == "magic"):
            p.save()
            p.setOpacity(0.85 if self.flying else min(1, self.remaining * 3))
            p.translate(200, 365)
            p.scale(1, 0.19)
            p.rotate(self.t * 70)
            p.setPen(QPen(QColor("#fff0ad"), 4))
            for r in (142, 161):
                p.drawEllipse(QPointF(), r, r)
            for _ in range(8):
                p.rotate(45)
                p.drawLine(0, -142, 100, 100)
                sparkle(p, 0, -151, 12, QColor("#f69cff"))
            p.restore()
        if self.remaining:
            f = 1 - self.remaining / 1.45
            p.setOpacity(min(1, (1 - f) * 2))
            for i in range(14):
                a = i * 2.4
                d = (28 + i % 6 * 26) * (1 - (1 - f) ** 3)
                x = self.origin[0] * 400 + cos(a) * d
                y = self.origin[1] * 400 + sin(a) * d - f * 85
                r = (6 + i % 4 * 3) * (1 - 0.65 * f)
                if self.kind == "heart" and i % 2:
                    heart = QPainterPath(QPointF(x, y))
                    heart.cubicTo(x - r * 2, y - r * 1.2, x - r * 0.4, y - r * 2.1, x, y - r)
                    heart.cubicTo(x + r * 0.4, y - r * 2.1, x + r * 2, y - r * 1.2, x, y)
                    p.fillPath(heart, QColor("#ff7ba8"))
                else:
                    sparkle(p, x, y, r * 1.5, QColor("#9765cc"))
                    sparkle(p, x, y, r, QColor("#fff3a8" if i % 2 else "#ffffff"))
        p.end()
