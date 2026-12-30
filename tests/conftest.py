"""Keep application tests independent of the real Windows desktop and login settings."""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtNetwork import QNetworkAccessManager
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from main import create_window
from src.startup_manager import StartupManager


@pytest.fixture(autouse=True)
def isolate_windows_desktop(monkeypatch):
    for name in ("ELAINA_SOURCE_OPENAI_API_KEY", "ELAINA_SOURCE_DEEPSEEK_API_KEY", "ELAINA_SOURCE_CHAT_MODEL", "ELAINA_SOURCE_CHAT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)

    def no_requests(*_):
        raise AssertionError("Tests must mock all model traffic")

    monkeypatch.setattr(QNetworkAccessManager, "post", no_requests)
    monkeypatch.setattr(QNetworkAccessManager, "get", no_requests)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda *args: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args: None)
    monkeypatch.setattr(StartupManager, "is_enabled", lambda self: False)

    def no_registration(*_):
        raise AssertionError("Tests must never modify the real login entry")

    monkeypatch.setattr(StartupManager, "set_enabled", no_registration)


@pytest.fixture
def app():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    return app


@pytest.fixture
def pet(app, tmp_path, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args: None)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    w = create_window(tmp_path)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    app.processEvents()
    w.companion.start()
    w.companion.pulse.stop()
    w._asset_warmup_timer.stop()
    yield w
    w.close()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()


@pytest.fixture
def panel(pet):
    from src.panel import TravelPanel

    c = pet.companion
    w = c.panel = TravelPanel(c)
    w.setAttribute(Qt.WA_DontShowOnScreen)
    c.open()
    return w
