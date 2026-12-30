"""Direct desktop gestures and the optional, non-interactive timer readout."""

from __future__ import annotations

from random import Random

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen
from PySide6.QtWidgets import QLabel, QWidget


class DialogueDeck:
    """Draw each local line once per round, independently of the pet's behaviour RNG."""

    def __init__(self, config):
        groups = config.get("bubbles") if isinstance(config, dict) else None
        self._pools = {}
        self._remaining = {}
        self._previous = {}
        self._rng = Random()
        if isinstance(groups, dict):
            for key, lines in groups.items():
                if isinstance(lines, list):
                    clean = (line.strip() for line in lines if isinstance(line, str) and line.strip())
                    self._pools[key] = tuple(dict.fromkeys(clean))

    def draw(self, category, fallback=""):
        pool = self._pools.get(category)
        if not pool:
            return fallback
        stack = self._remaining.setdefault(category, [])
        if not stack:
            stack.extend(pool)
            self._rng.shuffle(stack)
            if len(stack) > 1 and stack[-1] == self._previous.get(category):
                stack[0], stack[-1] = stack[-1], stack[0]
        line = stack.pop()
        self._previous[category] = line
        return line


class SpeechBubble(QLabel):
    """Non-activating desktop text with a backing painted on the translucent window."""

    def __init__(self, pet):
        super().__init__(pet, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if pet.testAttribute(Qt.WA_DontShowOnScreen):
            self.setAttribute(Qt.WA_DontShowOnScreen)
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setContentsMargins(15, 10, 15, 10)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(14)
        self.setFont(font)
        palette = self.palette()
        palette.setColor(QPalette.WindowText, QColor("#fffaf8"))
        self.setPalette(palette)

    def fit_text(self):
        # Before the first show(), deferred Qt styling can change the metrics.
        self.ensurePolished()
        metrics = self.fontMetrics()
        margins = self.contentsMargins()
        line_width = max(map(metrics.horizontalAdvance, self.text().split("\n")))
        width = min(332, max(105, line_width + margins.left() + margins.right() + 6))
        # Do not fix the height. Qt includes a previous minimum height in
        # heightForWidth(), which would grow the bubble on each reuse.
        self.setFixedWidth(width)
        self.resize(width, max(42, self.heightForWidth(width) + 4))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#d6c5ff"), 1))
        painter.setBrush(QColor(46, 37, 73, 240))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        painter.end()
        super().paintEvent(event)


class HeadStroke:
    """Recognize an intentional side-to-side stroke over the top of the sprite.

    Coordinates come from this widget's unpressed mouse events. A pass through
    the window or a stationary pointer never qualifies. No global mouse hook.
    """

    def __init__(self):
        self.until = 0.0
        self.reset()

    def reset(self):
        self.last = None
        self.direction = 0
        self.sweeps = 0
        self.since = self.previous = 0.0

    @staticmethod
    def on_hat(x, y):
        return 0.16 <= x <= 0.84 and 0.06 <= y <= 0.42

    def move(self, x, y, now):
        if now < self.until or not self.on_hat(x, y):
            self.reset()
            return False
        if self.last is None or now - self.previous > 0.45 or now - self.since > 2.1:
            self.reset()
            self.last = x
            self.previous = self.since = now
            return False
        self.previous = now
        delta = x - self.last
        if self.direction * delta > 0:
            self.last = x
        elif abs(delta) >= 0.14:
            self.direction = 1 if delta > 0 else -1
            self.last = x
            self.sweeps += 1
        if self.sweeps >= 3 and now - self.since >= 0.18:
            self.reset()
            self.until = now + 4.5
            return True
        return False


class TimerBadge(QWidget):
    """Small timer in a corner of the sprite. Never owns focus or input."""

    def __init__(self, pet):
        super().__init__(pet)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFixedSize(87, 30)
        self.move(3, 3)
        self.status = None
        self.hide()

    def sync(self, data, focus_timer):
        timer = data.timer
        if not timer or not data.options["counter"]:
            self.hide()
            self.status = None
            return
        left = timer["paused"] or focus_timer.remaining_seconds()
        minutes, seconds = divmod(left, 60)
        status = (
            f"{minutes:02d}:{seconds:02d}",
            bool(timer["paused"]),
            min(1.0, left / timer["seconds"]),
            timer["label"],
        )
        if status != self.status:
            self.status = status
            self.setAccessibleName(status[3] + ("已暂停 " if status[1] else "剩余 ") + status[0])
            self.setFixedWidth(95 if minutes >= 100 else 87)
            self.show()
            self.raise_()
            self.update()

    def paintEvent(self, event):
        if not self.status:
            return
        text, paused, remaining, label = self.status
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setPen(QPen(QColor(245, 226, 255, 200), 1))
        p.setBrush(QColor(42, 32, 69, 226))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, 29), 14.5, 14.5)
        ring = QRectF(10, 8, 14, 14)
        p.setPen(QPen(QColor(252, 240, 255, 55), 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(ring)
        accent = QColor("#ffe2ae" if label == "专注" else "#adf7dd")
        p.setPen(QPen(accent, 2, Qt.SolidLine, Qt.RoundCap))
        if paused:
            p.drawLine(15, 12, 15, 18)
            p.drawLine(19, 12, 19, 18)
        else:
            p.drawArc(ring, 90 * 16, -round(remaining * 360 * 16))
        font = QFont("Consolas")
        font.setPixelSize(16)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#fffcfa"))
        p.drawText(QRectF(27, 0, self.width() - 34, 30), Qt.AlignCenter, text)
        p.end()
