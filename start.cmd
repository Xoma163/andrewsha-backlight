@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Run uv sync --frozen --python 3.11 first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m andrewsha_light
