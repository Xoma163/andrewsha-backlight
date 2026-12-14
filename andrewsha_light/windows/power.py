"""Input and display state in the signed-in Windows session."""

import ctypes as ct
from uuid import UUID

import win32api


def idle_seconds():
    last = win32api.GetLastInputInfo()
    return ((win32api.GetTickCount() - last) & 0xffffffff) / 1000


_power = ct.WinDLL("PowrProf")
_display = UUID("6fe69556-704a-47a0-8f24-c28d936fda47").bytes_le  # GUID_CONSOLE_DISPLAY_STATE
_callback = ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p, ct.c_ulong, ct.c_void_p)


class _Subscription(ct.Structure):
    _fields_ = [("callback", _callback), ("context", ct.c_void_p)]


class ScreenWatcher:
    def __init__(self):
        self.off = False
        self.handle = ct.c_void_p()
        self.subscription = _Subscription(_callback(self._notify), None)
        # DEVICE_NOTIFY_CALLBACK also provides the initial display state.
        code = _power.PowerSettingRegisterNotification(
            _display, 2, ct.byref(self.subscription), ct.byref(self.handle))
        if code:
            raise ct.WinError(code)

    def _notify(self, context, event, data):
        # The OS callback must not call Qt, IPC or USB.
        if (event == 0x8013 and data and ct.string_at(data, 16) == _display
                and ct.c_ulong.from_address(data + 16).value == 4):
            self.off = ct.c_ulong.from_address(data + 20).value == 0
        return 0

    def close(self):
        if self.handle.value:
            _power.PowerSettingUnregisterNotification(self.handle)
            self.handle = ct.c_void_p()
