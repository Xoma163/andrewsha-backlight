"""On-demand GitHub releases. Only an installed distribution may replace itself."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from io import BytesIO
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

from ..platforms import MAC, package_data_dir
from ..release_info import BUILD, REPOSITORY

EDITOR = "andrewsha-light-editor.exe"
SERVICE = "andrewsha-light-controller-service.exe"
MANIFEST = "tools/controller.sha256"
WINDOWS_FILES = {EDITOR, SERVICE, MANIFEST, "tools/install.ps1", "tools/update.ps1", "README.md",
                 "install-service.bat", "uninstall-service.bat", "_internal/python311.dll",
                 "_internal/base_library.zip", "_internal/SmbusPIIX4.bin"}
MAC_FILES = {"tools/install-mac.command", "andrewsha_light/release_info.py", "pyproject.toml", "uv.lock"}
MAC_APP = Path.home() / "Applications/andrewsha-light.app"


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(("https://github.com/", "https://release-assets.githubusercontent.com/",
                                  "https://objects.githubusercontent.com/")):
            raise ValueError("Неизвестный адрес загрузки обновления.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(url, limit):
    request = Request(url, headers={"User-Agent": "andrewsha-light"})
    with build_opener(ReleaseRedirect).open(request, timeout=20) as response:
        content = response.read(limit + 1)
        if len(content) > limit:
            raise ValueError("Превышен размер файла обновления.")
        return content


def latest():
    if not REPOSITORY:
        raise ValueError("В этой сборке не задан репозиторий обновлений.")
    try:
        data = json.loads(_read(f"https://api.github.com/repos/{REPOSITORY}/releases/latest", 1024 * 1024))
    except HTTPError as error:
        if error.code == 404:
            return 0
        raise
    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not re.fullmatch(r"build-[1-9][0-9]{0,11}", tag):
        raise ValueError("Неизвестный формат выпуска на GitHub.")
    return int(tag[6:])


def installation():
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    if MAC:
        return MAC_APP if exe == MAC_APP / "Contents/MacOS/andrewsha-light" else None
    root = exe.parent
    if (exe.name == EDITOR and package_data_dir(root) == root / "user"
            and (root / "tools/update.ps1").is_file() and (root / MANIFEST).is_file()
            and root != Path(os.environ["PROGRAMFILES"]) / "andrewsha-light"):
        return root
    return None


def _extract(archive, stage, mac):
    prefix = "andrewsha-light-mac/" if mac else "andrewsha-light/"
    required = MAC_FILES if mac else WINDOWS_FILES
    seen = set()
    size = 0
    for item in archive.infolist():
        name = item.filename.removeprefix(prefix)
        parts = name.split("/")
        size += item.file_size
        if (name == item.filename or item.orig_filename != item.filename or "\\" in name
                or any(not re.fullmatch(r"[\w.-]+", part) or part.endswith(".")
                       or PureWindowsPath(part).is_reserved() for part in parts)
                or stat.S_ISLNK(item.external_attr >> 16) or name.casefold() in seen
                or len(seen) >= 3000 or size > 512 * 1024**2):
            raise ValueError("Недопустимая запись в архиве обновления.")
        if mac:
            allowed = (parts[0] in {"andrewsha_light", "tools", "tests"}
                       or name in required | {"MACOS.md", "THIRD_PARTY.md"})
        else:
            allowed = parts[0] == "_internal" or name in required
        if not allowed:
            raise ValueError("Лишний файл в архиве обновления.")
        seen.add(name.casefold())
        path = stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(item) as source, path.open("xb") as target:
            shutil.copyfileobj(source, target)
    if not all((stage / name).is_file() for name in required):
        raise ValueError("В архиве отсутствуют файлы приложения.")


def prepare(build, root):
    if not REPOSITORY or type(build) is not int or build <= BUILD:
        raise ValueError("Неверный номер сборки.")
    tag = f"build-{build}"
    platform = "macos" if MAC else "windows-x64"
    name = f"andrewsha-light-{tag}-{platform}.zip"
    base = f"https://github.com/{REPOSITORY}/releases/download/{tag}/"
    lines = _read(base + "SHA256SUMS.txt", 16384).decode("ascii").splitlines()
    if not lines or lines[0] != f"# {tag}":
        raise ValueError("Контрольные суммы от другой сборки.")
    data = _read(base + name, 150 * 1024**2)
    expected = f"{hashlib.sha256(data).hexdigest()}  {name}"
    if [line for line in lines if line.endswith(" " + name)] != [expected]:
        raise ValueError("Не совпала контрольная сумма SHA-256.")
    work = TemporaryDirectory(prefix=".light-update-", dir=None if MAC else root)
    try:
        with ZipFile(BytesIO(data)) as archive:
            _extract(archive, Path(work.name) / "new", MAC)
        return work
    except Exception:
        work.cleanup()
        raise


def launch(work, root, build):
    """Hand off only after the user accepts. Helpers wait for the editor to exit."""
    if installation() != root or root is None:
        raise ValueError("Запусти установленную версию приложения.")
    original = Path(work.name)
    folder = original.with_name(original.name + "-ready")
    original.rename(folder)
    try:
        _start_helper(folder, root, build)
    except Exception:
        folder.rename(original)
        raise
    finally:
        work.cleanup()


def _start_helper(folder, root, build):
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if MAC:
        script = """
        for i in {1..60}; do kill -0 "$1" 2>/dev/null || break; sleep 1; done
        if kill -0 "$1" 2>/dev/null; then exit 1; fi
        cd "$2/new" || exit 1
        if ! /bin/bash tools/install-mac.command; then
            /usr/bin/open "$3"
            /usr/bin/osascript -e 'display alert "Не удалось обновить приложение. Проверь update.log."'
        fi
        cd / && rm -rf -- "$2"
        """
        with (Path.home() / "Library/Application Support/andrewsha-light/update.log").open("wb") as log:
            subprocess.Popen(["/bin/bash", "-c", script, "update", str(os.getpid()), str(folder), str(root)],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
    else:
        helper = folder / "update.ps1"
        shutil.copyfile(root / "tools/update.ps1", helper)
        manifest = hashlib.sha256((folder / "new" / MANIFEST).read_bytes()).hexdigest()
        shell = Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.Popen([str(shell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper),
                          str(os.getpid()), str(build), manifest], cwd=root,
                          creationflags=subprocess.CREATE_NO_WINDOW, env=env)
