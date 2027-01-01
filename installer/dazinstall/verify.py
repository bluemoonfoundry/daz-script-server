"""Post-install verification from Studio's own log, plus an optional /health probe.

The log is the better signal: the plugin line appears every launch (the server
itself is not auto-started), and a rejected build says why.
"""
from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from .detect import StudioInstall, running_studio


@dataclass
class LogVerdict:
    status: str   # loaded | rejected | not-seen | no-log
    detail: str = ""


def _ts(line: str) -> Optional[datetime]:
    try:
        return datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def read_log_verdict(log: Optional[Path], filename: str, since: Optional[datetime] = None) -> LogVerdict:
    if not log or not Path(log).is_file():
        return LogVerdict("no-log", "Studio has not written a log yet; start Daz Studio once.")
    last = None
    with open(log, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if filename in line:
                ts = _ts(line)
                if since and (ts is None or ts < since):
                    continue
                last = line.rstrip("\n")
    if last is None:
        return LogVerdict("not-seen", "%s was not mentioned in the Studio log%s." %
                          (filename, " since the install" if since else ""))
    body = last.split(" :: ", 1)[-1].strip()
    if "cannot be loaded" in last:
        return LogVerdict("rejected", body)
    return LogVerdict("loaded", body)


def probe_health(port: int, timeout: float = 2.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=timeout) as r:
            return json.load(r)
    except Exception:
        return None


def launch(install: StudioInstall) -> None:
    if install.platform == "macos":
        subprocess.Popen(["open", "-a", str(install.app)])
    elif install.platform == "windows":
        subprocess.Popen([str(install.executable)])
    else:
        raise RuntimeError("cannot launch Studio on this platform")


def wait_for_log(install: StudioInstall, filename: str, since: datetime, timeout: float,
                 sleep=time.sleep, clock=time.time) -> LogVerdict:
    end = clock() + timeout
    verdict = read_log_verdict(install.log_path, filename, since)
    while verdict.status in ("not-seen", "no-log") and clock() < end:
        sleep(2)
        verdict = read_log_verdict(install.log_path, filename, since)
    return verdict


def running_studio_check(install: StudioInstall) -> bool:
    return bool(running_studio(install))
