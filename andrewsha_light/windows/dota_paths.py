"""Discover local Dota 2 installations without scanning entire drives."""

import re
import winreg
from contextlib import suppress
from pathlib import Path

DRIVES = (Path("C:/"), Path("D:/"), Path("E:/"))
GAME = Path("steamapps/common/dota 2 beta")
LAST_GAME = "dota-game.path"


def _steam_roots():
    for hive, subkey, value in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ):
        with suppress(OSError), winreg.OpenKey(hive, subkey) as key:
            path = winreg.QueryValueEx(key, value)[0]
            if isinstance(path, str):
                yield Path(path)
    for drive in DRIVES:
        for parent in ("", "Program Files", "Program Files (x86)", "Games", "Steam Games", "Игры"):
            for name in ("Steam", "SteamLibrary", "Steam Library", ""):
                yield drive / parent / name


def _local(path):
    return path.is_absolute() and len(path.drive) == 2 and "\0" not in str(path)


def _libraries():
    for root in dict.fromkeys(_steam_roots()):
        if not _local(root):
            continue
        yield root
        for relative in ("steamapps/libraryfolders.vdf", "config/libraryfolders.vdf"):
            with suppress(OSError):
                text = (root / relative).read_text(encoding="utf-8-sig", errors="replace")
                for path in re.findall(r'(?im)^\s*"(?:path|\d+)"\s*"([^"\r\n]+)"', text):
                    library = Path(path.replace("\\\\", "\\"))
                    if _local(library):
                        yield library


def is_game(path):
    return _local(path) and (path / "game/dota/cfg").is_dir()


def find_games(folder):
    candidates = []
    with suppress(OSError, UnicodeError):
        candidates.append(Path((folder / LAST_GAME).read_text(encoding="utf-8").strip()))
    candidates.extend(library / GAME for library in dict.fromkeys(_libraries()))
    games = []
    for game in dict.fromkeys(candidates):
        with suppress(OSError, RuntimeError):
            if is_game(game):
                resolved = game.resolve()
                if _local(resolved) and resolved not in games:
                    games.append(resolved)
    return games


def remember_game(folder, game):
    target = folder / LAST_GAME
    temp = target.with_suffix(".path.tmp")
    temp.write_text(str(game), encoding="utf-8")
    temp.replace(target)
