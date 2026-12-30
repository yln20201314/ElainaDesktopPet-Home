from PySide6.QtCore import QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QPushButton, QSizePolicy


class MemoryCard(QPushButton):
    """A keyboard accessible card, with one reversible flip per state change."""

    def __init__(self, backing):
        super().__init__()
        self.backing = backing
        self.face = None
        self.turn = 0.0
        self.target = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.setMinimumSize(82, 110)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.transition = QVariantAnimation(self)
        self.transition.setDuration(165)
        self.transition.valueChanged.connect(self._step)

    def _step(self, progress):
        self.turn = progress
        self.update()

    def display(self, face, up, matched, animated):
        self.setEnabled(not matched)
        target = float(up)
        if self.face is not face or not animated:
            self.transition.stop()
            self.face = face
            self._step(target)
        elif self.target != target:
            start = self.turn
            self.transition.stop()
            self.transition.setStartValue(start)
            self.transition.setEndValue(target)
            if start != target:
                self.transition.start()
            else:
                self._step(target)
        self.target = target
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        p.translate(w / 2, h / 2)
        p.scale(max(0.04, abs(2 * self.turn - 1)), 1)
        rect = QRectF(-w / 2 + 2, -h / 2 + 2, w - 4, h - 4)
        path = QPainterPath()
        path.addRoundedRect(rect, 13, 13)
        p.setClipPath(path)
        if self.turn < 0.5:
            scale = max(w / self.backing.width(), h / self.backing.height()) if not self.backing.isNull() else 1
            sw, sh = w / scale, h / scale
            src = QRectF((self.backing.width() - sw) / 2, (self.backing.height() - sh) / 2, sw, sh)
            p.fillRect(rect, QColor("#201343"))
            p.drawPixmap(rect, self.backing, src)
            if self.underMouse():
                p.fillRect(rect, QColor(225, 205, 255, 34))
        elif self.face:
            p.fillRect(rect, QColor("#fff2db" if self.isEnabled() else "#e3f6ef"))
            size = min(w, h) - 12
            p.drawPixmap(QRectF(-size / 2, -size / 2, size, size), self.face, QRectF(self.face.rect()))
        p.setClipping(False)
        edge = (
            "#78c9ae" if not self.isEnabled() else "#ffc46a" if self.underMouse() or self.hasFocus() else "#d3bfdf"
        )
        p.setPen(QPen(QColor(edge), 3 if self.hasFocus() else 1.5))
        p.drawPath(path)
        p.end()
