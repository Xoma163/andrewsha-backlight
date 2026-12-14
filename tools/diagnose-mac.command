#!/bin/bash
set -eu
app="$HOME/Applications/andrewsha-light.app/Contents/MacOS/andrewsha-light"
if [[ ! -x "$app" ]]; then
    echo "Сначала запусти install-mac.command."
    exit 1
fi
"$app" --diagnose
