#!/usr/bin/env bash
# Build the standalone Control Board (PyInstaller): dist/jmi-control/jmi-control and dist/jmi-control-<ver>-linux-x86_64.tar.gz
. "$(dirname "$0")/common.sh"
[ -x "$VENV_PY" ] || { echo "First use: running setup."; JMI_NO_PAUSE=1 bash "$ROOT/launchers/setup.sh"; }
step "Building the Control Board executable"
PYTHON="$VENV_PY" bash "$ROOT/packaging/build_linux.sh"
xdg-open "$ROOT/dist" >/dev/null 2>&1 || true
