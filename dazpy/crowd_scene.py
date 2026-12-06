"""Put a planned crowd into the scene with instance groups (dhu.10).

:mod:`dazpy.crowd` plans where background figures go; this module places
them. Every clone in one ``DzInstanceGroupNode`` shares its source node and
material, so one billboard instanced 30 times is the same person 30 times.
:func:`build_instanced_crowd` therefore makes one instance group per distinct
source (a baked card from :mod:`dazpy.impostor`, or a low-poly figure),
spreads the members across the sources so neighbours differ, and adds seeded
yaw/scale jitter to hide repeats.

Each source stays visible and stands in for one of its own members: an
instance of a hidden node does not render in Iray (confirmed live, 4.24).
The whole crowd, sources included, goes under one group node. Nodes added
from a script leave no undo item, so remove a crowd with :func:`remove_crowd`,
not ``daz_undo``. Building needs no viewport redraw lock: 50 nodes build in
~30 ms because Studio does not redraw while a script runs (dhu.8 probe).

Units: cm, degrees; yaw 0 faces +Z (``YRotate``), as in :mod:`dazpy.crowd`.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ._node import DazNode, NodeIdentifier
from .impostor import REMOVE_TREE_JS
from ._script_builder import ScriptBuilder
from .exceptions import DazError

if TYPE_CHECKING:
    from ._client import DazClient

__all__ = [
    "CrowdMember",
    "InstancedCrowd",
    "assign_sources",
    "jitter_members",
    "build_instanced_crowd",
    "remove_crowd",
    "orient_crowd",
]


@dataclass(frozen=True)
class CrowdMember:
    """One crowd member: ground position, yaw and uniform scale."""

    x: float
    z: float
    y: float = 0.0
    yaw: float = 0.0
    scale: float = 1.0


def assign_sources(count: int, sources: int, seed: int = 0) -> list[int]:
    """Source index for each of *count* members: as even as possible
    (counts differ by at most one), in a seeded shuffled order so the same
    source rarely stands next to itself."""
    if sources < 1:
        raise ValueError("need at least one source")
    order = [i % sources for i in range(count)]
    random.Random(seed).shuffle(order)
    return order


def jitter_members(members: Sequence[CrowdMember], seed: int = 0, yaw_deg: float = 0.0,
                   scale_frac: float = 0.0) -> list[CrowdMember]:
    """Copies of *members* with yaw +/- *yaw_deg* and scale x (1 +/- *scale_frac*),
    uniform and seeded, so two runs with one seed give the same crowd."""
    if yaw_deg < 0 or not 0 <= scale_frac < 1:
        raise ValueError("yaw_deg must be >= 0 and scale_frac in [0, 1)")
    rng = random.Random(seed)
    out = []
    for m in members:
        dyaw = rng.uniform(-yaw_deg, yaw_deg)
        dscale = rng.uniform(-scale_frac, scale_frac)
        out.append(replace(m, yaw=m.yaw + dyaw, scale=m.scale * (1.0 + dscale)))
    return out


_BUILD_JS = """
var a = getArguments()[0];
var t0 = new Date().getTime();
var group = new DzGroupNode();
group.setName(a.name); group.setLabel(a.label);
Scene.addNode(group);
var report = [];
for (var s = 0; s < a.sources.length; s++) {
    var spec = a.sources[s];
    var src = Scene.findNodeByLabel(spec.ref) || Scene.findNode(spec.ref);
    if (!src) { Scene.removeNode(group); throw "Crowd source not found: " + spec.ref; }
    group.addNodeChild(src, false);
    if (!spec.members.length) { src.setVisible(false); report.push({source: src.getLabel(), members: 0}); continue; }
    // The source itself is the first member (instances of a hidden node don't render).
    var first = spec.members[0];
    src.setVisible(true);
    src.setWSPos(new DzVec3(first[0], first[1], first[2]));
    src.getXRotControl().setValue(0); src.getZRotControl().setValue(0);
    src.getYRotControl().setValue(first[3]);
    src.getScaleControl().setValue(first[4]);
    var items = 0;
    if (spec.members.length > 1) {
        var ig = new DzInstanceGroupNode();
        ig.setName(a.name + "_" + s); ig.setLabel(src.getLabel() + " instances");
        Scene.addNode(ig);
        ig.getTargetControl().setValue(src);
        group.addNodeChild(ig, false);
        ig.beginItemEdit();
        for (var i = 1; i < spec.members.length; i++) {
            var m = spec.members[i], it = ig.createItem();
            it.setPosition(m[0], m[1], m[2]);
            it.setRotation(0, m[3], 0);
            it.setScale(1, 1, 1, m[4]);
            items++;
        }
        ig.finishItemEdit();
    }
    report.push({source: src.getLabel(), members: 1 + items});
}
return {element_id: group.elementID, label: group.getLabel(), sources: report,
        build_ms: new Date().getTime() - t0};
