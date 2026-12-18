"""PyInstaller entry point: python -m PyInstaller installer/build_installer.py (see README)."""
import sys
from dazinstall.cli import main

if __name__ == "__main__":
    sys.exit(main())
