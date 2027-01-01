"""Manifest loading and variant resolution (which build suits which Studio)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

Version = Tuple[int, ...]


class ManifestError(ValueError):
    pass


def parse_version(text: str) -> Version:
    parts = []
    for piece in str(text).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    if not parts:
        raise ManifestError("not a version: %r" % (text,))
    return tuple(parts)


def cmp_version(a: Version, b: Version) -> int:
    n = max(len(a), len(b))
    a, b = a + (0,) * (n - len(a)), b + (0,) * (n - len(b))
    return (a > b) - (a < b)


@dataclass(frozen=True)
class Artifact:
    asset: str
    install_as: str


@dataclass(frozen=True)
class Variant:
    id: str
    label: str
    studio_major: int
    min_version: Version
    max_exclusive: Optional[Version]
    release: str  # "latest" or an exact tag
    artifacts: Dict[str, Artifact]
    notes: str = ""

    def accepts(self, major: int, version: Version) -> bool:
        if major != self.studio_major or cmp_version(version, self.min_version) < 0:
            return False
        return self.max_exclusive is None or cmp_version(version, self.max_exclusive) < 0

    def artifact_for(self, platform: str, arch: Optional[str]) -> Optional[Artifact]:
        for key in (f"{platform}-{arch}" if arch else None, platform):
            if key and key in self.artifacts:
                return self.artifacts[key]
        return None


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    repo: str
    variants: List[Variant]
    existing: List[str] = field(default_factory=list)
    health_port: Optional[int] = None

    def resolve(self, major: int, version: Version) -> Optional[Variant]:
        for v in self.variants:
            if v.accepts(major, version):
                return v
        return None

    def supported_summary(self) -> str:
        out = []
        for v in self.variants:
            hi = "" if v.max_exclusive is None else " to <%s" % ".".join(map(str, v.max_exclusive))
            out.append("%s (%s+%s)" % (v.label, ".".join(map(str, v.min_version)), hi))
        return "; ".join(out)


def _need(d: dict, key: str, ctx: str):
    if key not in d:
        raise ManifestError("%s: missing %r" % (ctx, key))
    return d[key]


def parse_manifest(data: dict) -> Manifest:
    if data.get("schema") != 1:
        raise ManifestError("unsupported manifest schema %r" % (data.get("schema"),))
    src = _need(data, "source", "manifest")
    if src.get("type") != "github-release":
        raise ManifestError("unsupported source type %r" % (src.get("type"),))
    variants = []
    for raw in _need(data, "variants", "manifest"):
        vid = _need(raw, "id", "variant")
        studio = _need(raw, "studio", vid)
        arts = {}
        for key, a in _need(raw, "artifacts", vid).items():
            arts[key] = Artifact(_need(a, "asset", vid), _need(a, "install_as", vid))
        mx = studio.get("max_exclusive")
        variants.append(Variant(
            id=vid, label=raw.get("label", vid),
            studio_major=int(_need(studio, "major", vid)),
            min_version=parse_version(studio.get("min", "0")),
            max_exclusive=parse_version(mx) if mx else None,
            release=raw.get("release", "latest"), artifacts=arts, notes=raw.get("notes", "")))
    return Manifest(id=_need(data, "id", "manifest"), name=data.get("name", data["id"]),
                    repo=_need(src, "repo", "source"), variants=variants,
                    existing=list(data.get("existing", [])), health_port=data.get("health_port"))


def load_manifest(path: Path) -> Manifest:
    try:
        return parse_manifest(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError("cannot read manifest %s: %s" % (path, exc))
