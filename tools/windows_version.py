"""Generate the Russian Windows file properties used by Explorer and Task Manager."""

from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

from andrewsha_light import CONTROLLER_DESCRIPTION, CONTROLLER_TITLE, EDITOR_TITLE, __version__


def write_version(role, title, description):
    name = f"andrewsha-light-{role}"
    version = (*map(int, __version__.split(".")), 0)
    values = {
        "FileDescription": title,
        "ProductName": "andrewsha-light",
        "InternalName": name,
        "OriginalFilename": name + ".exe",
        "FileVersion": __version__,
        "ProductVersion": __version__,
        "Comments": description,
    }
    strings = [StringStruct(key, value) for key, value in values.items()]
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=version, prodvers=version),
        kids=[StringFileInfo([StringTable("041904B0", strings)]),
              VarFileInfo([VarStruct("Translation", [1049, 1200])])],
    )
    path = Path("build") / f"{role}.version.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(str(info), encoding="utf-8")


if __name__ == "__main__":
    write_version("editor", EDITOR_TITLE, "Редактирование профилей, настройка устройств и переключение по активному окну.")
    write_version("controller-service", CONTROLLER_TITLE, CONTROLLER_DESCRIPTION)
