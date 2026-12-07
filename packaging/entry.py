"""Entry script for the frozen Control Board (PyInstaller needs a top-level script)."""
import sys

from jmi_control.cli import main

if __name__ == "__main__":
    sys.exit(main())
