# Build the standalone Control Board on Windows:  powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#   → dist\jmi-control\jmi-control.exe (+ .zip). Put an optional icon at packaging\jmi.ico.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = if ($env:PYTHON) { $env:PYTHON } else { Join-Path $Root ".venv\Scripts\python.exe" }
& $Py -m pip install -q -e ".[build]"
$Version = & $Py -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
& $Py -m PyInstaller --noconfirm --clean packaging\jmi_control.spec --distpath dist --workpath build\pyinstaller
if ($LASTEXITCODE) { throw "PyInstaller failed" }
Compress-Archive -Force -Path dist\jmi-control -DestinationPath "dist\jmi-control-$Version-windows-x64.zip"
Write-Host "Built: dist\jmi-control\jmi-control.exe"
