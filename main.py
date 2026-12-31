from __future__ import annotations

import logging
import sys
import tempfile
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtCore import QLibraryInfo, QLockFile, QStandardPaths, Qt, QTimer, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from src.artwork import mount_artwork
from src.configuration import load_clips, load_json
from src.pet_window import PetWindow
from src.version import VERSION

ROOT = Path(__file__).resolve().parent


class Instance:
    """Only the holder of the per-profile lock may write the journal."""

    def __init__(self, directory):
        self.lock = QLockFile(str(directory / "session.lock"))
        self.lock.setStaleLockTime(0)
        self.name = "Elaina-" + str(uuid5(NAMESPACE_URL, str(directory.resolve()).casefold()))
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)

    def acquire(self):
        if self.lock.tryLock(0):
            if not self.server.listen(self.name):
                self.lock.unlock()
                raise OSError("无法启动本机窗口通信。")
            return True
        for _ in range(12):
            connection = QLocalSocket()
            connection.connectToServer(self.name)
            if connection.waitForConnected(120):
                connection.disconnectFromServer()
                return False
            time.sleep(0.08)
        raise OSError("无法访问手帐锁。请检查数据目录的写入权限，或稍后重试。")

    def close(self):
        self.server.close()
        if self.lock.isLocked():
            self.lock.unlock()

    def activate(self, companion):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.close()
            socket.deleteLater()
        companion.open()


def create_window(data: Path, *, isolated=False):
    config = ROOT / "config"
    settings = load_json(config / "settings.json", {})
    behavior = load_json(config / "behavior.json", {})
    clips = load_clips(config / "animations.json")
    if (
        not settings
        or not behavior
        or not {
            "idle",
            "blink",
            "grab_enter",
            "sleep_enter",
            "sleep",
            "sleep_exit",
            "sit_enter",
            "sit",
            "sit_exit",
            "happy",
        }
        <= clips.keys()
    ):
        raise ValueError("资源配置不完整，请重新解压完整程序目录。")
    window = PetWindow(
        ROOT,
        settings,
        clips,
        behavior,
        window_memory_path=data / "window-layout-v1.json",
        runtime_preferences_path=data / "runtime-preferences-v1.json",
        journal_path=data / "journal-v1.json",
        isolated=isolated,
    )
    if window.assets.initial_pixmap().isNull():
        raise ValueError("角色资源不完整，请重新解压完整程序目录。")
    return window


def run(app, data, self_test=False):
    data.mkdir(parents=True, exist_ok=True)
    instance = Instance(data)
    if not instance.acquire():
        return 0
    handler = RotatingFileHandler(data / "elaina.log", maxBytes=512_000, backupCount=2, encoding="utf8")
    logging.basicConfig(
        handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    errors = []

    def exception_hook(exc_type, exc, tb):
        # Record the traceback location only. Payloads, user input and API errors are private.
        import traceback

        frames = [(Path(f.filename).name, f.lineno, f.name) for f in traceback.extract_tb(tb)]
        logging.error("%s at %s", exc_type.__name__, frames)
        if not errors:
            errors.append(exc_type.__name__)
        if self_test:
            app.exit(11)

    previous_hook = sys.excepthook
    sys.excepthook = exception_hook
    try:
        start = time.perf_counter()
        window = create_window(data, isolated=self_test)
        # Temporary profiles never share production Windows credentials.
        window.allow_credentials = not self_test
        window.set_debug_mode("--debug" in sys.argv)
        c = window.companion
        window.closed.connect(app.quit)
        app.aboutToQuit.connect(c.shutdown)
        instance.server.newConnection.connect(lambda: instance.activate(c))
        if self_test:
            from src.diagnostics import smoke

            window.setAttribute(Qt.WA_DontShowOnScreen)
            window.show()
            QTimer.singleShot(0, lambda: smoke(app, window))
            QTimer.singleShot(20000, lambda: app.exit(12))
        else:
            c.japanese.configure(data)
            c.dsh.configure(data)
            if c.japanese.available and not any(f.exists() for f in (c.store.path, c.store.backup, c.store.rollback)):
                c.data.options["voice"] = True
            start_hidden = c.data.options["tray_start"] or window.settings.get("startup", {}).get(
                "start_in_tray", False
            )
            if start_hidden and QSystemTrayIcon.isSystemTrayAvailable():
                window._set_pause_reason("hidden", window._pause_when_hidden)
            else:
                window.show()
            window._refresh_tray_watchdog()
            c.start()
            if "--panel" in sys.argv:
                c.open()
        logging.info("Elaina %s ready in %.3f s", VERSION, time.perf_counter() - start)
        result = app.exec()
        return (11 if errors else result) if self_test else result
    finally:
        instance.close()
        handler.close()
        sys.excepthook = previous_hook


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ElainaDesktopPetSource")
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    translator = QTranslator(app)
    if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    app.setWindowIcon(QIcon(str(ROOT / "assets/icons/elaina-shortcut.ico")))
    self_test = "--self-test" in sys.argv
    try:
        if getattr(sys, "frozen", False):
            from elaina_release_index import ARTWORK_SHA256

            mount_artwork(ROOT, ARTWORK_SHA256)
        if self_test:
            with tempfile.TemporaryDirectory(prefix="Elaina-") as temp:
                return run(app, Path(temp), True)
        data = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        if not data:
            raise OSError("本机用户目录不可用。")
        return run(app, Path(data))
    except Exception as exc:
        if self_test:
            raise
        msg = str(exc) if isinstance(exc, (OSError, ValueError)) else "请检查安装文件和用户数据目录。"
        QMessageBox.critical(None, "伊蕾娜启动失败", msg)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
