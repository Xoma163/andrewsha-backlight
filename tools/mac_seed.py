"""Seed a fresh Mac installation from a personal transfer. Keep existing libraries intact."""

from dataclasses import asdict
from pathlib import Path

from andrewsha_light.core.automation import Settings
from andrewsha_light.core.profiles import parse_profiles
from andrewsha_light.core.storage import read_json, save_profiles
from andrewsha_light.platforms import data_dir


def seed(folder, source):
    if not source.is_file():
        return
    if any((folder / name).exists() for name in ("profiles", "profiles.json", "automation.json", "recent-colors.json")):
        print("На Mac уже есть настройки. Для добавления профилей импортируй my-profiles.json в редакторе.")
        return
    scenes = parse_profiles(read_json(source))
    # The packager puts the selected profile first. Only colors and effects travel with it.
    settings = Settings(next(iter(scenes)))
    settings.output.devices.update(case=False, memory=False, monitor=False)
    save_profiles(folder / "profiles", scenes, extra={folder / "automation.json": asdict(settings)})
    print(f"Перенесено профилей: {len(scenes)}.")


if __name__ == "__main__":
    seed(data_dir(), Path("my-profiles.json"))
