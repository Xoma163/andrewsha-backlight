"""Only volatile lighting frames. No keyboard settings, flash writes or SMBus."""

import logging
from dataclasses import dataclass
from time import sleep

import hid

from ..core.profiles import Scene
from ..platforms import MAC

if not MAC:
    import winreg


@dataclass(frozen=True)
class Endpoint:
    label: str
    vid: int
    pid: int
    interface: int
    page: int
    usage: int
    product: str
    manufacturer: str | None = None

    def locate(self) -> bytes:
        if MAC:
            from ..macos.usb import prepare_hid
            prepare_hid()
        paths = [
            d["path"] for d in hid.enumerate(self.vid, self.pid)
            if d["interface_number"] == self.interface and d["usage_page"] == self.page
            and d["usage"] == self.usage and d["product_string"] == self.product
            and (self.manufacturer is None or d["manufacturer_string"] == self.manufacturer)
        ]
        if len(paths) != 1:
            raise OSError(f"{self.label}: найдено интерфейсов: {len(paths)}, нужен один")
        return paths[0]

    def open(self):
        path = self.locate()
        dev = hid.device()
        try:
            dev.open_path(path)
        except OSError as e:
            if not MAC:
                raise
            from ..macos.usb import open_failure
            raise OSError(f"{self.label}: {open_failure()}") from e
        return dev


RAZER = Endpoint("BlackWidow V4", 0x1532, 0x0287, 3, 1, 0, "Razer BlackWidow V4")
MSI = Endpoint("MSI Mystic Light", 0x0DB0, 0x0076, 0, 0xFF00, 1, "MYSTIC LIGHT")


def _razer_frame(command: int, payload: bytes) -> bytes:
    frame = bytearray(91)
    frame[2] = 0x1F  # transaction ID for 1532:0287
    frame[6:9] = bytes((len(payload), 0x0F, command))
    frame[9:9 + len(payload)] = payload
    for b in frame[3:89]:
        frame[89] ^= b
    return bytes(frame)


def keyboard_reports(scene: Scene) -> list[bytes]:
    scene.validate()
    # The logical profile has 156 pixels; the wire matrix has 8 × 23 slots.
    # Both strips are numbered top to bottom in the editor. The right one is wired upwards.
    right = scene.rgb("right")
    right = b"".join(right[i:i + 3] for i in range(len(right) - 3, -1, -3))
    pixels = (scene.rgb("keys") + scene.rgb("left") + right).ljust(8 * 69, b"\0")
    frames = []
    for row in range(8):
        payload = bytes((0, 0, row, 0, 22)) + pixels[row * 69:(row + 1) * 69]
        frames.append(_razer_frame(3, payload))
    frames.append(_razer_frame(2, b"\0\0\x08" + bytes(9)))
    return frames


def case_reports(scene: Scene) -> list[bytes]:
    """Color data only. Requires the board to be in Direct mode already."""
    scene.validate()
    frames = []
    for group, port, zone in ((8, 0, "jaf"), (4, 0, "argb1"), (4, 1, "argb2"), (4, 2, "argb3")):
        head = bytes((0x51, 9, group, port, 0, 0, len(scene.colors[zone])))
        frames.append(head + scene.rgb(zone).ljust(720, b"\0"))
    return frames


def _check_board():
    # Other MSI controllers share this USB ID but use incompatible setup reports.
    if MAC:
        raise OSError("Управление MSI доступно только на ПК.")
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
        product = winreg.QueryValueEx(key, "BaseBoardProduct")[0]
    if product != "MAG X870 TOMAHAWK WIFI (MS-7E51)":
        raise OSError("MSI: неизвестная модель платы. Отправка отменена.")


def _read_setup(dev):
    data = bytes(dev.get_feature_report(0x50, 290))
    if (len(data) != 290 or data[0] != 0x50 or data[-1] != 0
            or any(mode not in (0x02, 0x09) for mode in data[1:65:16])):
        raise OSError("MSI: неизвестный ответ контроллера подсветки.")
    return data


def _ensure_direct(dev, scene):
    # MS-7E51: 18 rows of 16 bytes, then a flash-save flag that must stay zero.
    original = _read_setup(dev)
    setup = bytearray(original)
    for row, zone in enumerate(("argb1", "argb2", "argb3", "jaf")):
        start = 1 + row * 16
        setup[start] = 0x09
        setup[start + 13:start + 16] = bytes((0x03, 0x15, len(scene.colors[zone])))
    if setup == original:
        return
    if dev.send_feature_report(bytes(setup)) != len(setup):
        raise OSError("MSI: не удалось включить Direct.")
    sleep(0.05)
    if _read_setup(dev) != setup:
        raise OSError("MSI: плата не подтвердила режим Direct.")
    logging.info("MSI Direct restored; previous modes=%s", original[1:65:16].hex())


def _send_reports(dev, frames, delay):
    for frame in frames:
        if delay:
            sleep(delay)
        if dev.send_feature_report(frame) != len(frame):
            raise OSError("Неполная передача HID. Проверь подсветку устройства.")


class KeyboardStream:
    """Reuse only the verified lighting interface during animation."""

    def __init__(self):
        self.dev = None
        self.previous = None

    def close(self):
        self.previous = None
        if self.dev is not None:
            dev, self.dev = self.dev, None
            dev.close()

    def frame(self, scene):
        try:
            frames = keyboard_reports(scene)
            if self.dev is None:
                self.dev = RAZER.open()
            # A full first frame initializes every row, including the padding.
            # Only compare against a frame whose final apply report succeeded.
            rows = frames[:-1]
            if self.previous is not None:
                rows = [row for row, old in zip(rows, self.previous, strict=True) if row != old]
                if not rows:
                    return False
            _send_reports(self.dev, [*rows, frames[-1]], delay=0)
            self.previous = frames[:-1]
            return True
        except Exception:
            self.close()
            raise


def apply_scene(endpoint: Endpoint, scene: Scene, *, check_direct=True):
    if endpoint == RAZER:
        frames = keyboard_reports(scene)
    elif endpoint == MSI:
        frames = case_reports(scene)
        _check_board()
    else:
        raise ValueError("Неизвестное устройство")
    dev = endpoint.open()
    try:
        if endpoint == MSI and check_direct:
            _ensure_direct(dev, scene)
        _send_reports(dev, frames, 0.002)
    finally:
        dev.close()
