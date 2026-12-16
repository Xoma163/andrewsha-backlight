#!/bin/bash
set -euo pipefail
python="$1"
work="$2"
target="${3:-$(uname -m)}"
export MACOSX_DEPLOYMENT_TARGET=14.0
if [[ "$target" == universal2 ]]; then
    "$python" -m tools.mac_release hid "$work"
fi
"$python" -m andrewsha_light.ui.branding "$work/app.icns"
"$python" -m PyInstaller --noconfirm --clean --onedir --windowed --noupx \
    --name andrewsha-light --icon "$work/app.icns" --osx-bundle-identifier local.andrewsha.light \
    --specpath "$work" --workpath "$work/build" --distpath "$work/dist" --paths "$PWD" \
    --target-arch "$target" \
    --collect-submodules objc --collect-submodules Foundation --collect-submodules AppKit \
    --exclude-module andrewsha_light.hardware.memory --exclude-module andrewsha_light.hardware.monitor \
    --exclude-module andrewsha_light.windows \
    --log-level WARN andrewsha_light/__main__.py
bundle="$work/dist/andrewsha-light.app"
"$python" -m tools.mac_release metadata "$bundle"
codesign --force --deep --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
"$bundle/Contents/MacOS/andrewsha-light" --check-install
