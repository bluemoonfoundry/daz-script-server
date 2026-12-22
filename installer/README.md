# Daz installer (test case)

A self-contained installer that checks the user's Daz Studio setup and installs the
right DazScriptServer build for each Studio found (DS4, DS6, or just one).

- `dazinstall/`: generic engine. Knows nothing about this plugin.
- `manifests/dazscriptserver.json`: the product rules: which asset suits which
  Studio version/OS/arch, the pinned release for Studio 6.25 (v2.9.3), canonical
  install filenames, and the glob that finds old copies.
- `build_installer.py`: freezes it with PyInstaller into one executable.

A new Daz product = a new manifest; no engine change.

## Use

```
daz-script-server-installer detect                 # what Studio installs, what would be installed
daz-script-server-installer check                  # preflight only
daz-script-server-installer install --dry-run      # plan, change nothing
daz-script-server-installer install [--target ds4|ds6] [--yes]
daz-script-server-installer verify [--launch]      # reads Studio's log.txt
daz-script-server-installer status | uninstall | rollback
```

Options: `--studio-dir PATH` (skip autodetect), `--release TAG`, `--source-dir DIR`
(offline folder of release files, optional `RELEASE` and `SHA256SUMS`), `--json`.
Exit codes: 0 ok, 1 failed, 2 usage, 3 preflight blocked, 4 nothing to do.

## Behavior

- Detection: macOS from `dzInstall.ini` and `/Applications/DAZ 3D`; version from
  `Info.plist`, architecture from the Studio binary's Mach-O header.
- Preflight: supported version, build exists, Studio not running, plugin folder
  writable, port 18811 free (warning only).
- Integrity: GitHub's per-asset SHA-256 digest; a download without one is refused.
- Transaction: all downloads staged first; old copies (any name, 2 levels deep)
  moved to `~/.daz3d/installer/backups/` (never left in the plugin folder, where
  Studio would load them); atomic rename; any failure undoes every target.
- Verify: Studio logs `successfully loaded` or `cannot be loaded - requires a newer
  version`; this catches a wrong-SDK build even though the server is not auto-started.

## Known gaps

- Windows paths/version reading are written but untested (no Windows machine here);
  DS6 on Windows is assumed to use `<root>\plugins`. Use `--plugin-dir` to override.
- Unsigned binaries: macOS Gatekeeper and Windows SmartScreen will warn.
- `verify --launch` is untested against a live Studio.

## Tests / build

```
python -m pytest tests/test_installer.py
pip install pyinstaller && python installer/build_installer.py   # per OS
```
