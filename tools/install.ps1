param(
    [ValidateSet('Install', 'Uninstall', 'Update')]
    [string]$Action = 'Install',
    [string]$OwnerSid,
    [ValidatePattern('^[0-9a-fA-F]{64}$')]
    [string]$ManifestHash
)

# Both BAT entry points manage the controller only. Never run the legacy startup migration here.
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$sid = $identity.User.Value
if ($Action -eq 'Update' -and !$ManifestHash) { throw 'Нет контрольной суммы обновления.' }
if ($OwnerSid -and $OwnerSid -ne $sid) {
    throw 'Запусти установщик от имени того же пользователя Windows.'
}
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    if ($OwnerSid) { throw 'Нужны права администратора.' }
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Action $Action -OwnerSid $sid"
    if ($Action -eq 'Update') { $arguments += " -ManifestHash $ManifestHash" }
    $child = Start-Process "$PSHOME\powershell.exe" -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    if ($child.ExitCode) { throw "Операция не выполнена. Код: $($child.ExitCode)" }
    exit 0
}

$name = 'AndrewshaLight'
$exe = 'andrewsha-light-controller-service.exe'
$root = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'andrewsha-light'
$service = Join-Path $root 'service'
$controller = Join-Path $service $exe
$command = "`"$controller`" --service"
$oldExe = $exe
$registered = Get-CimInstance Win32_Service -Filter "Name='$name'"

function Assert-PlainPath($path) {
    if ((Test-Path -LiteralPath $path) -and
        ((Get-Item -Force -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Обнаружена ссылка вместо файла или каталога: $path"
    }
}

function Remove-Registration {
    Stop-Service -Name $name -ErrorAction Stop
    & "$env:SystemRoot\System32\sc.exe" delete $name
    if ($LASTEXITCODE) { throw "Не удалось удалить службу. Код: $LASTEXITCODE" }
}

Assert-PlainPath $root
Assert-PlainPath $service
if ($registered) {
    $legacy = Join-Path $service 'andrewsha-light-controller.exe'
    if ($registered.PathName -in @($legacy, "`"$legacy`"")) {
        $oldExe = Split-Path $legacy -Leaf
        if ($Action -eq 'Uninstall') { $exe = $oldExe }
    } elseif ($registered.PathName -ne $command) {
        throw 'Служба AndrewshaLight указывает на другую программу.'
    }
    Assert-PlainPath "$service\owner.txt"
    if ((Get-Content -LiteralPath "$service\owner.txt" -Raw).Trim() -ne $sid) {
        throw 'Служба установлена для другого пользователя.'
    }
    if ($Action -eq 'Install') {
        Write-Host 'Служба AndrewshaLight уже установлена.'
        return
    }
    if (Get-ChildItem -LiteralPath $service -Force -Recurse -Attributes ReparsePoint) {
        throw 'В папке службы обнаружены ссылки. Операция отменена.'
    }
}
if ($registered -and $Action -eq 'Uninstall') {
    Remove-Registration
    foreach ($item in @($exe, '_internal', 'owner.txt', 'boot.json', 'boot.tmp',
                        'service.log', 'service.log.1', 'service.log.2')) {
        $path = Join-Path $service $item
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Force -Recurse
        }
    }
    if (!(Get-ChildItem -LiteralPath $service -Force)) { [IO.Directory]::Delete($service) }
    Write-Host 'Служба AndrewshaLight удалена.'
    return
}
if ($Action -eq 'Update' -and !$registered) { throw 'Служба больше не зарегистрирована.' }
if ($Action -eq 'Uninstall') {
    Write-Host 'Служба AndrewshaLight не установлена.'
    return
}

