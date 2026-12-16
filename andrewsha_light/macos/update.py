"""Stage a signed macOS application without following links from the ZIP."""

import os
import plistlib
import shutil
import stat
import subprocess
from pathlib import PurePosixPath

APP = "andrewsha-light.app"


def extract_app(archive, stage, build):
    stage.mkdir()
    app = stage / APP
    seen = set()
    links = []
    size = 0
    for item in archive.infolist():
        name = item.filename.removesuffix("/")
        parts = name.split("/")
        mode = item.external_attr >> 16
        size += item.file_size
        if (parts[0] != APP or (len(parts) > 1 and parts[1] != "Contents")
                or item.orig_filename != item.filename or "\\" in name
                or any(p in {"", ".", ".."} for p in parts)
                or name.casefold() in seen or len(seen) >= 15000 or size > 1024**3):
            raise ValueError("Недопустимая запись в архиве macOS.")
        seen.add(name.casefold())
        path = stage / name
        if item.is_dir():
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if stat.S_ISLNK(mode):
            if item.file_size > 4096:
                raise ValueError("Слишком длинная ссылка в архиве macOS.")
            target = archive.read(item).decode("utf-8")
            if not target or PurePosixPath(target).is_absolute():
                raise ValueError("Недопустимая ссылка в архиве macOS.")
            links.append((path, target))
        elif stat.S_ISREG(mode) or not stat.S_IFMT(mode):
            with archive.open(item) as source, path.open("xb") as dest:
                shutil.copyfileobj(source, dest)
            path.chmod(0o755 if mode & 0o111 else 0o644)
        else:
            raise ValueError("Неизвестный тип файла в архиве macOS.")

    # PyInstaller cross-links Frameworks and Resources. Finish all writes before creating links.
    for path, target in links:
        path.symlink_to(target)
    for path, _ in links:
        if not path.resolve().is_relative_to(app.resolve()) or not path.exists():
            raise ValueError("Ссылка ведёт за пределы приложения или повреждена.")
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    exe = app / "Contents/MacOS/andrewsha-light"
    if (info.get("CFBundleIdentifier") != "local.andrewsha.light"
            or info.get("CFBundleVersion") != str(build)
            or info.get("CFBundleExecutable") != exe.name or not os.access(exe, os.X_OK)
            or not (app / "Contents/Resources/update-mac.sh").is_file()):
        raise ValueError("Неверное приложение или номер сборки macOS.")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True, timeout=60)
