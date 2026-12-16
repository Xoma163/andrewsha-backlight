"""Prepare universal HIDAPI, bundle metadata and the build-2 update bridge."""

import hashlib
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tomllib
from importlib.metadata import distribution
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from andrewsha_light import __version__
from andrewsha_light.core.updates import MAC_ZIP
from andrewsha_light.release_info import BUILD, REPOSITORY


def universal_hid(work):
    import hid

    extension = Path(hid.__file__)
    packages = tomllib.loads(Path("uv.lock").read_text())["package"]
    wheels = next(p["wheels"] for p in packages if p["name"] == "hidapi")
    slices = []
    for arch in ("arm64", "x86_64"):
        wheel = next(w for w in wheels if "-cp311-cp311-macosx" in w["url"] and w["url"].endswith(f"_{arch}.whl"))
        with urlopen(wheel["url"], timeout=45) as response:
            data = response.read()
        if "sha256:" + hashlib.sha256(data).hexdigest() != wheel["hash"]:
            raise ValueError(f"Unexpected hidapi wheel: {arch}")
        with ZipFile(BytesIO(data)) as archive:
            path = work / f"hid-{arch}.so"
            path.write_bytes(archive.read(extension.name))
            slices.append(path)
    # Replace the venv entry, never modify a hard-linked uv cache file in place.
    merged = extension.with_suffix(".universal")
    subprocess.run(["lipo", "-create", *slices, "-output", merged], check=True)
    subprocess.run(["lipo", merged, "-verify_arch", "arm64", "x86_64"], check=True)
    merged.replace(extension)


def metadata(bundle):
    contents = bundle / "Contents"
    plist = contents / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(CFBundleVersion=str(BUILD), CFBundleShortVersionString=__version__, LSMinimumSystemVersion="14.0")
    plist.write_bytes(plistlib.dumps(info))
    resources = contents / "Resources"
    shutil.copyfile("tools/update-mac.sh", resources / "update-mac.sh")
    licenses = resources / "licenses"
    shutil.copytree("tools/licenses", licenses, dirs_exist_ok=True)
    shutil.copy("THIRD_PARTY.md", licenses)
    shutil.copy(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", licenses / "Python.txt")
    for project in ("hidapi", "pyinstaller", "packaging", "pyobjc-core", "pyobjc-framework-Cocoa"):
        dist = distribution(project)
        for item in dist.files:
            if ".dist-info/licenses/" in item.as_posix():
                shutil.copy(dist.locate_file(item), licenses / f"{project}-{item.name}")


def bridge(folder):
    """Old editors require the installer layout. Download the same signed app, without uv."""
    digest = hashlib.sha256((folder / MAC_ZIP).read_bytes()).hexdigest()
    script = f"""#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
source tools/update-mac.sh
app="$HOME/Applications/andrewsha-light.app"
work=$(mktemp -d "$HOME/Applications/.light-update-XXXXXXXX")
cd "$work"
trap 'if [[ ! -e previous.app ]]; then cd / && rm -rf -- "$work"; fi' EXIT
curl -fsSL --retry 2 'https://github.com/{REPOSITORY}/releases/download/build-{BUILD}/{MAC_ZIP}' -o app.zip
echo '{digest}  app.zip' | shasum -a 256 -c -
ditto -x -k app.zip new
replace_app "$app" {BUILD}
"""
    prefix = "andrewsha-light-mac/"
    with ZipFile(folder / f"andrewsha-light-build-{BUILD}-macos.zip", "w", ZIP_DEFLATED) as archive:
        archive.writestr(prefix + "tools/install-mac.command", script)
        for name in ("tools/update-mac.sh", "pyproject.toml", "uv.lock", "andrewsha_light/release_info.py"):
            archive.write(name, prefix + name)


if __name__ == "__main__":
    {"hid": universal_hid, "metadata": metadata, "bridge": bridge}[sys.argv[1]](Path(sys.argv[2]))
