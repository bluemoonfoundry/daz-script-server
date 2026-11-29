"""Upper-body rig model: one live read, then exact forward kinematics in Python.

Setting a Genesis 9 bone rotation in Studio costs ~10 ms (corrective morphs
re-evaluate), so the pose solver never searches inside Studio. It reads the
chain once (:func:`read_pose_rig`) and composes world transforms here
(:func:`forward_kinematics`), which reproduces Studio's ``getWSPos`` /
``getWSRot`` exactly (verified against live fixtures).

Per-generation rig specifics (bone names, hand dials) live in a
:class:`RigMapping`; version 1 ships :data:`G9_UPPER_BODY` only.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .exceptions import UnsupportedRigError
from .math3 import Quat, Vec3
from ._script_builder import ScriptBuilder

if TYPE_CHECKING:
    from ._skeleton import DazSkeleton

Euler = tuple[float, float, float]
AXES = ("x", "y", "z")

HAND_DIAL_SUFFIXES: tuple[str, ...] = (
    "HandFist", "HandGrasp", "HandRelax", "HandSpread", "FingersGrasp", "FingersFist",
    "ThumbGrasp", "ThumbFist", "ThumbBend", "IndexBend", "MidBend", "RingBend", "PinkyBend",
)


@dataclass(frozen=True)
class RigBone:
    """One bone as read from Studio (``orientation`` already in math3 convention)."""

    name: str
    parent: str | None
    rotation_order: str
    origin: Vec3
    orientation: Quat
    euler: Euler
    translation: Vec3
    limits: dict[str, tuple[float, float]]


@dataclass(frozen=True)
class PoseRig:
    """The chain the solver works on, plus the transform of the node above ``hip``.

    ``bones`` is ordered parents before children.
    """

    figure_label: str
    root_name: str
    root_ws_pos: Vec3
    root_ws_rot: Quat
    root_origin: Vec3
    bones: dict[str, RigBone]
    dial_names: frozenset[str]
    root_scale: float = 1.0     # the figure's world scale (General Scale up the chain)

    def to_dict(self) -> dict[str, Any]:
        return {
            "figure_label": self.figure_label,
            "root_name": self.root_name,
            "root_ws_pos": self.root_ws_pos.to_list(),
            "root_ws_rot": self.root_ws_rot.to_dict(),
            "root_origin": self.root_origin.to_list(),
            "bones": [
                {
                    "name": b.name,
                    "parent": b.parent,
                    "rotation_order": b.rotation_order,
                    "origin": b.origin.to_list(),
                    "orientation": b.orientation.to_dict(),
                    "euler": list(b.euler),
                    "translation": b.translation.to_list(),
                    "limits": {k: list(v) for k, v in b.limits.items()},
                }
                for b in self.bones.values()
            ],
            "dial_names": sorted(self.dial_names),
            "root_scale": self.root_scale,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> PoseRig:
        bones = {}
        for b in d["bones"]:
            bones[b["name"]] = RigBone(
                name=b["name"],
                parent=b["parent"],
                rotation_order=b["rotation_order"],
                origin=Vec3.from_list(b["origin"]),
                orientation=Quat.from_dict(b["orientation"]),
                euler=_euler(b["euler"]),
                translation=Vec3.from_list(b["translation"]),
                limits={k: (float(v[0]), float(v[1])) for k, v in b["limits"].items()},
            )
        return cls(
            figure_label=d["figure_label"],
            root_name=d["root_name"],
            root_ws_pos=Vec3.from_list(d["root_ws_pos"]),
            root_ws_rot=Quat.from_dict(d["root_ws_rot"]),
            root_origin=Vec3.from_list(d["root_origin"]),
            bones=bones,
            dial_names=frozenset(d.get("dial_names", ())),
            root_scale=float(d.get("root_scale", 1.0)),
        )


@dataclass(frozen=True)
class RigMapping:
    """Which bones play which role on one figure generation."""

    generation: str
    spine: tuple[str, ...]
    neck: tuple[str, ...]
    arms: dict[str, tuple[str, str, str, str]]
    palm: dict[str, str]
    elbow: dict[str, str]
    head: str
    dial_prefix: dict[str, str]
    pelvis: str = "hip"

    def free_bones(self, allow_spine: bool) -> list[str]:
        """Bones the solver may rotate (spine/neck/head only with *allow_spine*)."""
        out: list[str] = []
        if allow_spine:
            out += [*self.spine, *self.neck, self.head]
        for side in ("left", "right"):
            out += list(self.arms[side])
        return out

    def dial_specs(self) -> list[list[str]]:
        """``[hand bone, dial property]`` for every hand pose dial the solver may set."""
        return [[self.arms[side][3], f"{self.dial_prefix[side]}{suffix}"]
                for side in ("left", "right") for suffix in HAND_DIAL_SUFFIXES]

    def read_bones(self) -> list[str]:
        """Every bone :func:`read_pose_rig` reads, parents before children."""
        out = [self.pelvis, *self.spine, *self.neck, self.head]
        for side in ("left", "right"):
            out += [*self.arms[side], self.palm[side]]
        return out


G9_UPPER_BODY = RigMapping(
    generation="Genesis 9",
    spine=("spine1", "spine2", "spine3", "spine4"),
    neck=("neck1", "neck2"),
    arms={
        "left": ("l_shoulder", "l_upperarm", "l_forearm", "l_hand"),
        "right": ("r_shoulder", "r_upperarm", "r_forearm", "r_hand"),
    },
    palm={"left": "l_hand_anchor", "right": "r_hand_anchor"},
    elbow={"left": "l_forearm", "right": "r_forearm"},
    head="head",
    dial_prefix={"left": "body_ctrl_l", "right": "body_ctrl_r"},
)

_MAPPINGS: tuple[RigMapping, ...] = (G9_UPPER_BODY,)


def detect_mapping(bone_names: Iterable[str]) -> RigMapping:
    """The supported mapping whose bones are all present, else :class:`UnsupportedRigError`."""
    names = set(bone_names)
    for m in _MAPPINGS:
        if all(b in names for b in m.read_bones()):
            return m
    looked = ", ".join(G9_UPPER_BODY.read_bones())
    missing = ", ".join(b for b in G9_UPPER_BODY.read_bones() if b not in names)
    raise UnsupportedRigError(
        "Upper-body posing supports Genesis 9 figures only. "
        f"Looked for bones: {looked}. Missing: {missing}."
    )


# One read of the chain. ``_readRig(sk, names, dials, withWs)`` is shared with
# scripts/record_pose_rig_fixture.py. Plain ES3 so it runs on DS4 and DS6.
READ_RIG_JS = r"""
function _v3(v) { return [v.x, v.y, v.z]; }
function _q(q) { return {x: q.x, y: q.y, z: q.z, w: q.w}; }
// dials: [[hand bone name, dial property name], ...], looked up by name (a
// property scan of every bone costs ~0.4 s). withWs adds Studio's own world
// transforms per bone (fixtures only; the solver doesn't need them).
function _readRig(sk, names, dials, withWs) {
  var out = {figure_label: sk.getLabel(), bones: [], missing: [], dial_names: []};
  var first = sk.findBone(names[0]);
  var root = first ? first.getNodeParent() : sk;
  var scale = 1.0;
  for (var n = root; n; n = n.getNodeParent()) {
    if (n.getScaleControl) scale *= n.getScaleControl().getValue();
  }
  out.root = {name: root.getName(), ws_pos: _v3(root.getWSPos()), ws_rot: _q(root.getWSRot()),
              origin: _v3(root.getOrigin()), scale: scale};
  for (var i = 0; i < names.length; i++) {
    var b = sk.findBone(names[i]);
    if (!b) { out.missing.push(names[i]); continue; }
    var p = b.getNodeParent();
    var xc = b.getXRotControl(), yc = b.getYRotControl(), zc = b.getZRotControl();
    var rec = {
      name: b.getName(),
      parent: (i == 0 || !p) ? null : p.getName(),
      rotation_order: b.getRotationOrder().toString(),
      origin: _v3(b.getOrigin()),
      orientation: _q(b.getOrientation()),
      euler: [xc.getValue(), yc.getValue(), zc.getValue()],
      translation: [b.getXPosControl().getValue(), b.getYPosControl().getValue(),
                    b.getZPosControl().getValue()],
      limits: {x: [xc.getMin(), xc.getMax()], y: [yc.getMin(), yc.getMax()],
               z: [zc.getMin(), zc.getMax()]}
    };
    if (withWs) { rec.ws_pos = _v3(b.getWSPos()); rec.ws_rot = _q(b.getWSRot()); }
    out.bones.push(rec);
  }
  for (var d = 0; d < dials.length; d++) {
    var hb = sk.findBone(dials[d][0]);
    if (hb && hb.findProperty(dials[d][1])) out.dial_names.push(dials[d][1]);
  }
  return out;
}
"""


def _euler(v: Any) -> Euler:
    return (float(v[0]), float(v[1]), float(v[2]))


def rig_from_raw(raw: Mapping[str, Any]) -> PoseRig:
    """Build a :class:`PoseRig` from the read script's result (DzQuat convention)."""
    if raw.get("missing"):
        raise UnsupportedRigError(
            "Upper-body posing supports Genesis 9 figures only. "
            f"Looked for bones: {', '.join(G9_UPPER_BODY.read_bones())}. "
            f"Missing: {', '.join(raw['missing'])}."
        )
    root = raw["root"]
    bones: dict[str, RigBone] = {}
    for b in raw["bones"]:
        bones[b["name"]] = RigBone(
            name=b["name"],
            parent=b["parent"],
            rotation_order=str(b["rotation_order"]),
            origin=Vec3.from_list(b["origin"]),
            orientation=Quat.from_dz(b["orientation"]),
            euler=_euler(b["euler"]),
            translation=Vec3.from_list(b["translation"]),
            limits={a: (float(b["limits"][a][0]), float(b["limits"][a][1])) for a in AXES},
        )
    return PoseRig(
        figure_label=str(raw.get("figure_label", "")),
        root_name=str(root["name"]),
        root_ws_pos=Vec3.from_list(root["ws_pos"]),
        root_ws_rot=Quat.from_dz(root["ws_rot"]),
        root_origin=Vec3.from_list(root["origin"]),
        bones=bones,
        dial_names=frozenset(raw.get("dial_names", ())),
        root_scale=float(root.get("scale", 1.0)),
    )


