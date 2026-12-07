# PyInstaller spec for the JMI Control Board (onedir). Build on the target OS — PyInstaller does not cross-compile:
#   packaging/build_linux.sh      or      packaging\build_windows.ps1
# The executable only contains the Control Board; it runs the Django project with the project's own Python
# (runtime.python in config.toml), never with its own.
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent   # jmi_desktop_control project
ICON = ROOT / "packaging" / "jmi.ico"

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    datas=[],
    hiddenimports=["jmi_control.ui.main_window", "jmi_control.ui.help", "jmi_control.supervisor",
                   "platformdirs", "tomli_w", "psutil", "cryptography.fernet"],
    excludes=["django", "spacy", "sklearn", "pandas", "numpy", "scipy", "torch", "matplotlib", "tkinter",
              "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtQuick",
              "PySide6.QtQml", "PySide6.QtPdf"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="jmi-control", console=False, upx=False,
          icon=str(ICON) if sys.platform == "win32" and ICON.exists() else None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="jmi-control")
