import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from andrewsha_light.platforms import MAC, data_dir, windows_local_dir
from andrewsha_light.release_info import BUILD
from andrewsha_light.ui.app import open_editor
from andrewsha_light.ui.color_dialog import install_translations
from andrewsha_light.ui.tray import Controller


def confirm_mac_update():
    # Acknowledge only from the running editor's event loop, never from a probe.
    name = sys.argv[2]
    if not (name.startswith(".light-update-") and name.endswith("-ready") and Path(name).name == name):
        return
    work = Path(sys.executable).resolve().parents[3] / name
    if work.is_dir() and not work.is_symlink():
        try:
            (work / "started").touch(exist_ok=False)
        except OSError:
            logging.exception("Cannot confirm updated editor startup")


def main(enable_tray=True):
    if sys.argv[1:2] == ["--check-update"]:
        return 0 if sys.argv[2:] in ([], [str(BUILD)]) else 1
    if MAC and "--diagnose" in sys.argv:
        from andrewsha_light.macos.usb import diagnose
        return diagnose()
    app = QApplication(sys.argv)
    # Avoid the visible handoff from Qt's rolling snapshot to the actual popup.
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
    install_translations(app)
    if MAC and "--check-install" in sys.argv:
        from andrewsha_light.macos.session import check_install
        check_install()
        return 0
    if MAC:
        folder = data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        lock_path = folder / "editor.lock"
    else:
        # All Windows launch locations share the same per-user editor lock.
        lock_path = windows_local_dir().with_suffix(".lock")
    lock = QLockFile(str(lock_path))
    name = "andrewsha-light-editor"
    if MAC:
        name += f"-{os.getuid()}"
    if not lock.tryLock(0):
        client = QLocalSocket()
        client.connectToServer(name)
        if client.waitForConnected(600):
            return 0
        QMessageBox.information(None, "andrewsha-light", "Редактор уже открыт или файл блокировки недоступен.")
        return 1
    worker = None
    try:
        editor = open_editor()
        if enable_tray:
            if MAC:
                from andrewsha_light.macos.controller import controller as worker
                logging.basicConfig(level=logging.INFO, handlers=[
                    RotatingFileHandler(folder / "controller.log", maxBytes=250000, backupCount=2, encoding="utf-8")
                ])
                logging.info("macOS controller started; build=%s", BUILD)
                worker.start()
                QLocalServer.removeServer(name)
            controller = Controller(editor, background=True)
            server = QLocalServer(app)
            server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

            def activate():
                client = server.nextPendingConnection()
                if client:
                    client.deleteLater()
                    controller.show()

            server.newConnection.connect(activate)
            server.listen(name)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ImportError, RuntimeError) as e:
        if worker is not None:
            worker.close()
        QMessageBox.critical(None, "Ошибка запуска", str(e))
        return 1
    if not (enable_tray and "--tray" in sys.argv and controller.settings.start_hidden
            and QSystemTrayIcon.isSystemTrayAvailable()):
        editor.show()
    if MAC and getattr(sys, "frozen", False) and len(sys.argv) == 3 and sys.argv[1] == "--update-ready":
        QTimer.singleShot(0, confirm_mac_update)
    try:
        return app.exec()
    finally:
        if worker is not None:
            worker.close()


if __name__ == "__main__":
    sys.exit(main())
