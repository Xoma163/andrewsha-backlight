"""Lighting only for the two supported ENE controllers on MSI MS-7E51."""

import os
import sys
from hashlib import sha256
from pathlib import Path

import pywintypes
import win32event
import win32file

from ..core.profiles import Scene

MODULE = (Path(sys._MEIPASS) / "SmbusPIIX4.bin" if getattr(sys, "frozen", False)
          else Path(os.environ["LOCALAPPDATA"]) / "andrewsha-light/modules/0.2.12/SmbusPIIX4.bin")
MODULE_HASH = "91f9b4b1c39e3d399ce48477a89d8f6bd3e58a2241064a4daec3a1513dff56e5"
SLOTS = {0x71: "ram71", 0x73: "ram73"}
MODEL = b"AUDA0-E6K5-0101"
LOAD = (41394 << 16) | (0x821 << 2)
EXECUTE = (41394 << 16) | (0x841 << 2)


class _Bus:
    def __init__(self, handle):
        self.handle = handle

    def call(self, name, args, count):
        payload = name.ljust(32, b"\0") + b"".join(v.to_bytes(8, "little") for v in args)
        return win32file.DeviceIoControl(self.handle, EXECUTE, payload, count * 8)

    def initialize(self):
        identity = self.call(b"ioctl_identity", (), 3)
        # AMD 1022:790B, MSI 1462:7E51. No probing other buses or addresses.
        if identity[:5] != b"PIIX4" or identity[16:24] != bytes.fromhex("22100b796214517e"):
            raise RuntimeError("Неизвестная плата или шина SMBus. Отправка отменена.")
        self.call(b"ioctl_piix4_port_sel", (0,), 1)

    def _transfer(self, addr, read, command, protocol, data=b""):
        if addr not in SLOTS:
            raise ValueError("Неизвестный адрес подсветки ОЗУ")
        words = [int.from_bytes(data[i:i + 8], "little") for i in range(0, 40, 8)]
        result = self.call(b"ioctl_smbus_xfer", (addr, read, command, protocol, *words), 5)
        if read:
            if not result:
                raise RuntimeError(f"Нет ответа ENE на {addr:#04x}")
            return result[0]

    def _read(self, addr, reg):
        # Select the ENE register in big-endian wire order, then read one byte.
        self._transfer(addr, 0, 0, 3, reg.to_bytes(2, "big"))
        return self._transfer(addr, 1, 0x81, 2)

    def identify(self, addr):
        for i in range(16):
            if self._transfer(addr, 1, 0xA0 + i, 2) != i:
                raise RuntimeError(f"Контроллер на {addr:#04x} не прошёл проверку ENE.")
        model = bytes(self._read(addr, 0x1000 + i) for i in range(len(MODEL)))
        if model != MODEL:
            raise RuntimeError(f"Неизвестная модель ENE на {addr:#04x}.")
        return model, self._read(addr, 0x1C02)

    def show(self, addr, rgb):
        if len(rgb) != 24:
            raise ValueError("Ожидалось 8 светодиодов ENE")
        # Direct mode and volatile apply only. No EEPROM, remap or SPD commands.
        for reg in (0x8020, 0x80A0):
            self._transfer(addr, 0, 0, 3, reg.to_bytes(2, "big"))
            self._transfer(addr, 0, 1, 2, b"\x01")
        rbg = bytearray(rgb)
        rbg[1::3], rbg[2::3] = rgb[2::3], rgb[1::3]
        self._transfer(addr, 0, 0, 3, b"\x81\x00")
        self._transfer(addr, 0, 3, 5, bytes([len(rbg)]) + rbg)


def _process(bus, scene):
    bus.initialize()
    # Both DIMMs must match before the first lighting change.
    found = {addr: bus.identify(addr) for addr in SLOTS}
    if scene is not None:
        if any(info != (MODEL, 8) for info in found.values()):
            raise RuntimeError("Ожидались две планки ENE по 8 светодиодов. Отправка отменена.")
        for addr, zone in SLOTS.items():
            bus.show(addr, scene.rgb(zone))
    return found


def _run(scene):
    if not MODULE.is_file():
        raise RuntimeError("Нет модуля SmbusPIIX4.bin. См. README.")
    blob = MODULE.read_bytes()
    if sha256(blob).hexdigest() != MODULE_HASH:
        raise RuntimeError("Неверная контрольная сумма модуля PawnIO.")
    try:
        mutex = win32event.CreateMutex(None, False, r"Global\Access_SMBUS.HTP.Method")
        try:
            status = win32event.WaitForSingleObject(mutex, 500)
            if status not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
                raise RuntimeError("Шина SMBus занята. Повтори попытку.")
            try:
                handle = win32file.CreateFile(
                    r"\\?\GLOBALROOT\Device\PawnIO", 3, 3, None, win32file.OPEN_EXISTING, 0, None
                )
                try:
                    win32file.DeviceIoControl(handle, LOAD, blob, 0)
                    return _process(_Bus(handle), scene)
                finally:
                    handle.Close()
            finally:
                win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()
    except pywintypes.error as e:
        if e.winerror == 5:
            raise RuntimeError("Нет доступа к PawnIO. Проверь драйвер и службу подсветки.") from e
        if e.winerror == 2:
            raise RuntimeError("Устройство PawnIO недоступно. Проверь драйвер.") from e
        raise RuntimeError(f"Ошибка PawnIO/SMBus: код {e.winerror}.") from e


def apply_memory(scene: Scene):
    scene.validate()
    _run(scene)


if __name__ == "__main__":
    for address, (model, count) in _run(None).items():
        print(f"{address:#04x}: {model.decode()} / {count} LED")
