"""Command line: detect | check | install | uninstall | rollback | status | verify."""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from . import __version__, apply, verify as vfy
from .detect import StudioInstall, detect_installs, host_platform
from .manifest import Manifest, ManifestError, load_manifest
from .preflight import blocking, find_existing, run_preflight
from .source import DirectorySource, GitHubSource, SourceError

OK, FAIL, USAGE, PREFLIGHT, NOTHING = 0, 1, 2, 3, 4
MARK = {"ok": "[ok]  ", "warn": "[warn]", "fail": "[FAIL]", "info": "[info]"}


def resource_path(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel


def build_parser(default_manifest: Optional[Path]) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="daz-installer", description="Install Daz Studio plugins safely.")
    p.add_argument("--version", action="version", version="dazinstall " + __version__)
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, writes=False):
        sp.add_argument("--manifest", type=Path, default=default_manifest, help="product manifest (JSON)")
        sp.add_argument("--target", help="ds4, ds6 or comma list (default: every detected Studio)")
        sp.add_argument("--studio-dir", action="append", type=Path, default=[],
                        help="Studio folder to use instead of auto-detection (repeatable)")
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        if writes:
            sp.add_argument("--dry-run", action="store_true", help="show what would happen, change nothing")
            sp.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")

    for name, helptext in (("detect", "list Daz Studio installs and what would be installed"),
                           ("check", "run pre-install checks only"),
                           ("status", "show what is installed"),
                           ("verify", "confirm Studio loaded the plugin (reads Studio's log)")):
        common(p_ := sub.add_parser(name, help=helptext))
        if name == "verify":
            p_.add_argument("--launch", action="store_true", help="start Studio and wait for it to load plugins")
            p_.add_argument("--timeout", type=int, default=180, help="seconds to wait with --launch")
    pi = sub.add_parser("install", help="install or upgrade")
    common(pi, writes=True)
    pi.add_argument("--release", help="override release tag (default: per manifest)")
    pi.add_argument("--source-dir", type=Path, help="use a local folder of release files (offline)")
    pi.add_argument("--plugin-dir", type=Path, help="override plugin folder (single target only)")
    common(sub.add_parser("uninstall", help="remove (backup kept)"), writes=True)
    common(sub.add_parser("rollback", help="undo the last install/uninstall"), writes=True)
    return p


def say(args, msg: str = "") -> None:
    if not getattr(args, "json", False):
        print(msg)


def select(args, manifest: Manifest) -> List[StudioInstall]:
    installs = detect_installs(host_platform(), extra_roots=args.studio_dir, auto=not args.studio_dir)
    if args.target and args.target != "all":
        want = {t.strip().lower() for t in args.target.split(",")}
        installs = [i for i in installs if i.key in want]
    return installs


def _targets(manifest: Manifest, installs, release_override: Optional[str] = None):
    out = []
    for inst in installs:
        v = manifest.resolve(inst.major, inst.version)
        art = v.artifact_for(inst.platform, inst.arch) if v else None
        if v and release_override:
            v = dataclasses.replace(v, release=release_override)
        out.append((inst, v, art))
    return out


def _print_checks(args, inst, checks) -> None:
    say(args, "%s  (%s)" % (inst.label, inst.root))
    for c in checks:
        say(args, "  %s %s" % (MARK[c.status], c.message))
        if c.fix and c.status in ("fail", "warn"):
            say(args, "         -> " + c.fix)


def _emit(args, payload) -> None:
    if args.json:
        print(json.dumps(payload, indent=2, default=str))


