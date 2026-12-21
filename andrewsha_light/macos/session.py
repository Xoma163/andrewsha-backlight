"""macOS application focus, power notifications and optional per-user launch at login."""

import logging
import os
import plistlib
import sys
from pathlib import Path
from xml.parsers.expat import ExpatError

from PySide6.QtCore import QObject, QTimer, Signal

from .controller import controller

LABEL = "local.andrewsha.light"


def check_install():
    """Exercise the frozen imports and native bindings without opening the keyboard."""
    from tempfile import TemporaryDirectory

    from ..core.profiles import Scene
    from ..ui.app import Editor
    from .usb import prepare_hid

    prepare_hid()
    with TemporaryDirectory() as folder:
        editor = Editor(Path(folder) / "profiles", {"Проверка": Scene.solid("#000000")})
        watcher = ForegroundWatcher(editor)
        try:
            watcher.sample()
            editor.open_page(3)
            if editor.pages.currentIndex() != 0 or [tab.isHidden() for tab in editor.tabs] != [False, True, True, True]:
                raise RuntimeError("Ошибка выбора устройств macOS.")
        finally:
            watcher.close()
            editor.close()
    print("Проверка приложения прошла.")


def shortcut():
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def startup_enabled():
    path = shortcut()
    if path.is_symlink():
        raise OSError("Вместо файла автозапуска обнаружена ссылка.")
    if not path.exists():
        return False
    if not path.is_file():
        raise OSError("Ожидался файл автозапуска.")
    try:
        existing = plistlib.loads(path.read_bytes())
    except (ValueError, plistlib.InvalidFileException, ExpatError) as e:
        raise OSError("Не удалось прочитать файл автозапуска.") from e
    if not isinstance(existing, dict) or existing.get("Label") != LABEL:
        raise OSError("Файл автозапуска принадлежит другому приложению.")
    args = existing.get("ProgramArguments")
    if not isinstance(args, list) or not args or not all(isinstance(arg, str) for arg in args):
        raise OSError("Повреждены аргументы автозапуска.")
    return args == [str(Path(sys.executable).resolve()), "--tray"]


def set_startup(enabled):
    if startup_enabled() and enabled:
        return
    path = shortcut()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    exe = Path(sys.executable).resolve()
    if not getattr(sys, "frozen", False) or exe.parent.name != "MacOS":
        raise OSError("Сначала установи приложение .app.")
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("xb") as stream:
        plistlib.dump({"Label": LABEL, "ProgramArguments": [str(exe), "--tray"],
                       "RunAtLoad": True, "LimitLoadToSessionType": "Aqua"}, stream)
    tmp.replace(path)


def foreground():
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        return None
    url = app.bundleURL()
    return str(url.lastPathComponent()).casefold() if url and app.processIdentifier() != os.getpid() else ""


class ForegroundWatcher(QObject):
    changed = Signal(str)
    lock_changed = Signal(bool)
    resumed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        from AppKit import (
            NSWorkspace,
            NSWorkspaceDidActivateApplicationNotification,
            NSWorkspaceDidWakeNotification,
            NSWorkspaceWillPowerOffNotification,
            NSWorkspaceWillSleepNotification,
        )
        from Foundation import NSDistributedNotificationCenter, NSOperationQueue

        self.workspace = NSWorkspace.sharedWorkspace()
        self.center = self.workspace.notificationCenter()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(180)
        self.timer.timeout.connect(self.sample)
        self.observers = []
        distributed = NSDistributedNotificationCenter.defaultCenter()
        for event, callback in (
            ("com.apple.screenIsLocked", self._locked),
            ("com.apple.screenIsUnlocked", self._unlocked),
        ):
            token = distributed.addObserverForName_object_queue_usingBlock_(
                event, None, NSOperationQueue.mainQueue(), callback)
            self.observers.append((distributed, token))
        for event, callback in (
            (NSWorkspaceDidActivateApplicationNotification, self._activated),
            (NSWorkspaceWillSleepNotification, self._sleep),
            (NSWorkspaceDidWakeNotification, self._wake),
            (NSWorkspaceWillPowerOffNotification, self._shutdown),
        ):
            token = self.center.addObserverForName_object_queue_usingBlock_(
                event, None, NSOperationQueue.mainQueue(), callback)
            self.observers.append((self.center, token))

    def _locked(self, notification):
        self.lock_changed.emit(True)

    def _unlocked(self, notification):
        self.lock_changed.emit(False)

    def _activated(self, notification):
        self.timer.start()

    def _power(self, fn, *args):
        self.timer.stop()
        try:
            fn(*args)
        except (OSError, RuntimeError):
            logging.exception("macOS power event failed")

    def _sleep(self, notification):
        self._power(controller.sleep)

    def _wake(self, notification):
        self._power(controller.wake)
        self.resumed.emit()
        self.timer.start()

    def _shutdown(self, notification):
        self._power(controller.sleep, True)

    def sample(self):
        name = foreground()
        if name is not None:
            self.changed.emit(name)

    def close(self):
        self.timer.stop()
        for center, token in self.observers:
            center.removeObserver_(token)
        self.observers.clear()
