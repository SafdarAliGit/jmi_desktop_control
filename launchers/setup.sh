#!/usr/bin/env bash
# One-time (and repair) setup of the Control Board: Python env and all packages (incl. build tools). Safe to run again.
. "$(dirname "$0")/common.sh"
ensure_venv
step "Installing Python packages"
pip_install -e ".[dev,build]" pip
"$VENV_PY" -c "import PySide6, jmi_control; print('Control Board packages OK')"
echo; echo "Setup complete. Double-click 'Run Control Board' to start it, or 'Build Control Board' to package it."
