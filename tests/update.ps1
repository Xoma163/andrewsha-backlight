param([Parameter(Mandatory)][string]$Sandbox)

# Never invoke SCM, an elevated process or a real editor during these transactions.
$ErrorActionPreference = 'Stop'
$package = Join-Path $Sandbox 'portable test'
$work = Join-Path $package '.light-update-test'
$mockRoot = Join-Path $Sandbox 'system'
$service = Join-Path $mockRoot 'service'
$exe = 'andrewsha-light-controller-service.exe'
$registration = @{PathName="`"$service\$exe`" --service"; State='Running'}
function Get-CimInstance { [pscustomobject]$registration }
function Invoke-CimMethod($InputObject, $MethodName, $Arguments) {
    if ($MethodName -ne 'Change' -or $Arguments.Count -ne 1) { throw 'Unexpected SCM change' }
    $registration.PathName = $Arguments.PathName
    [pscustomobject]@{ReturnValue=0}
}
function Get-Service { [pscustomobject]@{Status='Stopped'} }
$calls = @{ stops = 0; starts = 0; failStart = $false }
function Stop-Service { $calls.stops++ }
function Start-Service {
    $calls.starts++
    if ($calls.failStart) {
        $calls.failStart = $false
        throw 'Simulated startup failure'
    }
}
function Start-Process { throw 'Unexpected process launch' }
function Put($path, $value) {
    [IO.Directory]::CreateDirectory((Split-Path $path)) | Out-Null
    [IO.File]::WriteAllText($path, $value)
}
function Expect($path, $value) {
    if ([IO.File]::ReadAllText($path) -ne $value) { throw "Unexpected contents: $path" }
}

$source = Get-Content -LiteralPath "$PSScriptRoot\..\tools\install.ps1" -Raw
$source = $source.Replace("[Environment]::GetFolderPath('ProgramFiles')", '$Sandbox')
$source = $source.Replace("Join-Path (`$Sandbox) 'andrewsha-light'", '$mockRoot')
$source = $source.Replace('if (!$principal.IsInRole', 'if ($false -and !$principal.IsInRole')
if (!$source.Contains('$root = $mockRoot') -or $source.Contains("GetFolderPath('ProgramFiles')")) {
    throw 'Service sandbox not configured'
}
$installer = "$package\tools\install.ps1"
[IO.Directory]::CreateDirectory("$package\tools") | Out-Null
Set-Content -LiteralPath $installer -Value $source -Encoding UTF8
$files = @($exe, '_internal/python311.dll', '_internal/base_library.zip', '_internal/COPYING',
           '_internal/SmbusPIIX4.bin', '_internal/win32/servicemanager.pyd')
$lines = foreach ($file in $files) {
    Put "$package\$file" 'new'
    Put "$service\$file" 'old'
    "$( (Get-FileHash -LiteralPath "$package\$file").Hash )  $file"
}
Put "$service\owner.txt" ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
Put "$service\boot.json" 'boot'
Put "$service\service.log" 'log'
Put "$package\tools\controller.sha256" ($lines -join "`n")
$digest = (Get-FileHash -LiteralPath "$package\tools\controller.sha256").Hash
Put "$package\$exe" 'tampered'
try { & $installer -Action Update -ManifestHash $digest; throw 'Accepted modified file' }
catch { if ($_.Exception.Message -notlike 'Файл службы повреждён*') { throw } }
if ($calls.stops) { throw 'Service stopped before verification' }
Put "$package\$exe" 'new'
$calls.failStart = $true
try { & $installer -Action Update -ManifestHash $digest; throw 'Unexpected success' }
catch { if ($_.Exception.Message -ne 'Simulated startup failure') { throw } }
foreach ($file in $files) { Expect "$service\$file" 'old' }
if ($calls.starts -ne 2) { throw 'Service not restarted after rollback' }
& $installer -Action Update -ManifestHash $digest
foreach ($file in $files) { Expect "$service\$file" 'new' }
Expect "$service\boot.json" 'boot'
Expect "$service\service.log" 'log'

$legacy = "$service\andrewsha-light-controller.exe"
Move-Item -LiteralPath "$service\$exe" -Destination $legacy
Put $legacy 'legacy'
$registration.PathName = "`"$legacy`""
$calls.failStart = $true
try { & $installer -Action Update -ManifestHash $digest; throw 'Unexpected legacy success' }
catch { if ($_.Exception.Message -ne 'Simulated startup failure') { throw } }
Expect $legacy 'legacy'
if ($registration.PathName -ne "`"$legacy`"" -or (Test-Path -LiteralPath "$service\$exe")) { throw 'Legacy rollback failed' }
$registration.State = 'Stopped'
$starts = $calls.starts
& $installer -Action Update -ManifestHash $digest
if ($registration.PathName -ne "`"$service\$exe`" --service" -or $calls.starts -ne $starts) { throw 'Migration failed' }
Expect "$service\$exe" 'new'
Expect "$service\boot.json" 'boot'
Expect "$service\service.log" 'log'

# Load the portable transaction without its interactive entry point.
$helper = Get-Content -LiteralPath "$PSScriptRoot\..\tools\update.ps1" -Raw
$helper = ($helper -split '(?m)^try \{', 2)[0]
if ($helper.Contains('WaitForExit(60000)')) { throw 'Unexpected helper format' }
[IO.Directory]::CreateDirectory($work) | Out-Null
Set-Content -LiteralPath "$work\update.ps1" -Value $helper -Encoding UTF8
. "$work\update.ps1" 1 4 $digest
function Start-Process {
    $result = [pscustomobject]@{ExitCode=0}
    $result | Add-Member ScriptMethod WaitForExit { $true }
    return $result
}
function Update-Controller { throw 'Cancelled elevation' }
Put "$root\user\profiles\scene.json" 'keep'
foreach ($part in $parts) {
    if ($part -eq '_internal') { $part = '_internal\python311.dll' }
    Put "$root\$part" 'before'
    Put "$stage\$part" 'after'
}
Remove-Item -LiteralPath "$root\README.md"
try { Install-Package; throw 'Unexpected success' }
catch { if ($_.Exception.Message -ne 'Cancelled elevation') { throw } }
if (Test-Path -LiteralPath "$root\README.md") { throw 'README rollback failed' }
Expect "$root\$exe" 'before'
Expect "$root\_internal\python311.dll" 'before'
Expect "$root\user\profiles\scene.json" 'keep'
Remove-Item -LiteralPath $previous -Recurse
function Update-Controller {}
Install-Package
Expect "$root\README.md" 'after'
Expect "$root\$exe" 'after'
Expect "$root\_internal\python311.dll" 'after'
Expect "$previous\$exe" 'before'
Expect "$root\user\profiles\scene.json" 'keep'
