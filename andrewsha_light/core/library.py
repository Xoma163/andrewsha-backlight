"""Portable profile collections and staged edits for the settings dialog."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .automation import Settings
from .profiles import HEX, import_orp, parse_profiles, profile_data, valid_profile_name
from .storage import commit_files, read_json, save_profiles, write_json


class Library:
    def __init__(self, scenes, settings, recent):
        self.scenes = dict(scenes)
        self.settings = deepcopy(settings)
        self.recent = list(recent)
        self.restored = False

    def import_profiles(self, path):
        incoming = ({path.stem: import_orp(path)} if path.suffix.lower() == ".orp"
                    else parse_profiles(read_json(path)))
        taken = {name.casefold() for name in self.scenes}
        for name, scene in incoming.items():
            name = name.strip()[:48].rstrip()
            if not valid_profile_name(name):
                name = "Импортированный профиль"
            candidate = name
            number = 1
            while candidate.casefold() in taken:
                number += 1
                suffix = f" ({number})"
                candidate = name[:48 - len(suffix)].rstrip() + suffix
            self.scenes[candidate] = scene
            taken.add(candidate.casefold())
        return len(incoming)

    def backup(self, path):
        write_json(path, {"backup": 1, "profiles": profile_data(self.scenes),
                          "settings": asdict(self.settings), "recent": self.recent})

    def restore(self, path):
        data = read_json(path)
        if data["backup"] != 1:
            raise ValueError("Неизвестный формат резервной копии")
        scenes = parse_profiles(data["profiles"])
        settings = Settings.parse(data["settings"], scenes)
        recent = data["recent"]
        if not isinstance(recent, list) or len(recent) > 10 or not all(HEX.fullmatch(c) for c in recent):
            raise ValueError("Неверная история цветов")
        self.scenes, self.settings, self.recent = scenes, settings, recent
        self.restored = True

    def commit(self, folder: Path, previous):
        files = {folder / "automation.json": asdict(self.settings)}
        if self.recent != previous.recent or self.restored:
            files[folder / "recent-colors.json"] = self.recent
        if self.restored:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            previous.backup(folder / "backups" / f"before-restore-{stamp}.json")

        if self.scenes != previous.scenes or self.restored:
            save_profiles(folder / "profiles", self.scenes, previous.scenes, extra=files)
        else:
            commit_files(files)