def read_pose_rig(skeleton: DazSkeleton, mapping: RigMapping) -> PoseRig:
    """Read every bone the mapping needs, plus the hand dial names, in one ``execute``."""
    body = (
        READ_RIG_JS
        + f"\nreturn _readRig(_node, {ScriptBuilder.to_js(mapping.read_bones())},"
        f" {ScriptBuilder.to_js(mapping.dial_specs())}, false);"
    )
    raw = skeleton._client.execute(skeleton._skeleton_body(body)).value
    if not raw:
        from .exceptions import NodeNotFoundError
        raise NodeNotFoundError("Figure not found in the scene.")
    return rig_from_raw(raw)


def forward_kinematics(
    rig: PoseRig, angles: Mapping[str, Euler] | None = None
) -> dict[str, tuple[Vec3, Quat]]:
    """World (joint origin, rotation) of every rig bone; *angles* override per bone."""
    out: dict[str, tuple[Vec3, Quat]] = {}
    for b in rig.bones.values():
        if b.parent is None or b.parent not in out:
            ppos, prot, porigin = rig.root_ws_pos, rig.root_ws_rot, rig.root_origin
        else:
            ppos, prot = out[b.parent]
            porigin = rig.bones[b.parent].origin
        x, y, z = angles[b.name] if angles is not None and b.name in angles else b.euler
        local = Quat.from_dz_euler(x, y, z, rotation_order=b.rotation_order,
                                   orientation=b.orientation)
        pos = ppos + prot.rotate((b.origin - porigin + b.translation) * rig.root_scale)
        out[b.name] = (pos, prot.multiply(local))
    return out


def world_point(fk: Mapping[str, tuple[Vec3, Quat]], bone: str, local_offset: Vec3) -> Vec3:
    """A point given in *bone*'s frame (offset from its joint origin), in world space."""
    pos, rot = fk[bone]
    return pos + rot.rotate(local_offset)
