from PySide6.QtGui import QImage


def alpha_bounds(image: QImage, threshold: int = 1) -> tuple[int, int, int, int] | None:
    """Find the inclusive bounds of all nontransparent pixels."""
    if image.isNull():
        return None
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    raw = bytes(image.constBits())
    stride = image.bytesPerLine()
    left, top, right, bottom = width, height, -1, -1
    table = bytes(int(i >= threshold) for i in range(256)) if threshold > 1 else None
    for y in range(height):
        alpha = raw[y * stride + 3:y * stride + width * 4:4]
        if table:
            alpha = alpha.translate(table)
        if alpha.strip(b"\x00"):
            left = min(left, len(alpha) - len(alpha.lstrip(b"\x00")))
            right = max(right, len(alpha.rstrip(b"\x00")) - 1)
            top = min(top, y)
            bottom = y
    return None if right < left else (left, top, right, bottom)
