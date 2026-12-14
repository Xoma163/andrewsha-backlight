"""Package a fresh Windows build and a clean macOS installer for local distribution."""

import ast
import hashlib
import sys
import tomllib
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from andrewsha_light import __version__
from andrewsha_light.hardware.memory import MODULE_HASH
from tools.package_mac import package

DIST = Path("dist")
TAG = f"v{__version__}"
NAME = f"andrewsha-light-{TAG}"


def windows_files():
    # Read the two build manifests, never recurse into dist/ or package user data.
    for role in ("controller", "editor"):
        folder = f"andrewsha-light-{role}"
        manifest = Path("build") / folder / "COLLECT-00.toc"
        entries, = ast.literal_eval(manifest.read_text(encoding="utf-8"))
        for name, _, kind in entries:
            path = Path(name)
            if path.anchor or ".." in path.parts:
                raise ValueError(f"Invalid build path: {name}")
            if kind == "EXECUTABLE":
                allowed = name == folder + ".exe"
            else:
                allowed = path.suffix.lower() in {".dll", ".pyd", ".qm"} or name in {
                    "base_library.zip", "SmbusPIIX4.bin", "COPYING",
                }
                path = "_internal" / path
            if not allowed:
                raise ValueError(f"Unexpected build file: {name}")
            path = folder / path
            yield path.as_posix(), DIST / path
    for name in ("install-service.bat", "uninstall-service.bat", "tools/install.ps1"):
        yield name, Path(name)
    for name in ("README.md", "MACOS.md", "THIRD_PARTY.md"):
        yield name, Path(name)
    for name in ("LGPL-3.0.txt", "expat.txt", "zlib.txt"):
        yield "licenses/" + name, Path("tools/licenses") / name
    yield "licenses/Python.txt", Path(sys.base_prefix) / "LICENSE.txt"
    for project, source, target in (
        ("hidapi", "licenses/LICENSE-bsd.txt", "hidapi-BSD.txt"),
        ("hidapi", "licenses/LICENSE-gpl3.txt", "GPL-3.0.txt"),
        ("pywin32", "licenses/win32/License.txt", "pywin32.txt"),
        ("pywin32", "licenses/com/License.txt", "pywin32-com.txt"),
        ("pywin32", "licenses/pythonwin/License.txt", "PythonWin.txt"),
        ("pyinstaller", "licenses/COPYING.txt", "PyInstaller.txt"),
        ("packaging", "licenses/LICENSE.APACHE", "Apache-2.0.txt"),
    ):
        dist = distribution(project)
        item = next(f for f in dist.files if f.as_posix().endswith(".dist-info/" + source))
        yield "licenses/" + target, dist.locate_file(item)


def windows_zip(target):
    required = {
        "andrewsha-light-editor/andrewsha-light-editor.exe",
        "andrewsha-light-editor/_internal/PySide6/translations/qtbase_ru.qm",
        "andrewsha-light-controller/andrewsha-light-controller.exe",
        "andrewsha-light-controller/_internal/COPYING",
        "andrewsha-light-controller/_internal/SmbusPIIX4.bin",
    }
    with ZipFile(target, "w") as archive:
        for name, source in windows_files():
            data = source.read_bytes()
            if source.name == "SmbusPIIX4.bin" and hashlib.sha256(data).hexdigest() != MODULE_HASH:
                raise ValueError("Unexpected PawnIO module")
            archive.writestr(ZipInfo("andrewsha-light/" + name), data, compress_type=ZIP_DEFLATED)
            required.discard(name)
        if required:
            raise ValueError(f"Missing build files: {sorted(required)}")


def main():
    if tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] != __version__:
        raise ValueError("Version mismatch")
    release = DIST / "release" / TAG
    release.parent.mkdir(parents=True, exist_ok=True)
    if release.exists():
        raise FileExistsError(release)
    with TemporaryDirectory(dir=release.parent) as temp:
        folder = Path(temp) / TAG
        folder.mkdir()
        windows = folder / f"{NAME}-windows-x64.zip"
        mac = folder / f"{NAME}-macos.zip"
        windows_zip(windows)
        package(mac)
        checksums = []
        for path in (windows, mac):
            with ZipFile(path) as archive:
                if archive.testzip() or len(set(archive.namelist())) != len(archive.namelist()):
                    raise ValueError(f"Invalid ZIP: {path.name}")
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            checksums.append(f"{digest}  {path.name}\n")
        (folder / "SHA256SUMS.txt").write_text("".join(checksums), encoding="ascii", newline="\n")
        folder.rename(release)
    print(release)


if __name__ == "__main__":
    main()
