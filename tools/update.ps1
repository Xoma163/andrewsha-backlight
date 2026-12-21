param(
    [Parameter(Mandatory)][int]$EditorPid,
    [Parameter(Mandatory)][long]$Build,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ManifestHash
)

# Never elevate the portable file swap or restart the editor as another user.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$stage = Join-Path $PSScriptRoot 'new'
$previous = Join-Path $PSScriptRoot 'previous'
$exe = 'andrewsha-light-editor.exe'
$serviceExe = 'andrewsha-light-controller-service.exe'
$parts = @('_internal', 'tools\controller.sha256', 'tools\install.ps1', 'tools\update.ps1',
           'install-service.bat', 'uninstall-service.bat', 'README.md', $serviceExe, $exe)

function Update-Controller {
    $name = 'AndrewshaLight'
    $registered = Get-CimInstance Win32_Service -Filter "Name='$name'"
    if (!$registered) { return }
    $folder = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'andrewsha-light\service'
    $manifest = "$root\tools\controller.sha256"
    if ((Get-FileHash -LiteralPath $manifest).Hash -ne $ManifestHash) { throw 'Список файлов службы изменился.' }
    $legacy = "$folder\andrewsha-light-controller.exe"
    $migrate = $registered.PathName -in @($legacy, "`"$legacy`"")
    if (!$migrate -and $registered.PathName -ne "`"$folder\$serviceExe`" --service") {
        throw 'Служба указывает на другую установку.'
    }
    foreach ($line in Get-Content -LiteralPath $manifest -Encoding ASCII) {
        if ($line -notmatch '^([a-f0-9]{64})  (andrewsha-light-controller-service\.exe|_internal/[\w./-]+)$' -or
            $line.Contains('..')) { throw 'Некорректный список файлов службы.' }
        $path = Join-Path $folder $Matches[2]
        if ($migrate -or !(Test-Path -LiteralPath $path -PathType Leaf) -or (Get-FileHash -LiteralPath $path).Hash -ne $Matches[1]) {
            & "$PSHOME\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$root\tools\install.ps1" `
                -Action Update -ManifestHash $ManifestHash
            if ($LASTEXITCODE) { throw 'Не удалось обновить службу. Проверь права администратора.' }
            return
        }
    }
}

function Install-Package {
    $missingReadme = !(Test-Path -LiteralPath "$root\README.md")
    foreach ($path in @($PSScriptRoot, $stage, $root, "$root\tools", "$root\_internal") + $parts.ForEach({"$root\$_"})) {
        if ($missingReadme -and $path -eq "$root\README.md") { continue }
        if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Вместо файла или папки обнаружена ссылка.'
        }
    }
    foreach ($part in $parts) {
        if (!(Test-Path -LiteralPath "$stage\$part")) { throw "Нет файла: $part" }
    }
    New-Item -ItemType Directory -Path "$previous\tools" | Out-Null
    try {
        foreach ($part in $parts) {
            if ($part -ne 'README.md' -or !$missingReadme) {
                Move-Item -LiteralPath "$root\$part" -Destination "$previous\$part"
            }
            Move-Item -LiteralPath "$stage\$part" -Destination "$root\$part"
        }
        # Test imports and build identity without opening profiles, IPC or hardware.
        $check = Start-Process -FilePath "$root\$exe" -ArgumentList "--check-update $Build" -PassThru
        if (!$check.WaitForExit(30000)) {
            $check.Kill()
            $check.WaitForExit()
            throw 'Превышено время проверки редактора.'
        }
        if ($check.ExitCode) { throw 'Новая сборка не прошла проверку запуска.' }
        Update-Controller
    } catch {
        foreach ($part in $parts) {
            if ($part -eq 'README.md' -and $missingReadme -and !(Test-Path -LiteralPath "$stage\$part")) {
                Move-Item -LiteralPath "$root\$part" -Destination "$stage\$part"
            }
            if (Test-Path -LiteralPath "$previous\$part") {
                if (Test-Path -LiteralPath "$root\$part") {
                    Move-Item -LiteralPath "$root\$part" -Destination "$stage\$part"
                }
                Move-Item -LiteralPath "$previous\$part" -Destination "$root\$part"
            }
        }
        throw
    }
}

try {
    $editor = Get-Process -Id $EditorPid -ErrorAction SilentlyContinue
    if ($editor -and !$editor.WaitForExit(60000)) { throw 'Редактор не завершил работу.' }
    if ((Split-Path $PSScriptRoot -Leaf) -notlike '.light-update-*') { throw 'Неверная папка обновления.' }
    try {
        Install-Package
    } finally {
        Start-Process -FilePath "$root\$exe" -WorkingDirectory $root
    }
    Remove-Item -LiteralPath $stage -Recurse -Force
    Remove-Item -LiteralPath $PSCommandPath -Force
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show("Обновление не завершено: $($_.Exception.Message)`n$PSScriptRoot", 'andrewsha-light') | Out-Null
    exit 1
}
