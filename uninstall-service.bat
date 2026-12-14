@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1" -Action Uninstall
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