"""

_REMOVE_JS = REMOVE_TREE_JS  # one bone-aware remover for crowds and bakes


@dataclass
class InstancedCrowd:
    """Result of :func:`build_instanced_crowd`.

    Attributes:
        group: The group node holding the whole crowd (pass its label to
            :func:`remove_crowd`).
        label: The group's label.
        members_by_source: Members per source label (the source counts as one).
        build_ms: Time the build script took inside Studio.
    """

    group: DazNode
    label: str
    members_by_source: dict[str, int]
    build_ms: int

    @property
    def count(self) -> int:
        """Total members, sources included."""
        return sum(self.members_by_source.values())


def build_instanced_crowd(client: DazClient, sources: Sequence[str],
                          members: Sequence[CrowdMember], *, label: str = "Crowd",
                          seed: int = 0, yaw_jitter_deg: float = 0.0,
                          scale_jitter: float = 0.0) -> InstancedCrowd:
    """Place *members* using *sources* (labels or names of cards or figures).

    Members are spread evenly over the sources (:func:`assign_sources`) and
    jittered (:func:`jitter_members`); each source moves to its first member
    and the rest become items of one instance group per source. Everything
    goes under a new group node called *label*. A source left with no
    members is moved into the group and hidden.

    Raises:
        DazError: If a source is not in the scene (nothing is left behind).
    """
    if not sources:
        raise ValueError("need at least one source")
    placed = jitter_members(members, seed, yaw_jitter_deg, scale_jitter)
    which = assign_sources(len(placed), len(sources), seed)
    per_source: list[list[list[float]]] = [[] for _ in sources]
    for member, index in zip(placed, which):
        per_source[index].append([member.x, member.y, member.z, member.yaw, member.scale])
    args = {"label": label,
            "name": "".join(ch if ch.isalnum() else "_" for ch in label) or "Crowd",
            "sources": [{"ref": ref, "members": rows} for ref, rows in zip(sources, per_source)]}
    info = client.execute(ScriptBuilder.iife(_BUILD_JS), args).value
    if not info:
        raise DazError("Crowd build returned nothing")
    return InstancedCrowd(
        group=DazNode(client, NodeIdentifier(str(int(info["element_id"])), kind="element_id")),
        label=info["label"],
        members_by_source={r["source"]: int(r["members"]) for r in info["sources"]},
        build_ms=int(info.get("build_ms") or 0))


def remove_crowd(client: DazClient, label: str, *, timeout: float = 300.0) -> int:
    """Remove the crowd group *label* and everything under it (sources and
    real figures too; a figure goes with its skeleton).

    Args:
        client: Connected client.
        label: The crowd's group node label.
        timeout: Seconds to wait; removing real figures can take a while.

    Returns:
        Nodes removed (0 if no such group).
    """
    return int(client.execute(ScriptBuilder.iife(_REMOVE_JS), {"node": label},
                              timeout=timeout).value or 0)


_ORIENT_JS = """
var a = getArguments()[0];
var root = Scene.findNodeByLabel(a.node) || Scene.findNode(a.node);
if (!root) return null;
var cx = a.camera[0], cz = a.camera[1];
function yawTo(p) { return Math.atan2(cx - p.x, cz - p.z) * 180 / Math.PI; }
var cards = 0, items = 0;
for (var i = 0; i < root.getNumNodeChildren(); i++) {
    var n = root.getNodeChild(i);
    if (n.className() == "DzInstanceGroupNode") {
        var base = n.getWSPos();
        n.beginItemEdit();
        for (var k = 0; k < n.getNumberOfGroupItems(); k++) {
            var it = n.getGroupItem(k), lp = it.getPositionValues();
            it.setRotation(0, yawTo(new DzVec3(base.x + lp.x, 0, base.z + lp.z)), 0);
            items++;
        }
        n.finishItemEdit();
    } else if (n.className() != "DzFigure" && n.getObject()) {
        n.getXRotControl().setValue(0); n.getZRotControl().setValue(0);
        n.getYRotControl().setValue(yawTo(n.getWSPos()));
        cards++;
    }
}
return {cards: cards, items: items};
"""


def orient_crowd(client: DazClient, label: str, camera_xz: tuple[float, float]) -> int:
    """Turn every card and instance item in crowd *label* to face the camera,
    around the vertical axis only (``YRotate``; X and Z rotation stay 0).

    Run it again after the camera moves. Figures (``DzFigure``) in the group
    are left alone: a flat card must face the lens, a real figure need not.
    The yaw convention matches :func:`dazpy.crowd.facing_yaw`.

    Args:
        client: Connected client.
        label: The crowd's group node label.
        camera_xz: Camera ground position ``(x, z)`` in cm.

    Returns:
        Cards and instance items turned.

    Raises:
        DazError: If there is no group called *label*.
    """
    info = client.execute(ScriptBuilder.iife(_ORIENT_JS),
                          {"node": label, "camera": [float(camera_xz[0]), float(camera_xz[1])]}).value
    if info is None:
        raise DazError(f"Crowd group not found: {label!r}")
    return int(info["cards"]) + int(info["items"])
