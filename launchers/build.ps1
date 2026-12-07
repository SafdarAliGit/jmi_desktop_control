# Build the standalone Control Board: dist\jmi-control\jmi-control.exe (+ .zip)
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path $VenvPy)) { "First use: running setup."; & "$PSScriptRoot\setup.ps1" }
Step "Building the Control Board executable"
$env:PYTHON = $VenvPy
& "$Root\packaging\build_windows.ps1"
Invoke-Item "$Root\dist"
