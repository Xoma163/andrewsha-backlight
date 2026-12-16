"""Darwin-specific preflight. Never seize the keyboard."""

import ctypes as ct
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
