"""Manage only the editor's per-user shortcut. The SCM service is independent."""

import sys
from pathlib import Path

import pywintypes
from win32com.client import Dispatch

from .. import EDITOR_TITLE
from ..platforms import package_data_dir


def shortcut():
    try:
        return Path(Dispatch("WScript.Shell").SpecialFolders("Startup")) / "andrewsha-light.lnk"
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
        link = Dispatch("WScript.Shell").CreateShortcut(str(path))
        if path.exists() and Path(link.TargetPath) != exe:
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
        link.TargetPath = str(exe)
        link.Description = EDITOR_TITLE
        link.WorkingDirectory = str(exe.parent)
        link.Arguments = "--tray"
        link.Save()
    except pywintypes.com_error as e:
        raise OSError("Не удалось обновить ярлык автозагрузки") from e
