"""Darwin-specific preflight. Never seize a keyboard or send to an unidentified screen."""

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


def displays():
    cg = ct.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    ids = (ct.c_uint32 * 64)()
    count = ct.c_uint32()
    cg.CGGetOnlineDisplayList.argtypes = (ct.c_uint32, ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_uint32))
    cg.CGGetOnlineDisplayList.restype = ct.c_int32
    for fn in (cg.CGDisplayVendorNumber, cg.CGDisplayModelNumber):
        fn.argtypes = (ct.c_uint32,)
        fn.restype = ct.c_uint32
    if cg.CGGetOnlineDisplayList(len(ids), ids, ct.byref(count)) or count.value >= len(ids):
        raise OSError("Не удалось получить список мониторов macOS.")
    return [(cg.CGDisplayVendorNumber(i), cg.CGDisplayModelNumber(i)) for i in ids[:count.value]]


def check_display():
    # FI32Q EDID bytes 8..11: 1c 54 01 32. Vendor is big-endian, model is little-endian.
    if displays().count((0x1C54, 0x3201)) != 1:
        raise OSError("Нужен один AORUS FI32Q (GBT3201). Проверь подключение видео к Mac.")


def diagnose():
    """Enumerate only. Exclude serial numbers, registry paths and other USB devices."""
    from ..hardware.devices import RAZER
    from ..hardware.monitor import FI32Q

    ok = True
    try:
        prepare_hid()
        print("HIDAPI: совместный доступ")
    except OSError as e:
        print(e)
        return 1
    try:
        check_display()
        print("Видео: GBT3201")
    except OSError as e:
        print(e)
        ok = False
    for endpoint in (RAZER, FI32Q):
        print(endpoint.label)
        for d in hid.enumerate(endpoint.vid, endpoint.pid):
            print(f"  interface={d['interface_number']} page={d['usage_page']:#06x} usage={d['usage']:#04x}")
        try:
            endpoint.locate()
            print("  USB: найден")
        except OSError as e:
            print(e)
            ok = False
    return 0 if ok else 1
