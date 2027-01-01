#!/usr/bin/env python3
"""Freeze the installer into one self-contained executable with PyInstaller.

    python installer/build_installer.py [--name daz-script-server-installer]

Output: installer/dist/<name>[.exe]. Build on each target OS; PyInstaller does
not cross-compile. Requires: pip install pyinstaller
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="daz-script-server-installer")
    ap.add_argument("--manifest", type=Path, default=HERE / "manifests" / "dazscriptserver.json")
    args = ap.parse_args()
    sep = ";" if os.name == "nt" else ":"
    cmd = [sys.executable, "-m", "PyInstaller", "--onefile", "--clean", "--noconfirm",
           "--name", args.name,
           "--paths", str(HERE),
           "--add-data", "%s%smanifests" % (args.manifest, sep),
           "--distpath", str(HERE / "dist"), "--workpath", str(HERE / "build"), "--specpath", str(HERE / "build"),
           str(HERE / "dazscriptserver_installer.py")]
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main())
