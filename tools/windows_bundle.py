"""Assemble two onedir builds with a shared runtime and a standalone service file list."""

import ast
import hashlib
import shutil
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

BUILD = Path("build")
DIST = Path("dist")
MANIFEST = Path("tools/controller.sha256")
SERVICE_EXE = Path("andrewsha-light-controller-service.exe")
SUPPORT = {
    Path("install-service.bat"): Path("install-service.bat"),
    Path("uninstall-service.bat"): Path("uninstall-service.bat"),
    Path("tools/install.ps1"): Path("tools/install.ps1"),
    Path("tools/update.ps1"): Path("tools/update.ps1"),
    Path("README.md"): Path("tools/README.windows.md"),
}


def collected(role):
    folder = SERVICE_EXE.stem if role == "controller" else f"andrewsha-light-{role}"
    manifest = BUILD / folder / "COLLECT-00.toc"
    entries, = ast.literal_eval(manifest.read_text(encoding="utf-8"))
    files = {}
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
        if not allowed or path in files:
            raise ValueError(f"Unexpected build file: {name}")
        files[path] = BUILD / "bundles" / folder / path
    if Path(folder + ".exe") not in files or Path("_internal/python311.dll") not in files:
        raise ValueError(f"Incomplete build: {folder}")
    return files


def same_file(left, right):
    if left.read_bytes() == right.read_bytes():
        return True
    if left.name != "base_library.zip":
        return False
    # ZIP ordering and timestamps can differ. Every module must have the same bytes.
    with ZipFile(left) as a, ZipFile(right) as b:
        names = set(a.namelist())
        return (len(names) == len(a.namelist()) == len(b.namelist())
                and names == set(b.namelist()) and all(a.read(n) == b.read(n) for n in names))


def service_manifest(folder, files):
    lines = []
    for path in sorted(files):
        digest = hashlib.sha256((folder / path).read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.as_posix()}\n")
    return "".join(lines).encode("ascii")


def package_paths():
    """Only distribute files originating from the build manifests, never the entire dist tree."""
    controller = collected("controller")
    if (DIST / MANIFEST).read_bytes() != service_manifest(DIST, controller):
        raise ValueError("Controller files have changed since the build")
    return sorted({*controller, *collected("editor"), *SUPPORT, MANIFEST})


def publish(stage, controller):
    # Replace only generated files. Keep releases, personal exports and user data intact.
    targets = [Path("_internal"), *SUPPORT, MANIFEST, SERVICE_EXE, Path("andrewsha-light-editor.exe")]
    legacy = Path("andrewsha-light-controller")
    old_exe = legacy.with_suffix(".exe")
    for path in [*targets, legacy, old_exe, Path("tools")]:
        target = DIST / path
        if target.exists() and target.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Unexpected link: {target}")
    runtime = DIST / "_internal"
    if runtime.exists() and not (runtime / "python311.dll").is_file():
        raise ValueError("Unexpected dist/_internal directory")
    if (DIST / legacy).exists():
        old = DIST / legacy
        expected = (set(controller) - {SERVICE_EXE}) | {old_exe}
        if {p.relative_to(old) for p in old.rglob("*") if p.is_file()} != expected:
            raise ValueError(f"Check unexpected contents in {old} before rebuilding")
        targets.append(legacy)
    if (DIST / old_exe).exists():
        if service_manifest(DIST, [old_exe]) not in (DIST / MANIFEST).read_bytes().splitlines(keepends=True):
            raise ValueError(f"Check unexpected {old_exe} before rebuilding")
        targets.append(old_exe)
    previous = stage.parent / "previous"
    moved = []
    installed = []
    try:
        for path in targets:
            target = DIST / path
            target.parent.mkdir(exist_ok=True)
            if target.exists():
                (previous / path).parent.mkdir(parents=True, exist_ok=True)
                target.rename(previous / path)
                moved.append(path)
            if path not in (legacy, old_exe):
                (stage / path).rename(target)
                installed.append(path)
    except OSError:
        for path in reversed(installed):
            (DIST / path).rename(stage / path)
        for path in reversed(moved):
            (previous / path).rename(DIST / path)
        raise


def assemble():
    controller = collected("controller")
    editor = collected("editor")
    shared = controller.keys() & editor.keys()
    for path in shared:
        if not same_file(controller[path], editor[path]):
            raise ValueError(f"Incompatible dependency: {path}")
    DIST.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=DIST) as temp:
        stage = Path(temp) / "new"
        for path, source in (editor | controller | SUPPORT).items():
            target = stage / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        (stage / MANIFEST).write_bytes(service_manifest(stage, controller))
        publish(stage, controller)
    print(f"Shared files: {len(shared)}. Service files: {len(controller)}.")


if __name__ == "__main__":
    assemble()
