"""Exercise the published ZIP with the real updater on an isolated macOS runner."""

import hashlib
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from andrewsha_light.core import updates
from andrewsha_light.release_info import BUILD


def verify(folder, extracted):
    data = (folder / updates.MAC_ZIP).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    sums = f"# build-{BUILD}\n{digest}  {updates.MAC_ZIP}\n".encode()
    with ZipFile(folder / f"andrewsha-light-build-{BUILD}-macos.zip") as archive:
        script = archive.read("andrewsha-light-mac/tools/install-mac.command")
        assert digest.encode() in script
        subprocess.run(["/bin/bash", "-n"], input=script, check=True)
    with TemporaryDirectory() as tmp, patch.object(updates, "BUILD", BUILD - 1):
        app = Path(tmp) / extracted.name
        subprocess.run(["ditto", extracted, app], check=True)
        marker = app / "previous"
        marker.touch()
        with patch.object(updates, "_read", side_effect=[sums, data]), updates.prepare(BUILD, app) as work:
            helper = app / "Contents/Resources/update-mac.sh"
            # Simulate a launch failure, then a successful restart. Never start the USB controller.
            subprocess.run(["/bin/bash", "-c", """
                source "$1"
                open() { return 1; }
                if replace_app "$2" "$3"; then exit 1; fi
                test -f "$2/previous"
                open() { return 0; }
                sleep() { :; }
                if replace_app "$2" "$3"; then exit 1; fi
                test -f previous.app/previous || exit 1
                mv "$2" new/ && mv previous.app "$2" || exit 1
                open() { test "$4" = "--update-ready" && touch started; }
                replace_app "$2" "$3" || exit 1
                test ! -e "$2/previous"
                codesign --verify --deep --strict "$2"
                "$2/Contents/MacOS/andrewsha-light" --check-install
            """, "upgrade", helper, app, str(BUILD)], cwd=work, check=True, timeout=120)


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
