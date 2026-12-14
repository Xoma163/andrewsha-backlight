#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" != Darwin ]] || (( $(sw_vers -productVersion | cut -d. -f1) < 14 )); then
    echo "Нужна macOS 14 или новее."
    exit 1
fi
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=14.0
app="$HOME/Applications/andrewsha-light.app"
if pgrep -fx "$app/Contents/MacOS/andrewsha-light( .*)?" >/dev/null; then
    echo "Заверши andrewsha-light через строку меню и повтори установку."
    exit 1
fi
if [[ -e "$app" ]] && [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Contents/Info.plist")" != local.andrewsha.light ]]; then
    echo "Путь занят другим приложением: $app"
    exit 1
fi
work="$(mktemp -d "${TMPDIR:-/tmp}/andrewsha-light.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT
if ! command -v uv >/dev/null; then
    case "$(uname -m)" in
        arm64) arch=aarch64 ;;
        x86_64) arch=x86_64 ;;
        *) echo "Неизвестная архитектура Mac."; exit 1 ;;
    esac
    tool="uv-$arch-apple-darwin"
    release="https://github.com/astral-sh/uv/releases/download/0.10.0"
    echo "Скачиваю uv для сборки…"
    curl -fsSL --retry 2 "$release/$tool.tar.gz" -o "$work/uv.tar.gz"
    checksum="$(curl -fsSL --retry 2 "$release/$tool.tar.gz.sha256" | awk 'NR==1 {print $1}')"
    [[ "$checksum" == "$(shasum -a 256 "$work/uv.tar.gz" | awk '{print $1}')" ]] || {
        echo "Не совпала контрольная сумма uv."; exit 1;
    }
    tar -xzf "$work/uv.tar.gz" -C "$work" "$tool/uv"
    export PATH="$work/$tool:$PATH"
fi
echo "Подготавливаю Python и зависимости…"
export UV_PROJECT_ENVIRONMENT="$work/venv"
uv sync --locked --python 3.11 --managed-python
python="$work/venv/bin/python"
"$python" -m unittest discover -s tests -p 'test_mac.py'
echo "Собираю приложение…"
"$python" -m andrewsha_light.ui.branding "$work/app.icns"
"$python" -m PyInstaller --noconfirm --clean --onedir --windowed --noupx \
    --name andrewsha-light --icon "$work/app.icns" --osx-bundle-identifier local.andrewsha.light \
    --specpath "$work" --workpath "$work/build" --distpath "$work/dist" --paths "$PWD" \
    --collect-submodules objc --collect-submodules Foundation --collect-submodules AppKit \
    --exclude-module andrewsha_light.hardware.memory --exclude-module andrewsha_light.windows \
    --log-level WARN andrewsha_light/__main__.py
bundle="$work/dist/andrewsha-light.app"
codesign --force --deep --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
"$bundle/Contents/MacOS/andrewsha-light" --check-install
mkdir -p "$HOME/Applications"
"$python" -m tools.mac_seed
if [[ -e "$app" ]]; then
    backup="$HOME/Applications/andrewsha-light-$(date +%Y%m%d-%H%M%S).app"
    mv "$app" "$backup"
    echo "Предыдущая версия: $backup"
fi
if ! mv "$bundle" "$app"; then
    if [[ -n "${backup:-}" ]]; then mv "$backup" "$app"; fi
    exit 1
fi
echo "Установлено: $app"
open "$app"
