"""Local JSON files and migration from the single-file profile collection."""

import json
import re
from datetime import datetime
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from unicodedata import normalize

from .profiles import parse_profiles, profile_data

MAX_JSON_BYTES = 32 * 1024 * 1024
JSON_SIZE_ERROR = "Размер файла JSON превышает 32 МиБ."


def read_json(path):
    if path.stat().st_size > MAX_JSON_BYTES:
        raise ValueError(JSON_SIZE_ERROR)
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Не удалось прочитать JSON: {path.name}") from error


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(obj, stream, ensure_ascii=False, indent=2)
        if tmp.stat().st_size > MAX_JSON_BYTES:
            raise ValueError(JSON_SIZE_ERROR)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def commit_files(files):
    """Replace changed files together, restoring their original bytes on failure."""
    originals = {path: path.read_bytes() if path.exists() else None for path in files}
    written = []
    try:
        for path, data in files.items():
            if data is None:
                path.unlink()
            else:
                write_json(path, data)
            written.append(path)
    except (OSError, ValueError, TypeError):
        for path in reversed(written):
            if originals[path] is None:
                path.unlink(missing_ok=True)
            else:
                tmp = path.with_suffix(".rollback")
                tmp.write_bytes(originals[path])
                tmp.replace(path)
        raise


def _profile_files(directory, scenes):
    # Keep the display name inside the document even when the filesystem rejects it.
    used = set()
    for order, (name, scene) in enumerate(scenes.items()):
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "_"
        if PureWindowsPath(stem + ".json").is_reserved():
            stem = "_" + stem
        candidate = stem
        number = 1
        while normalize("NFC", candidate).casefold() in used:
            number += 1
            candidate = f"{stem} ({number})"
        used.add(normalize("NFC", candidate).casefold())
        yield directory / (candidate + ".json"), {**profile_data({name: scene}), "order": order}


def _read_profiles(directory, paths=None):
    entries = []
    for path in sorted(directory.glob("*.json")):
        obj = read_json(path)
        scenes = parse_profiles(obj)
        order = obj.get("order", 2**31)
        if len(scenes) != 1 or type(order) is not int:
            raise ValueError(f"Ожидается один профиль в файле {path.name}")
        name, scene = next(iter(scenes.items()))
        entries.append((order, name, scene))
        if paths is not None:
            paths[name] = path
    entries.sort(key=lambda item: item[0])
    scenes = {name: scene for _, name, scene in entries}
    if len(scenes) != len(entries):
        raise ValueError("В папке profiles есть профили с одинаковыми именами.")
    return scenes


def load_profiles(directory: Path, *, migrate=False):
    scenes = _read_profiles(directory)
    legacy = directory.with_suffix(".json")
    if scenes or not legacy.is_file():
        return scenes
    scenes = parse_profiles(read_json(legacy))
    if migrate:
        # Publish the whole collection at once. A failed conversion keeps the source intact.
        with TemporaryDirectory(dir=directory.parent) as temp:
            staged = Path(temp) / "profiles"
            save_profiles(staged, scenes)
            if list(_read_profiles(staged).items()) != list(scenes.items()):
                raise ValueError("Не удалось проверить перенесённые профили.")
            if directory.exists():
                directory.rmdir()
            staged.rename(directory)
        backup = directory.parent / "backups"
        backup.mkdir(exist_ok=True)
        legacy.rename(backup / f"profiles-{datetime.now():%Y%m%d-%H%M%S-%f}.json")
    return scenes


def save_profiles(directory, scenes, previous=None, *, extra=None):
    if not scenes:
        raise ValueError("Нужен хотя бы один профиль.")
    paths = {}
    current = _read_profiles(directory, paths)
    if current and current != previous:
        raise ValueError("Профили на диске изменились. Перезапусти редактор перед сохранением.")
    old = {paths[name]: {**profile_data({name: scene}), "order": index}
           for index, (name, scene) in enumerate(current.items())}
    new = dict(_profile_files(directory, scenes))
    changes = {}
    for path, data in new.items():
        if path.exists():
            if path not in old:
                raise ValueError(f"Файл профиля уже существует: {path.name}")
            if data == old[path]:
                continue
        changes[path] = data
    for path in old.keys() - new.keys():
        if path.exists():
            changes[path] = None
    commit_files({**changes, **(extra or {})})
