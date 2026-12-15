"""Unit tests for installer/dazinstall (no Studio, no network)."""
import hashlib
import io
import json
import plistlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "installer"))

from dazinstall import apply, verify  # noqa: E402
from dazinstall.detect import inspect_mac_root, macho_arch  # noqa: E402
from dazinstall.manifest import load_manifest, parse_version  # noqa: E402
from dazinstall.preflight import find_existing, run_preflight  # noqa: E402
from dazinstall.source import DirectorySource, GitHubSource, SourceError  # noqa: E402

MANIFEST = load_manifest(Path(__file__).resolve().parent.parent / "installer" / "manifests" / "dazscriptserver.json")


def fake_studio(base: Path, major: int, version: str, arch_cpu: int = 0x01000007) -> Path:
    """Build a macOS-shaped Studio tree. Returns the root folder."""
    root = base / ("DAZStudio%d 64-bit" % major)
    contents = root / "DAZStudio.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
    (contents / "MacOS" / "DAZStudio").write_bytes(struct.pack("<II", 0xFEEDFACF, arch_cpu) + b"\0" * 32)
    (contents / "PlugIns" if major >= 6 else root / "plugins").mkdir(parents=True)
    return root


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = Path(self.tmp.name)
        import os
        os.environ["DAZ_INSTALLER_HOME"] = str(self.t / "state")
        self.addCleanup(os.environ.pop, "DAZ_INSTALLER_HOME", None)

    def release_dir(self, tag="v9.9.9", content=b"NEW-PLUGIN"):
        d = self.t / "rel"
        d.mkdir(exist_ok=True)
        (d / "RELEASE").write_text(tag)
        for v in MANIFEST.variants:
            for a in v.artifacts.values():
                (d / a.asset).write_bytes(content + a.asset.encode())
        return d

    def target(self, major, version, arch=0x01000007):
        root = fake_studio(self.t / "apps", major, version, arch)
        inst = inspect_mac_root(root)
        v = MANIFEST.resolve(inst.major, inst.version)
        return apply.Target(inst, v, v.artifact_for("macos", inst.arch))


class TestResolution(unittest.TestCase):
    def pick(self, major, ver):
        v = MANIFEST.resolve(major, parse_version(ver))
        return v.id if v else None

    def test_variants(self):
        self.assertEqual(self.pick(4, "4.24.0.3"), "ds4")
        self.assertEqual(self.pick(6, "6.26.2026.30901"), "ds6-current")
        self.assertEqual(self.pick(6, "6.27.1.1"), "ds6-current")
        self.assertEqual(self.pick(6, "6.25.0.1"), "ds6-legacy")
        self.assertIsNone(self.pick(4, "4.0.0.1"))
        self.assertIsNone(self.pick(3, "3.1"))

    def test_legacy_is_pinned_to_old_release(self):
        self.assertEqual(MANIFEST.resolve(6, parse_version("6.25")).release, "v2.9.3")


class TestDetect(Base):
    def test_macho_arch(self):
        root = fake_studio(self.t, 4, "4.24.0.3", 0x0100000C)
        self.assertEqual(macho_arch(root / "DAZStudio.app/Contents/MacOS/DAZStudio"), "arm64")

    def test_plugin_dirs_differ_by_major(self):
        ds4 = inspect_mac_root(fake_studio(self.t, 4, "4.24.0.3"))
        ds6 = inspect_mac_root(fake_studio(self.t, 6, "6.26.1.1"))
        self.assertEqual(ds4.plugin_dir.name, "plugins")
        self.assertEqual(ds6.plugin_dir.parts[-2:], ("Contents", "PlugIns"))

    def test_arch_selects_asset(self):
        t = self.target(4, "4.24.0.3", 0x0100000C)
        self.assertIn("AppleSilicon", t.artifact.asset)

    def test_not_a_studio(self):
        (self.t / "empty").mkdir()
        self.assertIsNone(inspect_mac_root(self.t / "empty"))


