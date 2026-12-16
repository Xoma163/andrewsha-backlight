"""Manage only the editor's per-user shortcut. The SCM service is independent."""

import sys
from pathlib import Path

import pythoncom
import pywintypes
from win32com.shell import shell, shellcon

from .. import EDITOR_TITLE
from ..platforms import package_data_dir


def shortcut():
    try:
        return Path(shell.SHGetSpecialFolderPath(0, shellcon.CSIDL_STARTUP, False)) / "andrewsha-light.lnk"
    except pywintypes.com_error as e:
        raise OSError("Не удалось открыть папку автозагрузки") from e


def _editor_link():
    # Windows expands short (8.3) paths when it reads a saved shortcut.
    exe = Path(sys.executable).resolve()
    if not getattr(sys, "frozen", False) or package_data_dir(exe.parent).parent != exe.parent:
        raise OSError("Настрой автозапуск в рабочей копии редактора, а не в тестовой сборке.")
    if not exe.is_file():
        raise OSError("Файл редактора не найден. Запусти его из новой папки.")
    path = shortcut()
    try:
        # Use the Unicode shell interface for paths outside the system code page.
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                          shell.IID_IShellLinkW)
        if path.exists():
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
            if Path(link.GetPath(0)[0]) != exe:
                raise OSError("Ярлык автозагрузки указывает на другую программу или копию редактора.")
    except pywintypes.com_error as e:
        raise OSError("Не удалось прочитать ярлык автозагрузки") from e
    return path, link, exe


def startup_enabled():
    path, _, _ = _editor_link()
    return path.is_file()


def set_startup(enabled):
    path, link, exe = _editor_link()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    try:
        link.SetPath(str(exe))
        link.SetDescription(EDITOR_TITLE)
        link.SetWorkingDirectory(str(exe.parent))
        link.SetArguments("--tray")
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
    except pywintypes.com_error as e:
        raise OSError("Не удалось обновить ярлык автозагрузки") from e
