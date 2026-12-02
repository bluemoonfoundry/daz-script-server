"""Apply a solved upper-body pose: one read, a Python solve, one write with read-back.

Studio is touched exactly twice per pose: :func:`~dazpy._pose_rig.read_pose_rig`
reads the chain, and a single script sets every changed rotation channel and
hand dial inside its own undo group, then reads back the effector bones so the
result is confirmed against the prediction.
"""
from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .math3 import Quat, Vec3
from ._interaction_profile import ANCHOR_SURFACE_RADIUS
from ._pose_goals import GoalPlan, SurfaceBox, custom_plan, goal_plan
from ._pose_rig import AXES, G9_UPPER_BODY, PoseRig, RigMapping, forward_kinematics, read_pose_rig
from ._pose_solver import (
    G9_SPINE_WEIGHTS, ContactTarget, PositionTarget, SolveOptions, Target, TargetResidual,
    _residuals_from_fk, all_reached, solve_staged,
)
from ._scene import DazScene
from ._script_builder import ScriptBuilder

if TYPE_CHECKING:
    from ._skeleton import DazSkeleton

_CHANGED_DEG = 0.01


@dataclass(frozen=True)
class PoseResult:
    """Outcome of :func:`pose_upper_body`.

    ``residuals`` are the solver's predictions; ``readback`` the same targets
    measured on Studio's figure after the write. ``reached`` is true when every
    read-back target is within tolerance.
    """

    figure: str
    goal: str | None
    reached: bool
    residuals: list[TargetResidual]
    readback: list[TargetResidual]
    changed_bones: list[str]
    warnings: list[str]
    timings_ms: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "figure": self.figure,
            "goal": self.goal,
            "reached": self.reached,
            "unreachable": [r.name for r in self.readback if r.required and not r.reached],
            "residuals": [r.to_dict() for r in self.residuals],
            "readback": [r.to_dict() for r in self.readback],
            "changed_bones": list(self.changed_bones),
            "warnings": list(self.warnings),
            "timings_ms": {k: round(v, 1) for k, v in self.timings_ms.items()},
        }


# ── surfaces and target points ────────────────────────────────────────────

def _box_from(d: Mapping[str, Any], label: str) -> SurfaceBox:
    def v(x):
        return Vec3.from_dict(x) if isinstance(x, Mapping) else Vec3.from_list(list(x))
    return SurfaceBox(label, v(d["min"]), v(d["max"]))


def _resolve_surface(scene: DazScene, surface: str | Mapping[str, Any]) -> SurfaceBox:
    if isinstance(surface, Mapping):
        return _box_from(surface, "box")
    node = scene.resolve_node(surface)
    bb = node.bounding_box()
    if not bb:
        raise ValueError(f"Surface {surface!r} has no geometry to rest on.")
    return _box_from(bb, str(surface))


def _make_resolver(scene: DazScene, rig: PoseRig, mapping: RigMapping):
    fk = forward_kinematics(rig)

    def resolve(entry: Mapping[str, Any]) -> Vec3:
        at = entry.get("at")
        if isinstance(at, (list, tuple)) and len(at) == 3:
            return Vec3.from_list([float(x) for x in at])
        if not isinstance(at, Mapping):
            raise ValueError("Target 'at' must be [x, y, z], {node, bone?, offset?} or {surface}.")
        if "surface" in at:
            box = _resolve_surface(scene, at["surface"])
            eff = str(entry.get("effector", ""))
            side = "left" if eff.startswith("left") else "right"
            sh = fk[mapping.arms[side][1]][0]
            m = 8.0
            x = min(box.max.x - m, max(box.min.x + m, sh.x))
            z = min(box.max.z - m, max(box.min.z + m, sh.z))
            lift = ANCHOR_SURFACE_RADIUS["elbow"] if eff.endswith("elbow") else 1.0
            return Vec3(x, box.top_y + lift, z)
        if "node" in at:
            node = scene.resolve_node(at["node"])
            if at.get("bone"):
                node = node.find_bone(at["bone"])
            pos = node.position
            if not pos:
                raise ValueError(f"Node {at['node']!r} has no position.")
            off = at.get("offset") or [0, 0, 0]
            return Vec3.from_dict(pos) + Vec3.from_list([float(x) for x in off])
        raise ValueError("Target 'at' must be [x, y, z], {node, bone?, offset?} or {surface}.")

    return resolve


# ── write ─────────────────────────────────────────────────────────────────

def _target_bones(targets: Sequence[Target]) -> list[str]:
    """Every bone a target measures, so the write can read them all back."""
    out: list[str] = []
    for t in targets:
        if isinstance(t, ContactTarget):
            bones = [t.effector.bone, t.anchor.bone]
        elif isinstance(t, PositionTarget):
            bones = [t.effector.bone]
        else:
            bones = [t.bone]
        out += [b for b in bones if b not in out]
    return out


