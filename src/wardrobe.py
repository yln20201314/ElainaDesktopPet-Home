"""Hat pin overlay. Anchor to the pink hat band, never modify the source art."""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QLabel

from .artwork import artwork_path
from .journal import CHARMS


def band_position(frame):
    # The hat band is the topmost bright pink seam in each column. Search
    # only the crown, excluding the face, sparks and the sides of the brim.
    small = frame.toImage().scaled(80, 80, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    raw = bytes(small.convertToFormat(QImage.Format_RGBA8888).constBits())
    points = []
    for x in range(24, 56):
        for y in range(1, 22):
            start = 4 * (80 * y + x)
            r, g, b, a = raw[start : start + 4]
            if a > 180 and r > 190 and b > 150 and 12 < r - g < 95 and b - g > 9:
                points.append((x, y))
                break
    if len(points) < 7:
        return 0.43, 0.135
    left = points[len(points) // 3]
    right = points[2 * len(points) // 3]
    x, y = left if left[1] <= right[1] else right
    return (x + 0.5) / 80, max(0.09, (y + 3) / 80)


class Wardrobe(QLabel):
    def __init__(self, pet):
        super().__init__(pet)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAlignment(Qt.AlignCenter)
        self.path = pet.root / "assets/scenes/charms.png"
        self._pieces = {}
        self._anchors = OrderedDict()
        self._current = None
        self.hide()

    def piece(self, name):
        if name not in self._pieces:
            reader = QImageReader(artwork_path(self.path))
            reader.setScaledSize(reader.size().scaled(900, 300, Qt.KeepAspectRatio))
            sheet = QPixmap.fromImage(reader.read())
            w = sheet.width() // 3
            for i, k in enumerate(tuple(CHARMS)[1:]):
                self._pieces[k] = sheet.copy(i * w, 0, w, sheet.height())
        return self._pieces[name]

    def fit(self, name, frame):
        if name == "plain" or frame.isNull():
            self.hide()
            return
        key = frame.cacheKey()
        if key not in self._anchors:
            self._anchors[key] = band_position(frame)
            if len(self._anchors) > 128:
                self._anchors.popitem(last=False)
        x, y = self._anchors[key]
        side = round(self.parentWidget().width() * 0.19)
        dpr = self.devicePixelRatioF()
        if self._current != (name, side, dpr):
            self._current = (name, side, dpr)
            pixels = round(side * dpr)
            picture = self.piece(name).scaled(pixels, pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            picture.setDevicePixelRatio(dpr)
            self.setPixmap(picture)
            self.resize(side, side)
        self.move(
            round(x * self.parentWidget().width() - side / 2),
            max(0, round(y * self.parentWidget().height() - side / 2)),
        )
        self.show()
