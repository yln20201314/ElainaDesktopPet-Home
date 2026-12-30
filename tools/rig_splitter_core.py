from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPolygonF, QTransform


TARGETS = ("leg_a", "leg_b")


def point_to_json(point: QPointF) -> list[float]:
    return [round(point.x(), 3), round(point.y(), 3)]


def point_from_json(value) -> QPointF:
    return QPointF(float(value[0]), float(value[1]))


def polygon_path(points: Iterable[QPointF]) -> QPainterPath:
    polygon = QPolygonF(list(points))
    path = QPainterPath()
    if len(polygon) >= 3:
        path.addPolygon(polygon)
        path.closeSubpath()
    return path


def load_rig_masks(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "feather_px": 1.0, "masks": {"leg_a": [], "leg_b": []}, "pivots": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("version", 1)
    data.setdefault("feather_px", 1.0)
    data.setdefault("masks", {})
    data["masks"].setdefault("leg_a", [])
    data["masks"].setdefault("leg_b", [])
    data.setdefault("pivots", {})
    return data


def save_rig_masks(path: Path, masks: dict, pivots: dict, feather_px: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "version": 1,
        "feather_px": float(feather_px),
        "masks": {name: [point_to_json(p) for p in masks.get(name, [])] for name in TARGETS},
        "pivots": {name: point_to_json(point) for name, point in pivots.items()},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def save_rig_config(path: Path, canvas_size: tuple[int, int], output_root: str, pivots: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = canvas_size
    data = {
        "version": 1,
        output_root: {
            "canvas_width": int(width),
            "canvas_height": int(height),
            "layer_order": ["leg_b", "leg_a", "body"],
            "leg_a": {"file": f"{output_root}/leg_a.png", "pivot_x": round(pivots["leg_a"].x(), 3) if "leg_a" in pivots else None, "pivot_y": round(pivots["leg_a"].y(), 3) if "leg_a" in pivots else None},
            "leg_b": {"file": f"{output_root}/leg_b.png", "pivot_x": round(pivots["leg_b"].x(), 3) if "leg_b" in pivots else None, "pivot_y": round(pivots["leg_b"].y(), 3) if "leg_b" in pivots else None},
            "body": {"file": f"{output_root}/body.png"},
        },
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _mask_image(size: tuple[int, int], points: list[QPointF], feather_px: float) -> QImage:
    width, height = size
    mask = QImage(width, height, QImage.Format.Format_Alpha8)
    mask.fill(0)
    if len(points) < 3:
        return mask
    painter = QPainter(mask)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 255))
    painter.drawPath(polygon_path(points))
    painter.end()
    # Keep the mask in source coordinates. Antialiasing gives a conservative
    # sub-pixel edge; feather_px is persisted for future refinement without
    # altering the source image or its canvas.
    return mask


def _masked_copy(source: QImage, mask: QImage, feather_px: float) -> QImage:
    out = QImage(source.size(), QImage.Format.Format_RGBA8888)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.drawImage(0, 0, source)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.drawImage(0, 0, mask)
    painter.end()
    return out


def export_layers(source_path: Path, output_root: Path, masks: dict[str, list[QPointF]], pivots: dict[str, QPointF], feather_px: float = 1.0) -> dict[str, Path]:
    source = QImage(str(source_path)).convertToFormat(QImage.Format.Format_RGBA8888)
    if source.isNull():
        raise ValueError(f"Unable to read source PNG: {source_path}")
    size = (source.width(), source.height())
    mask_a = _mask_image(size, masks.get("leg_a", []), feather_px)
    mask_b = _mask_image(size, masks.get("leg_b", []), feather_px)
    leg_a = _masked_copy(source, mask_a, feather_px)
    leg_b = _masked_copy(source, mask_b, feather_px)
    body = QImage(source)
    painter = QPainter(body)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    painter.drawImage(0, 0, mask_a)
    painter.drawImage(0, 0, mask_b)
    painter.end()
    body = body.convertToFormat(QImage.Format.Format_RGBA8888)
    output_root.mkdir(parents=True, exist_ok=True)
    paths = {"body": output_root / "body.png", "leg_a": output_root / "leg_a.png", "leg_b": output_root / "leg_b.png"}
    for name, image in (("body", body), ("leg_a", leg_a), ("leg_b", leg_b)):
        if not image.save(str(paths[name]), "PNG"):
            raise OSError(f"Unable to save {paths[name]}")
    return paths


def rotated_image(image: QImage, pivot: QPointF, angle: float) -> QImage:
    transform = QTransform()
    transform.translate(pivot.x(), pivot.y())
    transform.rotate(angle)
    transform.translate(-pivot.x(), -pivot.y())
    return image.transformed(transform, Qt.TransformationMode.SmoothTransformation)