$package = Split-Path $PSScriptRoot
if (Test-Path -LiteralPath "$package\tools\build.ps1") { $package = Join-Path $package 'dist' }
$manifest = Join-Path $package 'tools\controller.sha256'
foreach ($path in @($package, "$package\tools", $manifest, "$package\_internal")) {
    Assert-PlainPath $path
}
if (!(Test-Path -LiteralPath $manifest -PathType Leaf)) {
    throw 'Нет tools\controller.sha256. Распакуй комплект целиком или выполни tools\build.ps1.'
}
# The shared runtime also contains the GUI. Install only the files from the controller build.
$bytes = [IO.File]::ReadAllBytes($manifest)
if ($Action -eq 'Update') {
    $digest = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-', '')
    if ($digest -ne $ManifestHash) { throw 'Список файлов службы изменился.' }
}
$files = @{}
foreach ($line in ([Text.Encoding]::ASCII.GetString($bytes) -split '\r?\n')) {
    if (!$line) { continue }
    if ($line -notmatch '^([0-9a-f]{64})  (andrewsha-light-controller-service\.exe|_internal/(?:[a-z0-9_-]+/)*(?:[a-z0-9_-][a-z0-9_.-]*\.(?:dll|pyd)|SmbusPIIX4\.bin|base_library\.zip|COPYING))$') {
        throw 'Некорректная запись в списке файлов службы.'
    }
    $item = $Matches[2].Replace('/', '\')
    if ($files.ContainsKey($item)) { throw "Повтор файла службы: $item" }
    $files[$item] = $Matches[1]
}
foreach ($item in @($exe, '_internal\python311.dll', '_internal\base_library.zip',
                    '_internal\SmbusPIIX4.bin', '_internal\COPYING', '_internal\win32\servicemanager.pyd')) {
    if (!$files.ContainsKey($item)) { throw "Нет файла в списке службы: $item" }
}
if ($Action -ne 'Update' -and (Test-Path -LiteralPath $service)) {
    throw "Каталог уже существует. Проверь его содержимое: $service"
}
Assert-PlainPath "$package\$exe"
if (Get-ChildItem -LiteralPath "$package\_internal" -Force -Recurse -Attributes ReparsePoint) {
    throw 'В сборке контроллера обнаружены ссылки.'
}
function Copy-Controller($destination) {
    foreach ($item in $files.Keys) {
        $target = Join-Path $destination $item
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
        [IO.File]::Copy((Join-Path $package $item), $target)
        if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $files[$item]) {
            throw "Файл службы повреждён или из другой сборки: $item"
        }
    }
}

function Set-ControllerPath($value) {
    $result = Invoke-CimMethod -InputObject $registered -MethodName Change -Arguments @{PathName=$value}
    if ($result.ReturnValue -ne 0) { throw "Не удалось изменить путь службы. Код: $($result.ReturnValue)" }
}

if ($Action -eq 'Update') {
    if ($registered.State -notin @('Running', 'Stopped')) { throw 'Дождись завершения запуска или остановки службы.' }
    if ($oldExe -ne $exe -and (Test-Path -LiteralPath $controller)) { throw 'В папке службы уже есть другой контроллер.' }
    $pathChanged = $false
    $running = $registered.State -eq 'Running'
    $stage = Join-Path $root ("update-" + [guid]::NewGuid().ToString('N'))
    $previous = Join-Path $root ("previous-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        # Verify the protected copy before stopping the service. Keep its state files in place.
        Copy-Controller $stage
        New-Item -ItemType Directory -Path $previous | Out-Null
        if ($running) { Stop-Service -Name $name -ErrorAction Stop }
        try {
            foreach ($part in @($exe, '_internal')) {
                $oldPart = if ($part -eq $exe) { $oldExe } else { $part }
                Move-Item -LiteralPath "$service\$oldPart" -Destination $previous
                Move-Item -LiteralPath "$stage\$part" -Destination $service
            }
            if ($oldExe -ne $exe) {
                Set-ControllerPath $command
                $pathChanged = $true
            }
            if ($running) { Start-Service -Name $name -ErrorAction Stop }
        } catch {
            if ($running -and (Get-Service -Name $name).Status -ne 'Stopped') { Stop-Service -Name $name }
            foreach ($part in @('_internal', $exe)) {
                $oldPart = if ($part -eq $exe) { $oldExe } else { $part }
                if (Test-Path -LiteralPath "$previous\$oldPart") {
                    if (Test-Path -LiteralPath "$service\$part") {
                        Move-Item -LiteralPath "$service\$part" -Destination $stage
                    }
                    Move-Item -LiteralPath "$previous\$oldPart" -Destination $service
                }
            }
            if ($pathChanged) { Set-ControllerPath $registered.PathName }
            if ($running) { Start-Service -Name $name }
            throw
        }
    } finally {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
    return
}

if (!(Test-Path -LiteralPath $root)) { New-Item -ItemType Directory -Path $root | Out-Null }
New-Item -ItemType Directory -Path $service | Out-Null
$created = $false
try {
    Copy-Controller $service
    $sid | Set-Content -LiteralPath "$service\owner.txt" -Encoding ASCII
    $version = (Get-Item -LiteralPath $controller).VersionInfo
    New-Service -Name $name -DisplayName $version.FileDescription -Description $version.Comments `
        -BinaryPathName $command -StartupType Manual | Out-Null
    $created = $true
    & $controller --prepare-install $package
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath "$service\boot.json" -PathType Leaf)) {
        throw 'Не удалось подготовить загрузочный профиль и параметры службы.'
    }
    Set-Service -Name $name -StartupType Automatic
    Start-Service -Name $name
    Write-Host 'Служба AndrewshaLight установлена и запущена.'
} catch {
    if ($created) { Remove-Registration }
    Remove-Item -LiteralPath $service -Force -Recurse
    throw
}
