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
& $python -m andrewsha_light.ui.branding "$resources\service.ico" --service
if ($LASTEXITCODE) { throw 'Service icon generation failed' }
$common = @(
    '-m', 'PyInstaller', '--noconfirm', '--onedir', '--noupx', '--specpath', 'build',
    '--paths', '.', '--log-level', 'WARN',
    '--exclude-module', 'andrewsha_light.macos', '--distpath', "$resources\bundles"
)
& $python @common --name andrewsha-light-controller-service --icon "$resources\service.ico" `
    --version-file "$resources\controller-service.version.txt" --add-data "$mod\SmbusPIIX4.bin;." `
    --add-data "$mod\COPYING;." .\andrewsha_light\windows\service.py
if ($LASTEXITCODE) { throw 'Service build failed' }
& $python @common --windowed --name andrewsha-light-editor --icon "$resources\app.ico" `
    --version-file "$resources\editor.version.txt" .\andrewsha_light\__main__.py
if ($LASTEXITCODE) { throw 'Editor build failed' }

& $python -m tools.windows_bundle
if ($LASTEXITCODE) { throw 'Windows bundle assembly failed' }