class TestInstall(Base):
    def run_install(self, targets, **kw):
        return apply.install(MANIFEST, targets, DirectorySource(self.release_dir()), **kw)

    def test_fresh_install_places_canonical_name(self):
        t = self.target(6, "6.26.1.1")
        [r] = self.run_install([t])
        self.assertEqual(r.status, "installed")
        self.assertEqual(t.dest.name, "libdsp_DazScriptServer.dylib")
        self.assertTrue(t.dest.is_file())
        self.assertEqual(apply.read_receipt(MANIFEST, t.key)["release"], "v9.9.9")

    def test_dry_run_changes_nothing(self):
        t = self.target(4, "4.24.0.3")
        [r] = self.run_install([t], dry_run=True)
        self.assertEqual(r.status, "would-install")
        self.assertFalse(t.dest.exists())

    def test_second_run_is_up_to_date(self):
        t = self.target(4, "4.24.0.3")
        self.run_install([t])
        [r] = self.run_install([t])
        self.assertEqual(r.status, "up-to-date")

    def test_replaces_stale_copies_anywhere_and_backs_up_outside_plugins(self):
        t = self.target(4, "4.24.0.3")
        old = t.install.plugin_dir / "DazScriptServer" / "DazScriptServer-ds4-macos-AppleSilicon.dylib"
        old.parent.mkdir()
        old.write_bytes(b"OLD")
        [r] = self.run_install([t])
        self.assertEqual(r.status, "installed")
        self.assertFalse(old.exists())
        self.assertEqual(find_existing(t.install.plugin_dir, MANIFEST.existing), [t.dest])
        backups = list((self.t / "state" / "backups").rglob("0_*"))
        self.assertEqual(backups[0].read_bytes(), b"OLD")

    def test_checksum_mismatch_leaves_old_file_untouched(self):
        t = self.target(4, "4.24.0.3")
        t.dest.write_bytes(b"OLD")
        rel = self.release_dir()
        (rel / "SHA256SUMS").write_text("%s  %s\n" % ("0" * 64, t.artifact.asset))
        [r] = apply.install(MANIFEST, [t], DirectorySource(rel))
        self.assertEqual(r.status, "failed")
        self.assertIn("checksum", r.message)
        self.assertEqual(t.dest.read_bytes(), b"OLD")

    def test_missing_asset_fails_cleanly(self):
        t = self.target(4, "4.24.0.3")
        rel = self.release_dir()
        (rel / t.artifact.asset).unlink()
        [r] = apply.install(MANIFEST, [t], DirectorySource(rel))
        self.assertEqual(r.status, "failed")

    def test_failure_on_second_target_rolls_back_first(self):
        t4, t6 = self.target(4, "4.24.0.3"), self.target(6, "6.26.1.1")
        t4.dest.write_bytes(b"OLD4")
        real = apply.os.replace
        calls = []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(src, dst)
        apply.os.replace = flaky
        self.addCleanup(setattr, apply.os, "replace", real)
        results = self.run_install([t4, t6])
        self.assertTrue(all(r.status == "failed" for r in results))
        self.assertEqual(t4.dest.read_bytes(), b"OLD4")
        self.assertFalse(t6.dest.exists())
        self.assertIsNone(apply.read_receipt(MANIFEST, t4.key))

    def test_uninstall_then_rollback_restores(self):
        t = self.target(6, "6.26.1.1")
        self.run_install([t])
        [u] = apply.uninstall(MANIFEST, [t.install])
        self.assertEqual(u.status, "uninstalled")
        self.assertFalse(t.dest.exists())
        [rb] = apply.rollback(MANIFEST, [t.install])
        self.assertEqual(rb.status, "rolled-back")
        self.assertTrue(t.dest.exists())

    def test_rollback_of_upgrade_restores_previous(self):
        t = self.target(4, "4.24.0.3")
        t.dest.write_bytes(b"OLD")
        self.run_install([t])
        apply.rollback(MANIFEST, [t.install])
        self.assertEqual(t.dest.read_bytes(), b"OLD")


