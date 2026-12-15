"""Platform-specific locations and device availability shared by the GUI and engine."""

import os
import sys
from pathlib import Path

MAC = sys.platform == "darwin"
MAC_DEVICES = ("keyboard", "monitor")


def windows_local_dir():
    return Path(os.environ["LOCALAPPDATA"]) / "andrewsha-light"


def package_data_dir(package: Path):
    """An in-tree dist shares the source profiles; a standalone bundle carries its own."""
    if package.name.lower() == "dist" and (package.parent / "andrewsha_light/platforms.py").is_file():
        package = package.parent
    return package / "user"


def data_dir():
    if MAC:
        return Path.home() / "Library/Application Support/andrewsha-light"
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1] / "user"
    package = Path(sys.executable).parent
    installed = Path(os.environ["PROGRAMFILES"]) / "andrewsha-light"
    if package in (installed, installed / "editor"):
        # An installed editor can't write to Program Files. Older installations used LocalAppData.
        local = windows_local_dir()
        pointer = local / "user.path"
        if not pointer.exists():
            return local
        folder = Path(pointer.read_text(encoding="utf-8-sig").strip())
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError(f"Проверь путь к папке данных в {pointer}")
        return folder
    # Older ZIPs keep the editor one level below the BAT files.
    if package.name.casefold() == "andrewsha-light-editor" and not (package / "install-service.bat").is_file():
        package = package.parent
    return package_data_dir(package)


def shortcut_text(text):
    return text.replace("Ctrl", "Cmd") if MAC else text
