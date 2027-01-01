"""Transactional install / uninstall / rollback.

Order of operations for an install:
  1. resolve the release, look at what is already installed
  2. download and checksum every needed file into a staging folder (nothing on
     disk in the Studio folders has changed yet)
  3. per target: move existing copies into a backup folder *outside* the plugin
     folder (Studio would load stray .dylib/.dll files left inside it), then place
     the new file via a temp name + atomic rename
  4. if anything fails, undo every target already changed
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .detect import StudioInstall
from .manifest import Artifact, Manifest, Variant
from .preflight import find_existing
from .source import Release, SourceError, make_staging, sha256_file


def state_dir() -> Path:
    return Path(os.environ.get("DAZ_INSTALLER_HOME") or Path.home() / ".daz3d" / "installer")


@dataclass
class Target:
    install: StudioInstall
    variant: Variant
    artifact: Artifact

    @property
    def key(self) -> str:
        return "%s-%s" % (self.install.key, hashlib.sha1(str(self.install.root).encode()).hexdigest()[:6])

    @property
    def dest(self) -> Path:
        return self.install.plugin_dir / self.artifact.install_as


@dataclass
class Result:
    target: str
    label: str
    status: str   # installed | up-to-date | would-install | uninstalled | would-uninstall | rolled-back | failed
    message: str = ""
    path: Optional[str] = None
    version: Optional[str] = None
    replaced: List[str] = field(default_factory=list)


def _tmp(path: Path) -> Path:
    return path.with_name(".dazinstall-tmp-" + path.name)


def _backup_root(manifest: Manifest, tkey: str) -> Path:
    return state_dir() / "backups" / ("%s-%s" % (manifest.id, tkey))


def _receipt(manifest: Manifest, tkey: str) -> Path:
    return state_dir() / "receipts" / ("%s-%s.json" % (manifest.id, tkey))


def read_receipt(manifest: Manifest, tkey: str) -> Optional[dict]:
    try:
        return json.loads(_receipt(manifest, tkey).read_text())
    except (OSError, ValueError):
        return None


def _stash(files: List[Path], bdir: Path) -> List[dict]:
    moved = []
    (bdir / "files").mkdir(parents=True, exist_ok=True)
    for i, f in enumerate(files):
        to = bdir / "files" / ("%d_%s" % (i, f.name))
        shutil.move(str(f), str(to))
        moved.append({"from": str(f), "to": str(to)})
    return moved


def _restore(moved: List[dict]) -> None:
    for m in reversed(moved):
        src, dst = Path(m["to"]), Path(m["from"])
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))


def _new_backup_dir(manifest: Manifest, tkey: str) -> Path:
    base = _backup_root(manifest, tkey)
    name = time.strftime("%Y%m%d-%H%M%S")
    d, n = base / name, 1
    while d.exists():
        d, n = base / ("%s-%d" % (name, n)), n + 1
    d.mkdir(parents=True)
    return d


def install(manifest: Manifest, targets: List[Target], source, dry_run: bool = False,
            progress: Callable[[str], None] = lambda m: None) -> List[Result]:
    releases: Dict[str, Release] = {}
    plan = []
    results: List[Result] = []
    for t in targets:
        ref = t.variant.release
        try:
            if ref not in releases:
                releases[ref] = source.release(ref)
            rel = releases[ref]
            asset = rel.assets.get(t.artifact.asset)
            if asset is None:
                raise SourceError("release %s has no asset %s" % (rel.tag, t.artifact.asset))
        except SourceError as exc:
            return results + [Result(t.key, t.install.label, "failed", str(exc))]
        existing = find_existing(t.install.plugin_dir, manifest.existing)
        if existing == [t.dest] and asset.sha256 and sha256_file(t.dest) == asset.sha256:
            results.append(Result(t.key, t.install.label, "up-to-date",
                                  "already at %s" % rel.version, str(t.dest), rel.version))
            continue
        plan.append((t, rel, asset, existing))

    if dry_run:
        for t, rel, asset, existing in plan:
            msg = "would install %s (%s)" % (rel.version, t.artifact.asset)
            if existing:
                msg += "; would back up %d existing file(s)" % len(existing)
            results.append(Result(t.key, t.install.label, "would-install", msg, str(t.dest), rel.version,
                                  [str(e) for e in existing]))
        return results

    staging = make_staging()
    try:
        staged = {}
        for t, rel, asset, _ in plan:
            progress("downloading %s" % asset.name)
            try:
                staged[t.key] = source.fetch(asset, staging)
            except SourceError as exc:
                return results + [Result(t.key, t.install.label, "failed", str(exc))]
        undo: List[Callable[[], None]] = []
        old_receipts = {t.key: read_receipt(manifest, t.key) for t, *_ in plan}
        try:
            for t, rel, asset, existing in plan:
                progress("installing into %s" % t.install.plugin_dir)
                bdir = _new_backup_dir(manifest, t.key)
                t.install.plugin_dir.mkdir(parents=True, exist_ok=True)
                moved = _stash(existing, bdir)
                undo.append(lambda m=moved: _restore(m))
                tmp = _tmp(t.dest)
                shutil.copyfile(staged[t.key], tmp)
                if t.dest.suffix != ".dll":
                    os.chmod(tmp, 0o755)
                os.replace(tmp, t.dest)
                undo.append(lambda d=t.dest: d.exists() and d.unlink())
                if sha256_file(t.dest) != asset.sha256:
                    raise SourceError("installed file failed verification: %s" % t.dest)
                journal = {"product": manifest.id, "target": t.key, "release": rel.tag, "installed": [str(t.dest)],
                           "moved": moved, "plugin_dir": str(t.install.plugin_dir)}
                (bdir / "journal.json").write_text(json.dumps(journal, indent=2))
                r = _receipt(manifest, t.key)
                r.parent.mkdir(parents=True, exist_ok=True)
                r.write_text(json.dumps({
                    "product": manifest.id, "release": rel.tag, "asset": asset.name, "sha256": asset.sha256,
                    "path": str(t.dest), "studio": t.install.version_text, "variant": t.variant.id,
                    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "backup": str(bdir)}, indent=2))
                results.append(Result(t.key, t.install.label, "installed",
                                      "installed %s" % rel.version, str(t.dest), rel.version,
                                      [m["from"] for m in moved]))
        except Exception as exc:  # roll back everything this run changed
            for fn in reversed(undo):
                try:
                    fn()
                except Exception:
                    pass
            for t, *_ in plan:
                r = _receipt(manifest, t.key)
                try:
                    if old_receipts.get(t.key) is not None:
                        r.write_text(json.dumps(old_receipts[t.key], indent=2))
                    else:
                        r.unlink()
                except OSError:
                    pass
            return [r for r in results if r.status == "up-to-date"] + \
                   [Result(t.key, t.install.label, "failed", "rolled back after: %s" % exc) for t, *_ in plan]
        return results
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def uninstall(manifest: Manifest, installs: List[StudioInstall], dry_run: bool = False) -> List[Result]:
    out = []
    for inst in installs:
        tkey = "%s-%s" % (inst.key, hashlib.sha1(str(inst.root).encode()).hexdigest()[:6])
        existing = find_existing(inst.plugin_dir, manifest.existing)
        if not existing:
            out.append(Result(tkey, inst.label, "up-to-date", "not installed"))
            continue
        if dry_run:
            out.append(Result(tkey, inst.label, "would-uninstall", "would remove %d file(s)" % len(existing),
                              replaced=[str(e) for e in existing]))
            continue
        bdir = _new_backup_dir(manifest, tkey)
        moved = _stash(existing, bdir)
        (bdir / "journal.json").write_text(json.dumps(
            {"product": manifest.id, "target": tkey, "release": None, "installed": [], "moved": moved}, indent=2))
        try:
            _receipt(manifest, tkey).unlink()
        except OSError:
            pass
        out.append(Result(tkey, inst.label, "uninstalled", "removed (backup kept; `rollback` restores it)",
                          replaced=[m["from"] for m in moved]))
    return out


def rollback(manifest: Manifest, installs: List[StudioInstall]) -> List[Result]:
    """Undo the most recent install or uninstall per Studio that has not yet been rolled back."""
    out = []
    for inst in installs:
        tkey = "%s-%s" % (inst.key, hashlib.sha1(str(inst.root).encode()).hexdigest()[:6])
        base = _backup_root(manifest, tkey)
        pending = sorted(p for p in base.glob("*/journal.json") if not json.loads(p.read_text()).get("rolled_back")) \
            if base.is_dir() else []
        if not pending:
            out.append(Result(tkey, inst.label, "failed", "nothing to roll back"))
            continue
        jp = pending[-1]
        j = json.loads(jp.read_text())
        for f in j["installed"]:
            Path(f).unlink() if Path(f).exists() else None
        _restore(j["moved"])
        j["rolled_back"] = True
        jp.write_text(json.dumps(j, indent=2))
        try:
            _receipt(manifest, tkey).unlink()
        except OSError:
            pass
        out.append(Result(tkey, inst.label, "rolled-back",
                          "restored %d file(s) from %s" % (len(j["moved"]), jp.parent.name)))
    return out