def _write_body(rig: PoseRig, mapping: RigMapping, angles: Mapping[str, Sequence[float]],
                fingers: Mapping[str, float], readback: Sequence[str],
                label: str) -> tuple[str, list[str]]:
    """One script: open an undo group, set channels and dials, read back, close the group.

    The group opens and closes inside this script: a hold opened in a separate
    request records nothing on DS4 (live-verified), so the pose would not be
    undoable and Ctrl+Z would undo whatever came before it. ``UndoStack`` is
    called directly because Studio 6's global ``beginUndo()``/``acceptUndo()``
    record nothing when run through the server (live-verified, bd dj0n).
    """
    lines = ["// __pose_write__", "var _missing = [];", "UndoStack.beginHold();", "try {"]
    changed: list[str] = []
    for bone, eul in angles.items():
        cur = rig.bones[bone].euler
        for i, axis in enumerate(AXES):
            lo, hi = rig.bones[bone].limits[axis]
            if lo >= hi or abs(eul[i] - cur[i]) <= _CHANGED_DEG:
                continue
            lines.append(f"_node.findBone({ScriptBuilder.to_js(bone)})"
                         f".get{axis.upper()}RotControl().setValue({float(eul[i])!r});")
            if bone not in changed:
                changed.append(bone)
    hands = {mapping.dial_prefix[s]: mapping.arms[s][3] for s in mapping.dial_prefix}
    for name, value in fingers.items():
        hand = next(h for p, h in hands.items() if name.startswith(p))
        lines.append(
            f"(function(){{ var _p = _node.findBone({ScriptBuilder.to_js(hand)})"
            f".findProperty({ScriptBuilder.to_js(name)});"
            f" if (_p) _p.setValue({float(value)!r}); else _missing.push({ScriptBuilder.to_js(name)}); }})();"
        )
    lines.append(f"var _rb = {ScriptBuilder.to_js(list(readback))};")
    lines.append(
        "var _out = {};"
        " for (var _i = 0; _i < _rb.length; _i++) {"
        " var _b = _node.findBone(_rb[_i]); var _p = _b.getWSPos(); var _r = _b.getWSRot();"
        " _out[_rb[_i]] = {pos: [_p.x, _p.y, _p.z], rot: {x: _r.x, y: _r.y, z: _r.z, w: _r.w}}; }"
        f" UndoStack.accept({ScriptBuilder.to_js(label)});"
        " return {readback: _out, missing_dials: _missing};"
    )
    lines.append("} catch (_e) { UndoStack.cancel(); throw _e; }")
    return "\n".join(lines), changed


def _readback_residuals(raw: Mapping[str, Any], targets: Sequence[Target]) -> list[TargetResidual]:
    fk = {b: (Vec3.from_list(v["pos"]), Quat.from_dz(v["rot"])) for b, v in raw.items()}
    return _residuals_from_fk(fk, targets)


# ── entry point ───────────────────────────────────────────────────────────

def pose_upper_body(
    skeleton: DazSkeleton,
    *,
    goal: str | None = None,
    targets: Sequence[Mapping[str, Any]] | None = None,
    side: str | None = None,
    surface: str | Mapping[str, Any] | None = None,
    allow_spine: bool = True,
) -> PoseResult:
    """Pose a Genesis 9 figure's upper body to a named goal or free-form targets.

    Exactly one of *goal* / *targets* is required. *surface* is a node label or
    an explicit box ``{"min": [x, y, z], "max": [x, y, z]}``. Always applies the
    best attempt within joint limits, in one undo step; check ``reached``.

    Raises:
        ValueError: Bad arguments (both/neither of goal and targets, unknown goal...).
        UnsupportedRigError: The figure isn't Genesis 9 (nothing is changed).
        NodeNotFoundError / AmbiguousNodeError: A surface or node label doesn't
            resolve (nothing is changed).
    """
    if (goal is None) == (targets is None):
        raise ValueError("Pass exactly one of goal or targets.")
    t0 = time.perf_counter()
    client = skeleton._client
    scene = DazScene(client)
    mapping = G9_UPPER_BODY
    box = _resolve_surface(scene, surface) if surface is not None else None
    rig = read_pose_rig(skeleton, mapping)   # raises UnsupportedRigError for non-G9
    if goal is not None:
        plan: GoalPlan = goal_plan(goal, rig, mapping, side=side, surface=box,
                                   allow_spine=allow_spine)
    else:
        plan = custom_plan(targets or [], rig, mapping,
                           resolve=_make_resolver(scene, rig, mapping), allow_spine=allow_spine)
    t_read = time.perf_counter()

    # Limbs first; the spine and neck move only if the arms can't do it alone.
    sol = solve_staged(rig, plan.targets, plan.free_bones,
                       SolveOptions(bone_weights={**G9_SPINE_WEIGHTS, **plan.stiffness}),
                       body_bones=[*mapping.spine, *mapping.neck, mapping.head])
    t_solve = time.perf_counter()

    warnings: list[str] = []
    fingers = {}
    for name, value in plan.fingers.items():
        if name in rig.dial_names:
            fingers[name] = value
        else:
            warnings.append(f"Hand dial {name} is not on this figure; fingers skipped for it.")
    body, changed = _write_body(rig, mapping, sol.angles, fingers, _target_bones(plan.targets),
                                f"Pose: {plan.label}")
    raw = client.execute(skeleton._skeleton_body(body)).value
    if not raw:
        raise RuntimeError("The pose write returned nothing (figure removed?).")
    for name in raw.get("missing_dials") or []:
        warnings.append(f"Hand dial {name} was not found when writing; skipped.")
    readback = _readback_residuals(raw["readback"], plan.targets)
    t_end = time.perf_counter()

    return PoseResult(
        figure=rig.figure_label,
        goal=goal,
        reached=all_reached(readback),
        residuals=sol.residuals,
        readback=readback,
        changed_bones=changed,
        warnings=warnings,
        timings_ms={
            "read": (t_read - t0) * 1000.0,
            "solve": (t_solve - t_read) * 1000.0,
            "write": (t_end - t_solve) * 1000.0,
            "total": (t_end - t0) * 1000.0,
        },
    )


__all__ = ["PoseResult", "pose_upper_body"]
