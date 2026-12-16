#!/bin/bash
# Run from a private staging directory on the same volume as the installed app.
set -eu

replace_app() {
    local app="$1" build="$2" new="$PWD/new/andrewsha-light.app"
    local exe="Contents/MacOS/andrewsha-light"
    [[ -d "$app" && ! -L "$app" && ! -e previous.app && -x "$new/$exe" ]] || return 1
    for bundle in "$app" "$new"; do
        [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$bundle/Contents/Info.plist")" == local.andrewsha.light ]] || return 1
    done
    [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$new/Contents/Info.plist")" == "$build" ]] || return 1
    /usr/bin/codesign --verify --deep --strict "$new" || return 1
    mv "$app" previous.app || return 1
    if mv "$new" "$app"; then
        if "$app/$exe" --check-update "$build" && open "$app"; then
            rm -rf previous.app
            return 0
        fi
        mv "$app" "$new" || return 1
    fi
    mv previous.app "$app" || return 1
    return 1
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    export PATH=/usr/bin:/bin:/usr/sbin:/sbin
    work="$PWD"
    [[ "$work" == "${2%/*}"/.light-update-* && "$2" == */andrewsha-light.app ]] || exit 1
    for i in {1..60}; do kill -0 "$1" 2>/dev/null || break; sleep 1; done
    if ! kill -0 "$1" 2>/dev/null; then
        if ! replace_app "$2" "$3"; then
            [[ ! -d "$2" ]] || open "$2" || true
            /usr/bin/osascript -e 'display alert "Не удалось обновить приложение. Проверь update.log."' || true
        fi
    fi
    if [[ ! -e previous.app ]]; then cd / && rm -rf -- "$work"; fi
fi
