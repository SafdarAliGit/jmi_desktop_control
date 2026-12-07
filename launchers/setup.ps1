# One-time (and repair) setup of the Control Board: Python env and all packages (incl. build tools).
. "$PSScriptRoot\common.ps1"
Ensure-Venv
Step "Installing Python packages"; Pip-Install -e ".[dev,build]" pip
& $VenvPy -c "import PySide6, jmi_control; print('Control Board packages OK')"; Check "import check"
"`nSetup complete. Double-click 'Run Control Board.bat' or 'Build Control Board.bat'."
