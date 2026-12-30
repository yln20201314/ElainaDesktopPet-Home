from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize


def floor_position(work_area: QRect, window_height: int) -> int:
    """Keep even a taller-than-screen window's top edge in the work area."""
    return max(work_area.top(), work_area.bottom() + 1 - window_height)


def dock_position(work_area: QRect, size: QSize, location: str) -> QPoint:
    """A bottom dock with symmetric margins in logical display coordinates."""
    room = max(0, work_area.width() - size.width())
    margin = min(36, room // 2)
    offset = {"left": margin, "center": room // 2, "right": room - margin}[location]
    return QPoint(work_area.left() + offset, max(work_area.top(), floor_position(work_area, size.height()) - 18))


def visible_position(window: QRect, work_areas: list[QRect], min_visible: int = 48) -> QPoint:
    """Keep reachable windows in place, otherwise move them to the nearest work area."""
    areas = [area for area in work_areas if area.isValid()]
    if not areas or not window.isValid():
        return window.topLeft()
    need_width = min(max(1, min_visible), window.width())
    need_height = min(max(1, min_visible), window.height())
    for area in areas:
        intersection = window.intersected(area)
        if intersection.width() >= need_width and intersection.height() >= need_height:
            return window.topLeft()

    center = window.center()

    def distance(area: QRect) -> int:
        x = max(area.left(), min(center.x(), area.right()))
        y = max(area.top(), min(center.y(), area.bottom()))
        return (center.x() - x) ** 2 + (center.y() - y) ** 2

    area = min(areas, key=distance)
    max_x = max(area.left(), area.right() - window.width() + 1)
    max_y = max(area.top(), area.bottom() - window.height() + 1)
    return QPoint(max(area.left(), min(window.x(), max_x)), max(area.top(), min(window.y(), max_y)))


def anchored_resize_position(window: QRect, new_size: QSize, work_area: QRect | None) -> QPoint:
    """Keep the bottom center fixed and, where possible, inside the work area."""
    x = window.x() + (window.width() - new_size.width()) // 2
    y = window.y() + window.height() - new_size.height()
    if work_area is None or not work_area.isValid():
        return QPoint(x, y)
    max_x = max(work_area.left(), work_area.right() - new_size.width() + 1)
    max_y = max(work_area.top(), work_area.bottom() - new_size.height() + 1)
    return QPoint(max(work_area.left(), min(x, max_x)), max(work_area.top(), min(y, max_y)))
