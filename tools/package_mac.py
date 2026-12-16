"""Build a transfer ZIP on Windows, optionally including saved scenes, never system settings."""

import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from andrewsha_light.core.automation import Settings
from andrewsha_light.core.profiles import profile_data
from andrewsha_light.core.storage import load_profiles
from andrewsha_light.platforms import data_dir


def package(target, profiles=None):
    def add(name, data):
        info = ZipInfo("andrewsha-light-mac/" + name)
        info.create_system = 3
        info.external_attr = (0o100755 if name.endswith(".command") else 0o100644) << 16
        archive.writestr(info, data.replace(b"\r\n", b"\n"), compress_type=ZIP_DEFLATED)

    target.parent.mkdir(exist_ok=True, parents=True)
    tmp = target.with_suffix(".tmp")
    with ZipFile(tmp, "w") as archive:
        for name in ("pyproject.toml", "uv.lock", "MACOS.md", "THIRD_PARTY.md", "tools/install-mac.command",
                     "tools/diagnose-mac.command", "tools/mac_seed.py", "tests/test_mac.py",
                     "tools/build-mac.sh", "tools/update-mac.sh", "tools/mac_release.py"):
            add(name, Path(name).read_bytes())
        for path in sorted(Path("tools/licenses").glob("*.txt")):
            add(path.as_posix(), path.read_bytes())
        for path in sorted(Path("andrewsha_light").rglob("*.py")):
            if "windows" not in path.parts and path.name not in {"memory.py", "monitor.py"}:
                add(path.as_posix(), path.read_bytes())
        if profiles:
            scenes = load_profiles(profiles / "profiles")
            if not scenes:
                raise ValueError("Нет сохранённых профилей для переноса.")
            settings = Settings.load(profiles / "automation.json", scenes)
            ordered = {settings.default: scenes[settings.default], **scenes}
            add("my-profiles.json", json.dumps(profile_data(ordered), ensure_ascii=False).encode("utf-8"))
    tmp.replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--personal", action="store_true")
    args = parser.parse_args()
    output = Path("dist") / ("andrewsha-light-mac-personal.zip" if args.personal else "andrewsha-light-mac.zip")
    package(output, data_dir() if args.personal else None)
    print(output.resolve())
