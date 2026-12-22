"""Where plugin binaries come from, with integrity checking.

GitHub exposes a SHA-256 `digest` for every release asset, so no separate
checksum file is needed. A download without a digest is refused.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional


class SourceError(RuntimeError):
    pass


@dataclass(frozen=True)
class Asset:
    name: str
    size: int
    sha256: Optional[str]
    url: str = ""        # remote URL, or a local path for DirectorySource


@dataclass
class Release:
    tag: str
    assets: Dict[str, Asset]

    @property
    def version(self) -> str:
        return self.tag.lstrip("vV")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify(path: Path, asset: Asset) -> None:
    if not asset.sha256:
        raise SourceError("%s has no published SHA-256 digest; refusing to install it" % asset.name)
    got = sha256_file(path)
    if got != asset.sha256:
        raise SourceError("checksum mismatch for %s (expected %s, got %s)" % (asset.name, asset.sha256, got))


class GitHubSource:
    def __init__(self, repo: str, token: Optional[str] = None, opener: Callable = urllib.request.urlopen,
                 timeout: int = 30):
        self.repo, self.token, self._open, self.timeout = repo, token or os.environ.get("GITHUB_TOKEN"), opener, timeout

    def _request(self, url: str, accept: str) -> urllib.request.Request:
        headers = {"Accept": accept, "User-Agent": "daz-installer"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        return urllib.request.Request(url, headers=headers)

    def release(self, ref: str) -> Release:
        path = "latest" if ref == "latest" else "tags/" + ref
        url = "https://api.github.com/repos/%s/releases/%s" % (self.repo, path)
        try:
            with self._open(self._request(url, "application/vnd.github+json"), timeout=self.timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise SourceError("release %r not found in %s" % (ref, self.repo))
            raise SourceError("GitHub returned HTTP %d for %s" % (exc.code, url))
        except (urllib.error.URLError, OSError) as exc:
            raise SourceError("cannot reach GitHub (%s). Check your connection, or use --source-dir with "
                              "a folder of downloaded release files." % getattr(exc, "reason", exc))
        assets = {}
        for a in data.get("assets", []):
            digest = a.get("digest") or ""
            assets[a["name"]] = Asset(a["name"], int(a.get("size", 0)),
                                      digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else None,
                                      a["browser_download_url"])
        return Release(data["tag_name"], assets)

    def fetch(self, asset: Asset, dest_dir: Path, progress: Callable[[int, int], None] = None) -> Path:
        dest = dest_dir / asset.name
        try:
            with self._open(self._request(asset.url, "application/octet-stream"), timeout=self.timeout) as r, \
                    open(dest, "wb") as out:
                done = 0
                for chunk in iter(lambda: r.read(1 << 18), b""):
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, asset.size)
        except (urllib.error.URLError, OSError) as exc:
            raise SourceError("download of %s failed: %s" % (asset.name, getattr(exc, "reason", exc)))
        _verify(dest, asset)
        return dest


class DirectorySource:
    """A local folder of release files (offline installs, tests).

    The release tag comes from a `RELEASE` file in the folder, or defaults to the
    requested ref. If a `SHA256SUMS` file is present each file is checked against it.
    """

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        if not self.folder.is_dir():
            raise SourceError("not a directory: %s" % folder)

    def release(self, ref: str) -> Release:
        tag_file = self.folder / "RELEASE"
        tag = tag_file.read_text().strip() if tag_file.is_file() else ref
        sums = {}
        sf = self.folder / "SHA256SUMS"
        if sf.is_file():
            for line in sf.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2:
                    sums[parts[1].lstrip("*")] = parts[0].lower()
        assets = {}
        for p in sorted(self.folder.iterdir()):
            if p.is_file() and p.name not in ("RELEASE", "SHA256SUMS"):
                assets[p.name] = Asset(p.name, p.stat().st_size, sums.get(p.name) or sha256_file(p), str(p))
        return Release(tag, assets)

    def fetch(self, asset: Asset, dest_dir: Path, progress=None) -> Path:
        dest = dest_dir / asset.name
        shutil.copyfile(asset.url, dest)
        _verify(dest, asset)
        return dest


def make_staging() -> Path:
    return Path(tempfile.mkdtemp(prefix="dazinstall-"))
