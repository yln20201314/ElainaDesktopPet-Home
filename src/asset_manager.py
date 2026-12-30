from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImageReader, QPainter, QPixmap

from .artwork import artwork_exists, artwork_path
from .image_utils import alpha_bounds


class AssetManager:
    def __init__(self, root: Path, *, pixmap_cache_bytes: int = 96 * 1024 * 1024):
        self.root = root
        self.canvas_size = 1254
        self.elaina_root = root / "elaina"
        self._pixmap_cache = OrderedDict()
        self._pixmap_cache_bytes = max(0, pixmap_cache_bytes)
        self._pixmap_cache_size = 0
        self._initial_pixmap = None
        self._normalized_cache = OrderedDict()
        self._fitted_cache = OrderedDict()
        self._alpha_bbox_cache = OrderedDict()
        self.initial_path = self.elaina_root / "OpJdKkSK6sGeMRWhGHUysa.png"
        if not artwork_exists(self.initial_path):
            observed = self.elaina_root / "OpJdKkSK6sGeMRWhGHUysa.png.png"
            if artwork_exists(observed):
                self.initial_path = observed

    def prepare_display(self, pixels: float):
        """Cache at or above the visible resolution. Avoid 6 MiB per idle frame."""
        size = next((n for n in (384, 512, 640, 768, 960) if pixels <= n), 1254)
        if self.canvas_size == size:
            return False
        self.canvas_size = size
        self._initial_pixmap = None
        self._pixmap_cache.clear()
        self._pixmap_cache_size = 0
        self._normalized_cache.clear()
        self._alpha_bbox_cache.clear()
        self._fitted_cache.clear()
        return True

    def _decode(self, path: Path):
        reader = QImageReader(artwork_path(path))
        size = reader.size()
        if self.canvas_size < 1254 and max(size.width(), size.height()) > self.canvas_size:
            reader.setScaledSize(size.scaled(self.canvas_size, self.canvas_size, Qt.KeepAspectRatio))
        return QPixmap.fromImage(reader.read())

    def frame_path(self, source: str, frame: int) -> Path:
        return self.elaina_root / source / f"{frame:03d}.png"

    def pixmap_path(self, relative_path: str) -> QPixmap:
        return self._load_pixmap(self.elaina_root / relative_path)

    def pixmap(self, source: str, frame: int) -> QPixmap:
        return self._load_pixmap(self.frame_path(source, frame))

    def initial_pixmap(self) -> QPixmap:
        if self._initial_pixmap is None:
            self._initial_pixmap = self._decode(self.initial_path)
        return self._initial_pixmap

    def _load_pixmap(self, path: Path) -> QPixmap:
        cached = self._pixmap_cache.get(path)
        if cached is not None:
            self._pixmap_cache.move_to_end(path)
            return cached[0]
        pixmap = self._decode(path)
        if pixmap.isNull():
            return self.initial_pixmap()
        size = pixmap.width() * pixmap.height() * ((pixmap.depth() + 7) // 8)
        if size <= self._pixmap_cache_bytes:
            while self._pixmap_cache and self._pixmap_cache_size + size > self._pixmap_cache_bytes:
                _, (_, old_size) = self._pixmap_cache.popitem(last=False)
                self._pixmap_cache_size -= old_size
            self._pixmap_cache[path] = (pixmap, size)
            self._pixmap_cache_size += size
        return pixmap

    def _file_signature(self, path: Path):
        if artwork_path(path).startswith(":/"):
            return None  # Static within one process.
        try:
            stat = path.stat()
            return (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return None

    def _alpha_bbox(self, source: QPixmap, path: Path | None = None, *, threshold=1):
        key = (
            threshold,
            source.width(),
            source.height(),
            str(path) if path else f"pixmap:{source.cacheKey()}",
            self._file_signature(path) if path else source.cacheKey(),
        )
        if key in self._alpha_bbox_cache:
            self._alpha_bbox_cache.move_to_end(key)
            return self._alpha_bbox_cache[key]
        bbox = alpha_bounds(source.toImage(), threshold)
        self._alpha_bbox_cache[key] = bbox
        if len(self._alpha_bbox_cache) > 128:
            self._alpha_bbox_cache.popitem(last=False)
        return bbox

    def normalize_to_canvas(
        self, pixmap: QPixmap, canvas_size: int | None = None, cache_key=None, anchor_path=None
    ) -> QPixmap:
        """Normalize once per source frame, preserving aspect ratio and foot baseline."""
        canvas_size = canvas_size or self.canvas_size
        if pixmap.isNull():
            return pixmap
        path = Path(cache_key) if cache_key else None
        anchor = Path(anchor_path) if anchor_path else None
        signature = self._file_signature(path) if path else pixmap.cacheKey()
        anchor_signature = self._file_signature(anchor) if anchor else None
        key = (
            str(path) if path else pixmap.cacheKey(),
            signature,
            str(anchor) if anchor else None,
            anchor_signature,
            canvas_size,
        )
        cached = self._normalized_cache.get(key)
        if cached is not None:
            self._normalized_cache.move_to_end(key)
            return cached
        source = pixmap
        if source.width() > canvas_size or source.height() > canvas_size:
            source = source.scaled(
                canvas_size,
                canvas_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        alpha_bbox = self._alpha_bbox(source, path, threshold=64)
        left, top, right, bottom = (
            alpha_bbox if alpha_bbox is not None else (0, 0, source.width() - 1, source.height() - 1)
        )
        if anchor is not None and artwork_exists(anchor):
            # Anchor images are reused across every normalized frame in a
            # movement. Reuse the bounded pixmap cache instead of reopening
            # and decoding the same PNG for each new frame.
            anchor_pixmap = self._load_pixmap(anchor)
            if anchor_pixmap.width() > canvas_size or anchor_pixmap.height() > canvas_size:
                anchor_pixmap = anchor_pixmap.scaled(
                    canvas_size,
                    canvas_size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            reference = self._alpha_bbox(anchor_pixmap, anchor, threshold=64)
        else:
            reference = None
        canvas = QPixmap(canvas_size, canvas_size)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        if reference is not None and right >= left:
            ref_left, ref_top, ref_right, ref_bottom = reference
            target_center_x = (ref_left + ref_right) / 2.0
            target_bottom_y = min(canvas_size - 1, round(canvas_size * 0.965))
            draw_x = round(target_center_x - (left + right) / 2.0)
            draw_y = round(target_bottom_y - bottom)
        else:
            draw_x = (canvas_size - (right - left + 1)) // 2 - left
            draw_y = canvas_size - (bottom - top + 1) - top
        painter.drawPixmap(draw_x, draw_y, source)
        painter.end()
        self._normalized_cache[key] = canvas
        if len(self._normalized_cache) > 8:
            self._normalized_cache.popitem(last=False)
        return canvas

    def fit_to_canvas(self, pixmap: QPixmap, canvas_size: int | None = None) -> QPixmap:
        """Fit the entire source canvas on a shared, bottom-aligned canvas."""
        canvas_size = canvas_size or self.canvas_size
        if pixmap.isNull() or (pixmap.width() == canvas_size and pixmap.height() == canvas_size):
            return pixmap
        key = (pixmap.cacheKey(), canvas_size)
        cached = self._fitted_cache.get(key)
        if cached is not None:
            self._fitted_cache.move_to_end(key)
            return cached
        fitted = pixmap.scaled(
            canvas_size,
            canvas_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        canvas = QPixmap(canvas_size, canvas_size)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.drawPixmap((canvas_size - fitted.width()) // 2, canvas_size - fitted.height(), fitted)
        painter.end()
        self._fitted_cache[key] = canvas
        if len(self._fitted_cache) > 8:
            self._fitted_cache.popitem(last=False)
        return canvas

    def warm(self, sources: set[str], frame_counts: dict[str, int]) -> None:
        for source in sources:
            for frame in range(1, frame_counts.get(source, 0) + 1):
                self.pixmap(source, frame)