def cmd_detect(args, manifest, installs) -> int:
    rows = []
    for inst, v, art in _targets(manifest, installs):
        existing = find_existing(inst.plugin_dir, manifest.existing)
        rows.append({"studio": inst.version_text, "key": inst.key, "root": str(inst.root), "arch": inst.arch,
                     "plugin_dir": str(inst.plugin_dir), "variant": v.id if v else None,
                     "asset": art.asset if art else None, "existing": [str(e) for e in existing]})
        say(args, "%s  [%s, %s]\n  folder:  %s\n  plugins: %s\n  build:   %s\n  present: %s" % (
            inst.label, inst.key, inst.arch or "?", inst.root, inst.plugin_dir,
            (v.label + " -> " + art.asset) if v and art else "UNSUPPORTED (" + manifest.supported_summary() + ")",
            ", ".join(e.name for e in existing) or "no"))
    if not installs:
        say(args, "No Daz Studio installation found. Use --studio-dir to point at one.")
    _emit(args, rows)
    return OK if installs else NOTHING


def cmd_check(args, manifest, installs) -> int:
    rc, payload = OK, []
    for inst, v, art in _targets(manifest, installs):
        checks = run_preflight(inst, v, manifest)
        _print_checks(args, inst, checks)
        payload.append({"studio": inst.version_text, "checks": [dataclasses.asdict(c) for c in checks]})
        if blocking(checks):
            rc = PREFLIGHT
    _emit(args, payload)
    return rc if installs else NOTHING


def _choose(args, rows):
    """Interactive target selection when several Studios qualify and none was named."""
    if args.target or args.yes or len(rows) < 2 or not sys.stdin.isatty():
        return rows
    for n, (inst, *_r) in enumerate(rows, 1):
        print("  %d) %s" % (n, inst.label))
    ans = input("Install to which? [a]ll, or numbers like 1,2: ").strip().lower() or "a"
    if ans.startswith("a"):
        return rows
    idx = {int(x) - 1 for x in ans.replace(" ", "").split(",") if x.isdigit()}
    return [r for n, r in enumerate(rows) if n in idx]


def cmd_install(args, manifest, installs) -> int:
    if not installs:
        say(args, "No Daz Studio installation found. Use --studio-dir to point at one.")
        return NOTHING
    rows = _targets(manifest, installs, args.release)
    if args.plugin_dir:
        if len(rows) != 1:
            say(args, "--plugin-dir needs exactly one target (use --target).")
            return USAGE
        rows = [(dataclasses.replace(rows[0][0], plugin_dir=args.plugin_dir), *rows[0][1:])]
    rows = _choose(args, rows)
    if not rows:
        return NOTHING
    failed = False
    for inst, v, art in rows:
        checks = run_preflight(inst, v, manifest)
        _print_checks(args, inst, checks)
        failed |= bool(blocking(checks))
    if failed:
        say(args, "\nNot installing: fix the [FAIL] items above (or narrow with --target).")
        return PREFLIGHT
    targets = [apply.Target(i, v, a) for i, v, a in rows]
    source = DirectorySource(args.source_dir) if args.source_dir else GitHubSource(manifest.repo)
    if not args.dry_run and not args.yes:
        if not sys.stdin.isatty():
            say(args, "Refusing to change files without confirmation; re-run with --yes.")
            return USAGE
        if input("\nProceed? [y/N] ").strip().lower() not in ("y", "yes"):
            say(args, "Cancelled.")
            return NOTHING
    try:
        results = apply.install(manifest, targets, source, dry_run=args.dry_run,
                                progress=lambda m: say(args, "  " + m))
    except (SourceError, OSError) as exc:
        say(args, "Error: %s" % exc)
        return FAIL
    return _report(args, results)


def _report(args, results) -> int:
    for r in results:
        say(args, "%-14s %-18s %s" % (r.status, r.label, r.message))
        for old in r.replaced:
            say(args, "               replaced: %s" % old)
    _emit(args, [dataclasses.asdict(r) for r in results])
    return FAIL if any(r.status == "failed" for r in results) else OK


def _guard_stopped(args, rows) -> bool:
    from .detect import running_studio
    for inst, *_ in rows:
        if running_studio(inst):
            say(args, "%s is running; close it first." % inst.label)
            return False
    return True


