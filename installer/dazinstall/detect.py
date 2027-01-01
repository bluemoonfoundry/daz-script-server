"""Find Daz Studio installs and describe them.

Everything that touches the OS goes through small functions that take their
inputs as parameters, so tests can drive them with fake directory trees.
"""
from __future__ import annotations

import configparser
import os
import platform as _platform
import plistlib
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from .manifest import Version, parse_version


def host_platform() -> str:
    return {"darwin": "macos", "win32": "windows"}.get(os.sys.platform, "linux")


def _norm_arch(machine: str) -> str:
    m = machine.lower()
    return "arm64" if m in ("arm64", "aarch64") else "x86_64" if m in ("x86_64", "amd64") else m


@dataclass
class StudioInstall:
    platform: str
    root: Path            # folder that holds the Studio files (DAZStudioN 64-bit)
    app: Path             # .app bundle (macOS) or the .exe (Windows)
    executable: Path
    version_text: str
    version: Version
    arch: Optional[str]   # architecture of the Studio binary (picks the dylib)
    plugin_dir: Path
    log_path: Optional[Path]

    @property
    def major(self) -> int:
        return self.version[0]

    @property
    def label(self) -> str:
        return "Daz Studio %s" % self.version_text

    @property
    def key(self) -> str:
        return "ds%d" % self.major


# ---- macOS -----------------------------------------------------------------

_CPU = {0x01000007: "x86_64", 0x0100000C: "arm64"}


def macho_arch(path: Path) -> Optional[str]:
    """Architecture of a Mach-O binary; for a fat binary, the host-preferred slice."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
            if len(head) < 8:
                return None
            magic = struct.unpack(">I", head[:4])[0]
            if magic in (0xCAFEBABE, 0xCAFEBABF):
                n = struct.unpack(">I", head[4:8])[0]
                size = 20 if magic == 0xCAFEBABE else 32
                found = []
                for _ in range(min(n, 8)):
                    ent = fh.read(size)
                    cpu = _CPU.get(struct.unpack(">I", ent[:4])[0])
                    if cpu:
                        found.append(cpu)
                host = _norm_arch(_platform.machine())
                return host if host in found else (found[0] if found else None)
            if magic == 0xCFFAEDFE:  # little-endian 64-bit (x86_64, arm64)
                return _CPU.get(struct.unpack("<I", head[4:8])[0])
    except OSError:
        return None
    return None


def inspect_mac_root(root: Path) -> Optional[StudioInstall]:
    app = root if root.suffix == ".app" else root / "DAZStudio.app"
    plist = app / "Contents" / "Info.plist"
    if not plist.is_file():
        return None
    try:
        info = plistlib.loads(plist.read_bytes())
    except Exception:
        return None
    text = str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "")
    if not text:
        return None
    version = parse_version(text)
    exe = app / "Contents" / "MacOS" / "DAZStudio"
    base = app.parent
    plugin_dir = app / "Contents" / "PlugIns" if version[0] >= 6 else base / "plugins"
    home = Path(os.path.expanduser("~"))
    log = home / "Library" / "Application Support" / "DAZ 3D" / ("Studio%d" % version[0]) / "log.txt"
    return StudioInstall("macos", base, app, exe, text, version, macho_arch(exe), plugin_dir, log)


def _mac_candidates(home: Path) -> List[Path]:
    out: List[Path] = []
    ini = home / "Library" / "Application Support" / "DAZ 3D" / "dzInstall.ini"
    if ini.is_file():
        cp = configparser.RawConfigParser()
        cp.optionxform = str
        try:
            cp.read(str(ini))
            for _, val in cp.items("ApplicationPath") if cp.has_section("ApplicationPath") else []:
                p = Path(val)
                # DS6 records .../DAZStudio.app/Contents
                out.append(p.parent if p.name == "Contents" else p)
        except configparser.Error:
            pass
    for base in (Path("/Applications/DAZ 3D"), home / "Applications" / "DAZ 3D"):
        if base.is_dir():
            out.extend(sorted(p for p in base.iterdir() if p.name.startswith("DAZStudio")))
    return out


# ---- Windows ---------------------------------------------------------------

def win_file_version(path: Path) -> Optional[str]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes
    ver = ctypes.windll.version
    size = ver.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
        return None
    p = ctypes.c_void_p()
    n = wintypes.UINT()
    if not ver.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(n)) or not n.value:
        return None

    class FFI(ctypes.Structure):
        _fields_ = [(f, wintypes.DWORD) for f in (
            "sig", "sver", "fvms", "fvls", "pvms", "pvls", "mask", "flags", "os", "type", "sub", "dms", "dls")]
    ffi = ctypes.cast(p, ctypes.POINTER(FFI)).contents
    return "%d.%d.%d.%d" % (ffi.fvms >> 16, ffi.fvms & 0xFFFF, ffi.fvls >> 16, ffi.fvls & 0xFFFF)


def inspect_win_root(root: Path, read_version: Callable[[Path], Optional[str]] = None) -> Optional[StudioInstall]:
    exe = root / "DAZStudio.exe"
    if not exe.is_file():
        return None
    read_version = read_version or win_file_version
    text = read_version(exe)
    if not text:
        return None
    version = parse_version(text)
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    log = Path(appdata) / "DAZ 3D" / ("Studio%d" % version[0]) / "log.txt"
    # Plugin folder is <root>\plugins for DS4 (documented). DS6 on Windows is assumed
    # to match; override with --plugin-dir if a Studio build proves otherwise.
    return StudioInstall("windows", root, exe, exe, text, version, "x86_64", root / "plugins", log)


def _win_candidates() -> List[Path]:
    out: List[Path] = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base and (Path(base) / "DAZ 3D").is_dir():
            out.extend(sorted(p for p in (Path(base) / "DAZ 3D").iterdir() if p.is_dir()))
    return out


# ---- public ----------------------------------------------------------------

def detect_installs(platform: Optional[str] = None, extra_roots: Iterable[Path] = (),
                    home: Optional[Path] = None, read_win_version=None, auto: bool = True) -> List[StudioInstall]:
    platform = platform or host_platform()
    home = home or Path(os.path.expanduser("~"))
    cands = [Path(p) for p in extra_roots]
    if auto and platform == "macos":
        cands += _mac_candidates(home)
    elif auto and platform == "windows":
        cands += _win_candidates()
    seen, found = set(), []
    for c in cands:
        inst = inspect_mac_root(c) if platform == "macos" else \
            inspect_win_root(c, read_win_version) if platform == "windows" else None
        if not inst:
            continue
        try:
            key = inst.app.resolve()
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            found.append(inst)
    return sorted(found, key=lambda i: i.version)


def running_studio(install: StudioInstall) -> List[str]:
    """Descriptions of Studio processes that appear to belong to this install."""
    try:
        if install.platform == "macos":
            out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
            prefix = str(install.app)
            return [l.strip() for l in out.splitlines() if prefix in l and "/Contents/MacOS/DAZStudio" in l]
        if install.platform == "windows":
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=15).stdout
            return [l.strip() for l in out.splitlines() if l.lower().startswith('"dazstudio.exe"')]
    except (OSError, subprocess.SubprocessError):
        pass
    return []
