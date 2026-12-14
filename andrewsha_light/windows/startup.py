"""Manage only the editor's per-user shortcut. The SCM service is independent."""

import os
from pathlib import Path

import pywintypes
from win32com.client import Dispatch

from .. import EDITOR_TITLE


def shortcut():
    try:
        return Path(Dispatch("WScript.Shell").SpecialFolders("Startup")) / "andrewsha-light.lnk"
    except pywintypes.com_error as e:
        raise OSError("Не удалось открыть папку автозагрузки") from e


def installed_editor():
    return Path(os.environ["PROGRAMFILES"]) / "andrewsha-light/editor/andrewsha-light-editor.exe"


def set_startup(enabled):
    path = shortcut()
    exe = installed_editor()
    try:
        link = Dispatch("WScript.Shell").CreateShortcut(str(path))
        if path.exists() and Path(link.TargetPath) != exe:
            raise OSError("Ярлык автозагрузки указывает на другую программу")
        if not enabled:
            path.unlink(missing_ok=True)
            return
        if not exe.is_file():
            raise OSError("Сначала установи редактор в Program Files")
        link.TargetPath = str(exe)
        link.Description = EDITOR_TITLE
        link.WorkingDirectory = str(exe.parent)
        link.Arguments = "--tray"
        link.Save()
    except pywintypes.com_error as e:
        raise OSError("Не удалось обновить ярлык автозагрузки") from e
