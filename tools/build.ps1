$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
uv sync --frozen --python 3.11
if ($LASTEXITCODE) { throw 'uv sync failed' }
$python = '.\.venv\Scripts\python.exe'
$mod = "$env:LOCALAPPDATA\andrewsha-light\modules\0.2.12"
if ((Get-FileHash "$mod\SmbusPIIX4.bin").Hash -ne '91f9b4b1c39e3d399ce48477a89d8f6bd3e58a2241064a4daec3a1513dff56e5') {
    throw 'Unexpected PawnIO module'
}
& $python -m tools.windows_version
if ($LASTEXITCODE) { throw 'Version resource generation failed' }
$resources = (Resolve-Path .\build).Path
& $python -m andrewsha_light.ui.branding "$resources\app.ico"
if ($LASTEXITCODE) { throw 'Icon generation failed' }
$common = @(
    '-m', 'PyInstaller', '--noconfirm', '--onedir', '--noupx', '--specpath', 'build',
    '--paths', '.', '--icon', "$resources\app.ico", '--log-level', 'WARN',
    '--exclude-module', 'andrewsha_light.macos'
)
& $python @common --name andrewsha-light-controller --version-file "$resources\controller.version.txt" --add-data "$mod\SmbusPIIX4.bin;." --add-data "$mod\COPYING;." .\andrewsha_light\windows\service.py
if ($LASTEXITCODE) { throw 'Service build failed' }
& $python @common --windowed --name andrewsha-light-editor --version-file "$resources\editor.version.txt" .\andrewsha_light\__main__.py
if ($LASTEXITCODE) { throw 'Editor build failed' }
New-Item -ItemType Directory -Force -Path '.\dist\tools' | Out-Null
Copy-Item -LiteralPath '.\install-service.bat', '.\uninstall-service.bat' -Destination '.\dist'
Copy-Item -LiteralPath '.\tools\install.ps1' -Destination '.\dist\tools'
