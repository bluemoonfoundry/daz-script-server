"""Pre-install checks. Each returns a Check; any `fail` blocks the install."""
from __future__ import annotations

import fnmatch
import os
import socket
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .detect import StudioInstall, running_studio
from .manifest import Manifest, Variant


@dataclass
class Check:
    id: str
    status: str   # ok | warn | fail | info
    message: str
    fix: str = ""


def find_existing(plugin_dir: Path, patterns: List[str], max_depth: int = 2) -> List[Path]:
    """Copies of the product already under plugin_dir (any name, up to 2 levels deep)."""
    hits: List[Path] = []
    if not plugin_dir.is_dir():
        return hits
    base = len(plugin_dir.parts)
    for dirpath, dirnames, filenames in os.walk(plugin_dir):
        if len(Path(dirpath).parts) - base >= max_depth:
            dirnames[:] = []
        for name in filenames:
            if any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns):
                hits.append(Path(dirpath) / name)
    return sorted(hits)


def check_writable(plugin_dir: Path) -> Check:
    target = plugin_dir if plugin_dir.exists() else plugin_dir.parent
    try:
        with tempfile.NamedTemporaryFile(dir=str(target), prefix=".dazinstall-", delete=True):
            pass
    except OSError as exc:
        hint = ("Run the installer as Administrator." if os.name == "nt"
                else "Fix the folder's ownership or run with sudo.")
        return Check("writable", "fail", "cannot write to %s (%s)" % (target, exc.strerror or exc), hint)
    note = "" if plugin_dir.exists() else " (will be created)"
    return Check("writable", "ok", "plugin folder is writable: %s%s" % (plugin_dir, note))


def check_port(port: int, probe: Optional[Callable[[int], bool]] = None) -> Check:
    def in_use(p: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", p)) == 0
    if (probe or in_use)(port):
        return Check("port", "warn", "something is already listening on 127.0.0.1:%d" % port,
                     "The server's default port is taken; change the port in the Daz Script Server pane.")
    return Check("port", "ok", "port %d is free" % port)


def run_preflight(install: StudioInstall, variant: Optional[Variant], manifest: Manifest,
                  port_probe=None, running=running_studio) -> List[Check]:
    checks: List[Check] = []
    if variant is None:
        checks.append(Check("supported", "fail",
                            "%s is not supported by %s" % (install.label, manifest.name),
                            "Supported: " + manifest.supported_summary()))
        return checks
    checks.append(Check("supported", "ok", "%s -> %s" % (install.label, variant.label)))
    if variant.notes:
        checks.append(Check("notes", "info", variant.notes))
    art = variant.artifact_for(install.platform, install.arch)
    if art is None:
        checks.append(Check("artifact", "fail", "no %s build for %s/%s" % (variant.id, install.platform, install.arch)))
        return checks
    checks.append(Check("artifact", "ok", "build: %s (Studio binary is %s)" % (art.asset, install.arch or "unknown arch")))
    procs = running(install)
    checks.append(Check("not_running", "fail", "%s is running" % install.label, "Close Daz Studio, then re-run.")
                  if procs else Check("not_running", "ok", "Daz Studio is not running"))
    checks.append(check_writable(install.plugin_dir))
    if manifest.health_port:
        checks.append(check_port(manifest.health_port, port_probe))
    return checks


def blocking(checks: List[Check]) -> List[Check]:
    return [c for c in checks if c.status == "fail"]
