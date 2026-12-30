"""The first greeting must fit before the tooltip has ever been shown."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from main import create_window


GREETING = "下午好，旅行者。今天也一起旅行吧。"
HINT = "初次见面！右键或点鼠标中键，打开旅行手帐。"


def _white_pixels(bubble):
    image = bubble.grab().toImage().convertToFormat(QImage.Format_RGBA8888)
    # The text is the only near-white element. Skip the lavender outline.
    pixels = bytes(image.constBits())
    return sum(
        1 for i in range(0, len(pixels), 4) if pixels[i] > 233 and pixels[i + 1] > 227 and pixels[i + 3] > 175
    )


@pytest.mark.parametrize(
    "message",
    [GREETING, HINT, "晚上好，" + "🌠" * 16 + "。今天也一起旅行吧。", "睡眠中\nClip: sleep\n心情很好"],
)
def test_first_bubble_equals_repeat_and_tall_reference(app, tmp_path, message):
    pet = create_window(tmp_path, isolated=True)
    pet.setAttribute(Qt.WA_DontShowOnScreen)
    try:
        assert pet._bubble is None
        pet._show_bubble(message)
        bubble = pet._bubble
        bubble.setAttribute(Qt.WA_DontShowOnScreen)
        bubble.show()
        app.processEvents()
        assert bubble.text() == message and bubble.textFormat() == Qt.PlainText
        first = bubble.size()
        assert first.height() >= bubble.heightForWidth(first.width())
        if message == GREETING:
            assert bubble.contentsRect().width() >= bubble.fontMetrics().horizontalAdvance(message)
        ink = _white_pixels(bubble)
        assert ink > 0
        bubble.resize(first.width(), first.height() + 40)
        assert bubble.height() == first.height() + 40
        assert _white_pixels(bubble) == pytest.approx(ink, rel=0.035)
        pet._show_bubble(message)
        assert bubble.size() == first
    finally:
        pet.close()


def test_bubble_has_translucent_backdrop_and_clear_corners(pet, app):
    app.processEvents()
    bubble = pet._bubble
    assert bubble.text() == HINT
    im = bubble.grab().toImage()
    assert im.pixelColor(0, 0).alpha() == 0
    bg = im.pixelColor(im.width() // 2, round(5 * im.devicePixelRatio()))
    assert bg.alpha() >= 215 and bg.lightness() < 110
    assert bubble.testAttribute(Qt.WA_ShowWithoutActivating)
    assert bubble.windowFlags() & Qt.WindowTransparentForInput


def test_bubble_resizes_across_dpi_without_resetting_its_deadline(pet):
    pet._show_bubble(GREETING)
    bubble = pet._bubble
    normal = bubble.size()
    pet._bubble_timer.start(1700)
    bubble.resize(normal.width(), normal.height() + 50)
    assert bubble.height() == normal.height() + 50
    pet._refresh_dpi()
    assert bubble.size() == normal
    assert 0 < pet._bubble_timer.remainingTime() <= 1850
    pet._show_bubble("晚安。")
    assert bubble.width() < normal.width()
    pet._show_bubble(GREETING)
    assert bubble.size() == normal
