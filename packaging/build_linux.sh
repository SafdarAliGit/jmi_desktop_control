#!/usr/bin/env bash
# Build the standalone Control Board:  packaging/build_linux.sh   → dist/jmi-control/jmi-control (+ .tar.gz)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
cd "$ROOT"
"$PY" -m pip --version >/dev/null 2>&1 && PIP=("$PY" -m pip install) || PIP=(uv pip install --python "$PY")
"${PIP[@]}" -q -e ".[build]"
VERSION="$("$PY" -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')"
"$PY" -m PyInstaller --noconfirm --clean packaging/jmi_control.spec --distpath dist --workpath build/pyinstaller
QT_QPA_PLATFORM=offscreen dist/jmi-control/jmi-control --help >/dev/null   # smoke test
tar -C dist -czf "dist/jmi-control-$VERSION-linux-x86_64.tar.gz" jmi-control
echo "Built: dist/jmi-control/jmi-control"
ls -lh "dist/jmi-control-$VERSION-linux-x86_64.tar.gz"
