"""Volatile AORUS FI32Q lighting, using the GBT3201 layout from RGB Fusion."""

import ctypes
from time import sleep

import hid

from ..core.profiles import MONITOR_PRESETS
from ..platforms import MAC
from .devices import Endpoint

FI32Q = Endpoint("AORUS FI32Q", 0x048D, 0x8295, 0, 0xFF89, 0xCC,
                 "ITE Device(8595)", "ITE Tech. Inc.")
PRESETS = {"cycle": (4, 1100, 900, 0), "rainbow": (9, 400, 400, 16)}


def _check_model():
    if MAC:
        from ..macos.usb import check_display
        check_display()
        return
    # Session 0 has no interactive desktop. Use present PnP nodes, not cached EDIDs.
    ids = ctypes.create_unicode_buffer(8192)
    flags = 0x100 | 0x01  # CM_GETIDLIST_FILTER_PRESENT | CM_GETIDLIST_FILTER_ENUMERATOR
    result = ctypes.windll.cfgmgr32.CM_Get_Device_ID_ListW("DISPLAY", ids, len(ids), flags)
    if result or sum(s.startswith("DISPLAY\\GBT3201\\") for s in ids[:].upper().split("\0")) != 1:
        raise OSError("Не найден единственный монитор AORUS FI32Q (GBT3201).")


def _block(mask, rgb, preset=None, level=100):
    block = bytearray(32)
    block[0] = mask
    if preset:
        mode, *times = PRESETS[preset]
        block[9:11] = bytes((mode, level))
        block[20:26] = b"".join(t.to_bytes(2, "little") for t in times)
        block[28] = 7
    else:
        block[9:11] = bytes((1, 100))
        block[12:15] = rgb[::-1]
    return block


class Monitor:
    """Keep a verified handle only while streaming software animation frames."""

    def __init__(self):
        self.dev = None

    def close(self):
        if self.dev is not None:
            dev, self.dev = self.dev, None
            dev.close()

    def _send(self, cmd, payload=b""):
        packet = (bytes((0xCC, cmd)) + payload).ljust(64, b"\0")
        if len(packet) != 64 or self.dev.send_feature_report(packet) != 64:
            raise OSError("FI32Q: неполная передача HID.")

    def _open(self):
        _check_model()
        path = FI32Q.locate()
        dev = hid.device()
        dev.open_path(path)
        self.dev = dev
        self._send(0x60)
        sleep(0.05)
        info = bytes(dev.get_feature_report(0xCC, 64))
        if (len(info) != 64 or info[:12] != bytes.fromhex("cc 03 00 02 00 00 00 01 00 00 00 00")
                or info[48:52] != bytes.fromhex("00 01 02 00")):
            raise OSError("FI32Q: неизвестный контроллер подсветки.")

    def frame(self, scene):
        try:
            if self.dev is None:
                raise OSError("FI32Q: адресный режим не включён.")
            rgb = scene.rgb("rear")
            data = b"".join(rgb[i:i + 3][::-1] for i in range(0, len(rgb), 3))
            for offset in (0, 57, 114):
                chunk = data[offset:offset + 57]
                self._send(0x58, offset.to_bytes(2, "little") + bytes([len(chunk)]) + chunk)
        except Exception:
            self.close()
            raise

    def apply(self, scene):
        self.close()
        scene.validate()
        effect = scene.effects["monitor"]
        level = scene.brightness["monitor"]
        streaming = scene.animated("monitor")
        preset = effect if effect in MONITOR_PRESETS and level and not streaming else None
        addressed = streaming or (level > 0 and effect == "static" and len(set(scene.colors["rear"])) > 1)
        keep_open = False
        try:
            self._open()
            self._send(0x32, bytes([int(addressed)]))
            sleep(0.05)
            self._send(0x20, _block(1, scene.rgb("logo")))
            if addressed:
                # Rear is zone 2 in preset mode but strip 0 in direct mode.
                self._send(0x28, b"\x01")
                self.frame(scene)
                keep_open = streaming
            else:
                self._send(0x21, _block(2, scene.rgb("rear")[:3], preset, level))
                self._send(0x28, b"\x03")
        finally:
            if not keep_open:
                self.close()
