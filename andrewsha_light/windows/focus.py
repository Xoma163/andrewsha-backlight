"""Out-of-context foreground notifications in the signed-in user's Qt event loop."""

import ctypes as ct
import logging
import os
from ctypes import wintypes as wt
from pathlib import PureWindowsPath

import pywintypes
import win32api
import win32con
import win32gui
import win32process
import win32ts
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

_user = ct.WinDLL("user32", use_last_error=True)
_kernel = ct.WinDLL("kernel32", use_last_error=True)
_callback = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
_user.SetWinEventHook.argtypes = (wt.DWORD, wt.DWORD, wt.HMODULE, _callback, wt.DWORD, wt.DWORD, wt.DWORD)
_user.SetWinEventHook.restype = wt.HANDLE
_user.UnhookWinEvent.argtypes = (wt.HANDLE,)
_user.UnhookWinEvent.restype = wt.BOOL
_kernel.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
_kernel.QueryFullProcessImageNameW.restype = wt.BOOL


def foreground():
    """Return None for momentary loss of focus; inaccessible apps use the default."""
    window = win32gui.GetForegroundWindow()
    if not window:
        return None
    try:
        _, pid = win32process.GetWindowThreadProcessId(window)
        if pid == os.getpid():
            return ""  # Editing profiles is not a game.
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            size = wt.DWORD(32768)
            path = ct.create_unicode_buffer(size.value)
            if _kernel.QueryFullProcessImageNameW(int(handle), 0, path, ct.byref(size)):
                return PureWindowsPath(path.value).name.casefold()
        finally:
            handle.Close()
    except pywintypes.error:
        pass
    return ""


class _SessionWindow(QWidget):
    """Keep a stable, hidden HWND even when the editor is closed to the tray."""

    def __init__(self, notify, resumed):
        super().__init__()
        self.notify = notify
        self.resumed = resumed
        self.hwnd = int(self.winId())
        try:
            win32ts.WTSRegisterSessionNotification(self.hwnd, win32ts.NOTIFY_FOR_THIS_SESSION)
        except pywintypes.error:
            self.hwnd = None
            logging.exception("Cannot register Windows session notifications")

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            # WM_WTSSESSION_CHANGE: WTS_SESSION_LOCK / WTS_SESSION_UNLOCK.
            if msg.message == 0x02B1 and msg.wParam in (7, 8):
                self.notify(msg.wParam == 7)
                return True, 0
            if msg.message == win32con.WM_POWERBROADCAST and msg.wParam == win32con.PBT_APMRESUMEAUTOMATIC:
                self.resumed()
        return super().nativeEvent(event_type, message)

    def unregister(self):
        if self.hwnd is not None:
            try:
                win32ts.WTSUnRegisterSessionNotification(self.hwnd)
            except pywintypes.error:
                logging.exception("Cannot unregister Windows session notifications")
            self.hwnd = None
        self.deleteLater()


class ForegroundWatcher(QObject):
    changed = Signal(str)
    lock_changed = Signal(bool)
    resumed = Signal()
    notification = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(180)
        self.timer.timeout.connect(self.sample)
        self.notification.connect(lambda: self.timer.start())
        self.callback = _callback(lambda *_: self.notification.emit())
        event = win32con.EVENT_SYSTEM_FOREGROUND
        self.hook = _user.SetWinEventHook(event, event, None, self.callback, 0, 0, 0)
        if not self.hook:
            raise ct.WinError(ct.get_last_error())
        self.session = _SessionWindow(self.lock_changed.emit, self.resumed.emit)

    def sample(self):
        process = foreground()
        if process is not None:
            self.changed.emit(process)

    def close(self):
        if self.hook:
            self.session.unregister()
            _user.UnhookWinEvent(self.hook)
            self.hook = None
        self.timer.stop()