def _confirm(args, what: str) -> bool:
    if args.dry_run or args.yes:
        return True
    if not sys.stdin.isatty():
        say(args, "Refusing to %s without confirmation; re-run with --yes." % what)
        return False
    return input("%s? [y/N] " % what.capitalize()).strip().lower() in ("y", "yes")


def cmd_uninstall(args, manifest, installs) -> int:
    if not installs:
        return NOTHING
    if not args.dry_run and not (_guard_stopped(args, [(i,) for i in installs]) and _confirm(args, "uninstall")):
        return USAGE
    return _report(args, apply.uninstall(manifest, installs, args.dry_run))


def cmd_rollback(args, manifest, installs) -> int:
    if not installs:
        return NOTHING
    if args.dry_run:
        say(args, "Would restore the most recent backup for: %s" % ", ".join(i.label for i in installs))
        return OK
    if not (_guard_stopped(args, [(i,) for i in installs]) and _confirm(args, "roll back")):
        return USAGE
    return _report(args, apply.rollback(manifest, installs))


def cmd_status(args, manifest, installs) -> int:
    payload = []
    for inst, v, art in _targets(manifest, installs):
        tkey = apply.Target(inst, v, art).key if v and art else None
        rec = apply.read_receipt(manifest, tkey) if tkey else None
        existing = find_existing(inst.plugin_dir, manifest.existing)
        state = ("installed " + rec["release"]) if rec and existing else \
                ("present (not installed by this tool)" if existing else "not installed")
        say(args, "%-24s %s" % (inst.label, state))
        for e in existing:
            say(args, "    " + str(e))
        payload.append({"studio": inst.version_text, "state": state, "files": [str(e) for e in existing]})
    _emit(args, payload)
    return OK if installs else NOTHING


def cmd_verify(args, manifest, installs) -> int:
    rc, payload = OK, []
    for inst, v, art in _targets(manifest, installs):
        if not (v and art):
            continue
        tkey = apply.Target(inst, v, art).key
        rec = apply.read_receipt(manifest, tkey)
        since = datetime.strptime(rec["installed_at"][:19], "%Y-%m-%dT%H:%M:%S") if rec else None
        if args.launch:
            if vfy.running_studio_check(inst):
                say(args, "%s is already running; restart it so the plugin loads." % inst.label)
            since = datetime.now().replace(microsecond=0)
            say(args, "Launching %s and waiting up to %ds..." % (inst.label, args.timeout))
            vfy.launch(inst)
            verdict = vfy.wait_for_log(inst, art.install_as, since, args.timeout)
        else:
            verdict = vfy.read_log_verdict(inst.log_path, art.install_as, since)
        health = vfy.probe_health(manifest.health_port) if manifest.health_port else None
        say(args, "%-24s plugin %s: %s" % (inst.label, verdict.status, verdict.detail))
        if health:
            say(args, "%-24s server is up: version %s" % ("", health.get("version")))
        elif verdict.status == "loaded":
            say(args, "%-24s server not started (auto-start is off by default): open Window > Panes > "
                      "Daz Script Server and click Start Server." % "")
        payload.append({"studio": inst.version_text, "log": dataclasses.asdict(verdict), "health": health})
        if verdict.status != "loaded":
            rc = FAIL
    _emit(args, payload)
    return rc


COMMANDS = {"detect": cmd_detect, "check": cmd_check, "install": cmd_install, "uninstall": cmd_uninstall,
            "rollback": cmd_rollback, "status": cmd_status, "verify": cmd_verify}


def main(argv: Optional[List[str]] = None) -> int:
    default = resource_path("manifests/dazscriptserver.json")
    args = build_parser(default if default.is_file() else None).parse_args(argv)
    if not args.manifest:
        print("No manifest found; pass --manifest.", file=sys.stderr)
        return USAGE
    try:
        manifest = load_manifest(args.manifest)
    except ManifestError as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return USAGE
    say(args, "%s installer (dazinstall %s)\n" % (manifest.name, __version__))
    return COMMANDS[args.command](args, manifest, select(args, manifest))
