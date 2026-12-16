#!/bin/bash
set -eu
app="$HOME/Applications/andrewsha-light.app/Contents/MacOS/andrewsha-light"
if [[ ! -x "$app" ]]; then
    app="/Applications/andrewsha-light.app/Contents/MacOS/andrewsha-light"
fi
if [[ ! -x "$app" ]]; then
    echo "Сначала перенеси andrewsha-light.app в «Программы»."
    exit 1
fi
"$app" --diagnose
