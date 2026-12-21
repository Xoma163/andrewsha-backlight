"""Darwin-specific preflight. Never seize the keyboard."""

import ctypes as ct
import re
from functools import lru_cache

import hid


@lru_cache(maxsize=1)
def _library():
    # Use the very same HIDAPI image as the Python extension, not a second Homebrew copy.
    lib = ct.CDLL(hid.__file__)
    lib.hid_init.argtypes = ()
    lib.hid_init.restype = ct.c_int
    lib.hid_darwin_set_open_exclusive.argtypes = (ct.c_int,)
    lib.hid_darwin_set_open_exclusive.restype = None
    lib.hid_darwin_get_open_exclusive.argtypes = ()
    lib.hid_darwin_get_open_exclusive.restype = ct.c_int
    return lib


def prepare_hid():
    try:
        lib = _library()
        if lib.hid_init() != 0:
            raise OSError("Не удалось запустить HIDAPI.")
        lib.hid_darwin_set_open_exclusive(0)
        if lib.hid_darwin_get_open_exclusive():
            raise OSError("HIDAPI не подтвердил совместный доступ к USB.")
    except AttributeError as e:
        raise OSError("Нет поддержки совместного доступа HIDAPI. Открытие отменено.") from e


def open_failure():
    # Read immediately: the next hid_init (including enumeration) clears this error.
    # Only expose the IOKit code, never a path or a raw device identifier.
    try:
        error = _library().hid_error
        error.argtypes = (ct.c_void_p,)
        error.restype = ct.c_wchar_p
        detail = error(None) or ""
    except (AttributeError, OSError, UnicodeError):
        detail = ""
    match = re.search(r"\(0x([0-9a-fA-F]{8})\)", detail)
    if not match:
        if "mach entry not found" in detail:
            return "После обнаружения USB-интерфейс исчез. Переподключи клавиатуру."
        return "Не удалось открыть USB-интерфейс. Проверь «Мониторинг ввода» и закрой другие программы подсветки."
    code = int(match[1], 16)
    if code in (0xE00002C1, 0xE00002E2):
        hint = "macOS отказала в доступе. Проверь «Мониторинг ввода» для andrewsha-light.app и перезапусти приложение."
    elif code in (0xE00002C5, 0xE00002D5):
        hint = "USB-интерфейс занят. Закрой другие программы управления клавиатурой."
    elif code in (0xE00002C0, 0xE00002D9):
        hint = "Клавиатура отключилась. Переподключи её к Mac."
    else:
        hint = "Не удалось открыть USB-интерфейс."
    return f"{hint} (IOKit 0x{code:08X})"


def diagnose():
    """Enumerate only. Exclude serial numbers, registry paths and other USB devices."""
    from ..hardware.devices import RAZER

    try:
        prepare_hid()
        print("HIDAPI: совместный доступ")
        print(RAZER.label)
        for d in hid.enumerate(RAZER.vid, RAZER.pid):
            print(f"  interface={d['interface_number']} page={d['usage_page']:#06x} usage={d['usage']:#04x}")
        RAZER.locate()
        print("  USB: найден")
    except OSError as e:
        print(e)
        return 1
    return 0