class TestPreflight(Base):
    def test_unsupported_studio_blocks(self):
        inst = inspect_mac_root(fake_studio(self.t, 4, "4.0.0.1"))
        checks = run_preflight(inst, MANIFEST.resolve(4, inst.version), MANIFEST, running=lambda i: [])
        self.assertEqual(checks[0].status, "fail")

    def test_running_studio_blocks(self):
        t = self.target(4, "4.24.0.3")
        checks = run_preflight(t.install, t.variant, MANIFEST, port_probe=lambda p: False, running=lambda i: ["pid"])
        self.assertEqual([c.id for c in checks if c.status == "fail"], ["not_running"])

    def test_port_in_use_only_warns(self):
        t = self.target(4, "4.24.0.3")
        checks = run_preflight(t.install, t.variant, MANIFEST, port_probe=lambda p: True, running=lambda i: [])
        self.assertEqual([c.status for c in checks if c.id == "port"], ["warn"])

    def test_unwritable_plugin_dir_blocks(self):
        t = self.target(4, "4.24.0.3")
        t.install.plugin_dir.chmod(0o555)
        self.addCleanup(t.install.plugin_dir.chmod, 0o755)
        checks = run_preflight(t.install, t.variant, MANIFEST, port_probe=lambda p: False, running=lambda i: [])
        self.assertIn("writable", [c.id for c in checks if c.status == "fail"])


class TestLogVerdict(Base):
    def log(self, text):
        p = self.t / "log.txt"
        p.write_text(text)
        return p

    def test_loaded_ds6_and_ds4_styles(self):
        p = self.log("2026-11-14 12:27:26.560 [VERBOSE] :: \tlibdsp_X.dylib successfully loaded\n"
                     "2026-11-14 12:27:27.000 [VERBOSE] :: \tDazScriptServer.dylib\n")
        self.assertEqual(verify.read_log_verdict(p, "libdsp_X.dylib").status, "loaded")
        self.assertEqual(verify.read_log_verdict(p, "DazScriptServer.dylib").status, "loaded")

    def test_rejected_uses_last_mention(self):
        p = self.log("2026-11-14 12:20:19.069 [WARNING] :: \tlibdsp_X.dylib cannot be loaded - it requires a newer version of Daz Studio\n")
        v = verify.read_log_verdict(p, "libdsp_X.dylib")
        self.assertEqual(v.status, "rejected")
        self.assertIn("newer version", v.detail)

    def test_since_ignores_old_sessions(self):
        from datetime import datetime
        p = self.log("2026-11-14 12:20:19.069 [VERBOSE] :: \tlibdsp_X.dylib successfully loaded\n")
        self.assertEqual(verify.read_log_verdict(p, "libdsp_X.dylib", datetime(2026, 12, 1)).status, "not-seen")

    def test_no_log(self):
        self.assertEqual(verify.read_log_verdict(self.t / "nope", "x").status, "no-log")


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestGitHubSource(Base):
    def test_parses_digest_and_refuses_unverifiable(self):
        payload = json.dumps({"tag_name": "v1.0.0", "assets": [
            {"name": "a.bin", "size": 3, "digest": "sha256:" + hashlib.sha256(b"abc").hexdigest(),
             "browser_download_url": "http://x/a"},
            {"name": "b.bin", "size": 3, "browser_download_url": "http://x/b"}]}).encode()

        def opener(req, timeout=0):
            return FakeResp(b"abc" if req.full_url.startswith("http://x/") else payload)
        src = GitHubSource("o/r", opener=opener)
        rel = src.release("latest")
        self.assertEqual(rel.version, "1.0.0")
        self.assertTrue(src.fetch(rel.assets["a.bin"], self.t).is_file())
        with self.assertRaises(SourceError):
            src.fetch(rel.assets["b.bin"], self.t)

    def test_tampered_download_rejected(self):
        payload = json.dumps({"tag_name": "v1", "assets": [
            {"name": "a.bin", "size": 3, "digest": "sha256:" + "1" * 64, "browser_download_url": "http://x/a"}]}).encode()
        src = GitHubSource("o/r", opener=lambda req, timeout=0: FakeResp(
            b"abc" if req.full_url.startswith("http://x/") else payload))
        with self.assertRaises(SourceError):
            src.fetch(src.release("latest").assets["a.bin"], self.t)


if __name__ == "__main__":
    unittest.main()
