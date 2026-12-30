"""Attribution is locally readable and never gates first use or opens an external link."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from src import version
from src.author import PROFILES


@pytest.mark.parametrize("theme", ["light", "night"])
@pytest.mark.parametrize("size", [(780, 520), (980, 718)])
def test_developer_and_rights_are_visible_from_first_use(panel, app, monkeypatch, theme, size):
    external = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: external.append(url) or True)
    monkeypatch.setattr(QApplication, "clipboard", lambda: external.append("clipboard"))
    panel.resize(*size)
    panel.c.option("theme", theme)
    app.processEvents()
    assert not panel.j.signed and panel.current == 0
    assert panel.home_buttons["sit"].isEnabled() and panel.author is None
    assert panel.developer.text() == "@" + version.AUTHOR_HANDLE
    assert panel.developer.isVisible() and panel.rights_button.isVisible()
    assert panel.developer.width() >= panel.developer.fontMetrics().horizontalAdvance(panel.developer.text())
    assert "非官方同人" in panel.rights_button.text() and "权利说明" in panel.rights_button.text()
    assert panel.rights_button.width() >= panel.rights_button.sizeHint().width()
    panel.rights_button.click()
    app.processEvents()
    page = panel.author
    assert page.isVisible() and page.developer.isVisible() and page.rights.isVisible()
    assert "开发" in page.developer.text() and panel.developer.text() in page.developer.text()
    assert all(word in page.rights.text() for word in ("非官方同人", "原作", "角色", "第三方", "权利人"))
    assert page.rights.textFormat() == Qt.PlainText
    assert page.rights.height() >= page.rights.heightForWidth(page.rights.width())
    assert not page.horizontalScrollBar().maximum() and not page.verticalScrollBar().maximum()
    page.back.click()
    assert panel.current == 0 and panel.home_buttons["sit"].isVisible()
    assert not external
    page.verify.click()
    assert [url.toString() for url in external] == [
        f"https://github.com/{version.AUTHOR_HANDLE}/ElainaDesktopPet-Home"
    ]


def test_tray_credit_opens_the_local_page_and_preserves_current_draft(panel, app, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    handle = "@" + version.AUTHOR_HANDLE
    assert handle in panel.pet.tray.toolTip()
    assert "非官方" in panel.pet.tray.toolTip()
    github = next(p for p in PROFILES if p.name == "GitHub")
    assert github.account == version.AUTHOR_HANDLE
    assert github.url == f"https://github.com/{github.account}"
    panel.navigate(4)
    panel.task.setText("留在本机的草稿")
    panel.hide()
    menu = next(a.menu() for a in panel.pet.tray_menu.actions() if a.text() == "桌面选项")
    item = next(a for a in menu.actions() if "权利说明" in a.text())
    item.trigger()
    app.processEvents()
    assert panel.isVisible() and panel.author.isVisible() and not opened
    panel.author.back.click()
    assert panel.current == 4 and panel.task.text() == "留在本机的草稿"
