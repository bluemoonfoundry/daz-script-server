"""Damped-least-squares pose solver with joint limits, run entirely in Python.

Works on a :class:`~dazpy._pose_rig.PoseRig` (one live read) and never touches
Studio: every iteration is Python FK. Targets are weighted world positions of
bone points (palms, elbows, head) and bone-axis directions (palm facing).

The Jacobian uses each channel's world rotation axis, found by a central
difference of the bone's local rotation (0.5 deg), so one iteration costs a
single FK pass: a point *p* downstream of joint *j* moves ``ω_j × (p − P_j)``.
"""
from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Union

from .math3 import Quat, Vec3
from ._pose_rig import AXES, Euler, PoseRig, forward_kinematics, world_point

_STEP_DEG = 0.5          # central-difference step for channel axes
_MAX_STEP_DEG = 10.0     # largest change of one channel per iteration
_DIR_SCALE = 6.0 / math.radians(15.0)   # 15 deg of direction error ~ 6 cm at weight 1
_STALL_CM = 0.05
_DEG = math.pi / 180.0


@dataclass(frozen=True)
class Effector:
    """A point fixed in *bone*'s frame, offset from its joint origin."""

    bone: str
    local_offset: Vec3 = field(default_factory=Vec3.zero)


@dataclass(frozen=True)
class PositionTarget:
    name: str
    effector: Effector
    point: Vec3
    weight: float = 1.0
    tolerance_cm: float = 1.5
    required: bool = True      # False: a soft hint, never counted as unreached


@dataclass(frozen=True)
class DirectionTarget:
    """Turn *bone* so ``rot.rotate(local_axis)`` points along *world_direction*."""

    name: str
    bone: str
    local_axis: Vec3
    world_direction: Vec3
    weight: float = 0.5
    tolerance_deg: float = 15.0
    required: bool = True


@dataclass(frozen=True)
class ContactTarget:
    """Bring *effector* to *anchor*, a point on another bone that moves with the body.

    For contacts on the figure itself (palms under the chin), so the solver
    can move both sides instead of chasing a point fixed in advance.
    """

    name: str
    effector: Effector
    anchor: Effector
    weight: float = 1.0
    tolerance_cm: float = 1.5
    required: bool = True      # False: a soft hint, never counted as unreached


Target = Union[PositionTarget, DirectionTarget, ContactTarget]


def _goal_point(fk, t: PositionTarget | ContactTarget) -> Vec3:
    if isinstance(t, ContactTarget):
        return world_point(fk, t.anchor.bone, t.anchor.local_offset)
    return t.point


@dataclass(frozen=True)
class SolveOptions:
    """Solver knobs. A higher entry in *bone_weights* makes that bone stiffer (default 1.0)."""

    max_iterations: int = 60
    damping: float = 0.5
    rest_weight: float = 0.02
    bone_weights: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class TargetResidual:
    name: str
    kind: Literal["position", "direction"]
    error: float
    tolerance: float
    reached: bool
    required: bool = True

    def to_dict(self) -> dict[str, Any]:
        unit = "cm" if self.kind == "position" else "deg"
        out = {"name": self.name, "kind": self.kind, f"error_{unit}": round(self.error, 2),
               f"tolerance_{unit}": self.tolerance, "reached": self.reached}
        if not self.required:
            out["hint"] = True
        return out


def all_reached(residuals: Sequence[TargetResidual]) -> bool:
    """Every required target within tolerance (soft hints don't count)."""
    return all(r.reached for r in residuals if r.required)


@dataclass(frozen=True)
class PoseSolution:
    angles: dict[str, Euler]
    residuals: list[TargetResidual]
    iterations: int
    converged: bool
    solve_ms: float


# Spine/neck stiffness so a lean spreads over several joints instead of the
# lowest one taking it all (it has the longest lever). spine4 has only
# +-15 deg of bend, so it is stiffer still.
G9_SPINE_WEIGHTS: dict[str, float] = {
    "spine1": 2.0, "spine2": 1.5, "spine3": 1.5, "spine4": 3.0,
    "neck1": 3.0, "neck2": 3.0, "head": 3.0,
}


# ── residuals ─────────────────────────────────────────────────────────────

def _unit(v: Vec3) -> Vec3:
    n = v.length()
    return v / n if n > 1e-12 else v


def _angle_deg(a: Vec3, b: Vec3) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, _unit(a).dot(_unit(b))))))


def _residuals_from_fk(fk, targets: Sequence[Target]) -> list[TargetResidual]:
    out = []
    for t in targets:
        if isinstance(t, (PositionTarget, ContactTarget)):
            err = world_point(fk, t.effector.bone, t.effector.local_offset).distance(
                _goal_point(fk, t))
            out.append(TargetResidual(t.name, "position", err, t.tolerance_cm,
                                      err <= t.tolerance_cm, t.required))
        else:
            got = fk[t.bone][1].rotate(t.local_axis)
            err = _angle_deg(got, t.world_direction)
            out.append(TargetResidual(t.name, "direction", err, t.tolerance_deg,
                                      err <= t.tolerance_deg, t.required))
    return out


def evaluate_residuals(rig: PoseRig, angles: Mapping[str, Euler],
                       targets: Sequence[Target]) -> list[TargetResidual]:
    """Per-target error for *angles* (cm for positions, degrees for directions)."""
    return _residuals_from_fk(forward_kinematics(rig, angles), targets)


def _error_vector(fk, targets: Sequence[Target]) -> list[float]:
    e: list[float] = []
    for t in targets:
        if isinstance(t, (PositionTarget, ContactTarget)):
            d = (world_point(fk, t.effector.bone, t.effector.local_offset)
                 - _goal_point(fk, t)) * t.weight
        else:
            got = _unit(fk[t.bone][1].rotate(t.local_axis))
            d = (got - _unit(t.world_direction)) * (t.weight * _DIR_SCALE)
        e += [d.x, d.y, d.z]
    return e


def _norm(v: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


# ── Jacobian ──────────────────────────────────────────────────────────────

def _log(q: Quat) -> Vec3:
    """Rotation vector (axis * angle, radians) of a unit quaternion."""
    if q.w < 0:
        q = Quat(-q.x, -q.y, -q.z, -q.w)
    v = Vec3(q.x, q.y, q.z)
    s = v.length()
    if s < 1e-12:
        return v * 2.0
    return v * (2.0 * math.atan2(s, q.w) / s)


def _channel_axes(rig: PoseRig, fk, angles: Mapping[str, Euler],
                  variables: Sequence[tuple[str, int]]) -> list[Vec3]:
    """World rotation axis of each variable channel, in radians per degree."""
    out = []
    for bone, ax in variables:
        b = rig.bones[bone]
        prot = fk[b.parent][1] if b.parent in fk else rig.root_ws_rot
        base = list(angles[bone])
        inv = Quat.from_dz_euler(*base, rotation_order=b.rotation_order,
                                 orientation=b.orientation).conjugate()
        vs = []
        for sign in (1.0, -1.0):
            p = list(base)
            p[ax] += sign * _STEP_DEG
            q = Quat.from_dz_euler(*p, rotation_order=b.rotation_order, orientation=b.orientation)
            vs.append(_log(q.multiply(inv)))
        out.append(prot.rotate((vs[0] - vs[1]) / (2.0 * _STEP_DEG)))
    return out


def _ancestry(rig: PoseRig) -> dict[str, set[str]]:
    """bone -> itself and every rig ancestor."""
    anc: dict[str, set[str]] = {}
    for b in rig.bones.values():
        anc[b.name] = {b.name} | (anc[b.parent] if b.parent in anc else set())
    return anc


def _jacobian(rig, fk, angles, variables, targets, anc) -> list[list[float]]:
    axes = _channel_axes(rig, fk, angles, variables)
    rows: list[list[float]] = []
    zero = Vec3(0.0, 0.0, 0.0)
    for t in targets:
        cols = []
        if isinstance(t, (PositionTarget, ContactTarget)):
            bone = t.effector.bone
            p = world_point(fk, bone, t.effector.local_offset)
            abone = t.anchor.bone if isinstance(t, ContactTarget) else None
            a = world_point(fk, abone, t.anchor.local_offset) if abone else None
            for (vb, _ax), w in zip(variables, axes):
                c = w.cross(p - fk[vb][0]) if vb in anc[bone] else zero
                if abone and vb in anc[abone]:     # the anchor moves too
                    c = c - w.cross(a - fk[vb][0])
                cols.append(c * t.weight)
        else:
            bone = t.bone
            p = _unit(fk[bone][1].rotate(t.local_axis))
            scale = t.weight * _DIR_SCALE
            for (vb, _ax), w in zip(variables, axes):
                cols.append(w.cross(p) * scale if vb in anc[bone] else zero)
        rows += [[c.x for c in cols], [c.y for c in cols], [c.z for c in cols]]
    return rows


def _cholesky_solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    low = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = a[i][j] - sum(low[i][k] * low[j][k] for k in range(j))
            if i == j:
                low[i][i] = math.sqrt(max(s, 1e-12))
            else:
                low[i][j] = s / low[j][j]
    y = [0.0] * n
    for i in range(n):
        y[i] = (b[i] - sum(low[i][k] * y[k] for k in range(i))) / low[i][i]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (y[i] - sum(low[k][i] * x[k] for k in range(i + 1, n))) / low[i][i]
    return x


# ── solve ─────────────────────────────────────────────────────────────────

def solve_pose(rig: PoseRig, targets: Sequence[Target], free_bones: Sequence[str],
               options: SolveOptions = SolveOptions()) -> PoseSolution:
    """Solve the free bones' angles toward *targets*, within joint limits.

    Starts from the rig's current angles. Stops when every target is within
    its tolerance, on a stall, or at ``max_iterations``; always returns the
    best attempt found.
    """
    t0 = time.perf_counter()
    for b in free_bones:
        if b not in rig.bones:
            raise ValueError(f"Free bone {b!r} is not in the rig.")
    angles: dict[str, list[float]] = {b: list(rig.bones[b].euler) for b in free_bones}
    start = {b: list(v) for b, v in angles.items()}
    variables = [(b, i) for b in free_bones for i, a in enumerate(AXES)
                 if rig.bones[b].limits[a][0] < rig.bones[b].limits[a][1]]
    limits = [rig.bones[b].limits[AXES[i]] for b, i in variables]
    stiff = [options.bone_weights.get(b, 1.0) for b, _ in variables]
    anc = _ancestry(rig)

    def frozen(a):
        return {k: (v[0], v[1], v[2]) for k, v in a.items()}

    fk = forward_kinematics(rig, frozen(angles))
    err = _error_vector(fk, targets)
    cost = _norm(err)
    history = [cost]
    lam = options.damping
    rest2 = options.rest_weight ** 2
    iterations = 0

    while iterations < options.max_iterations:
        if all_reached(_residuals_from_fk(fk, targets)):
            break
        if len(history) >= 4 and history[-4] - history[-1] < _STALL_CM:
            break
        jac = _jacobian(rig, fk, frozen(angles), variables, targets, anc)
        q = [angles[b][i] for b, i in variables]
        q0 = [start[b][i] for b, i in variables]
        accepted = False
        for _attempt in range(5):
            step = _dls_step(jac, err, q, q0, limits, stiff, lam, rest2)
            biggest = max((abs(s) for s in step), default=0.0)
            if biggest > _MAX_STEP_DEG:
                step = [s * _MAX_STEP_DEG / biggest for s in step]
            trial = {b: list(v) for b, v in angles.items()}
            for (b, i), s, (lo, hi) in zip(variables, step, limits):
                trial[b][i] = min(hi, max(lo, trial[b][i] + s))
            tfk = forward_kinematics(rig, frozen(trial))
            terr = _error_vector(tfk, targets)
            tcost = _norm(terr)
            if tcost < cost:
                angles, fk, err, cost = trial, tfk, terr, tcost
                lam = max(options.damping * 0.1, lam / 2.0)
                accepted = True
                break
            lam *= 3.0
        iterations += 1
        history.append(cost)
        if not accepted:
            break

    result = frozen(angles)
    residuals = _residuals_from_fk(fk, targets)
    return PoseSolution(
        angles=result,
        residuals=residuals,
        iterations=iterations,
        converged=all_reached(residuals),
        solve_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _dls_step(jac, err, q, q0, limits, stiff, lam, rest2) -> list[float]:
    """One damped step; channels at a limit that the step pushes outward are held."""
    n = len(q)
    active = list(range(n))
    step = [0.0] * n
    for _ in range(4):
        m = len(active)
        a = [[0.0] * m for _ in range(m)]
        g = [0.0] * m
        for r, row in enumerate(jac):
            vals = [row[j] for j in active]
            er = err[r]
            for i in range(m):
                vi = vals[i]
                if vi == 0.0:
                    continue
                g[i] -= vi * er
                ai = a[i]
                for k in range(i + 1):
                    ai[k] += vi * vals[k]
        for i, j in enumerate(active):
            a[i][i] += (lam * lam + rest2) * stiff[j]
            g[i] -= rest2 * stiff[j] * (q[j] - q0[j])
        for i in range(m):
            for k in range(i):
                a[k][i] = a[i][k]
        sol = _cholesky_solve(a, g) if m else []
        step = [0.0] * n
        for i, j in enumerate(active):
            step[j] = sol[i]
        blocked = [j for j in active
                   if (q[j] >= limits[j][1] - 1e-9 and step[j] > 0)
                   or (q[j] <= limits[j][0] + 1e-9 and step[j] < 0)]
        if not blocked:
            break
        active = [j for j in active if j not in blocked]
    return step


def _score(sol: PoseSolution) -> tuple[bool, float]:
    return (sol.converged, -sum(r.error / r.tolerance for r in sol.residuals if r.required))


def solve_staged(rig: PoseRig, targets: Sequence[Target], free_bones: Sequence[str],
                 options: SolveOptions = SolveOptions(), *,
                 body_bones: Sequence[str] = ()) -> PoseSolution:
    """Solve with the limbs first; free the *body_bones* (spine, neck) only if needed.

    If the non-body bones alone meet every target, the body stays exactly as
    it was. Otherwise all *free_bones* are solved from the current pose and
    the better of the two attempts is returned. ``angles`` always covers every
    free bone.
    """
    body = set(body_bones)
    limbs = [b for b in free_bones if b not in body]
    if not limbs or len(limbs) == len(free_bones):
        return solve_pose(rig, targets, free_bones, options)
    first = solve_pose(rig, targets, limbs, options)
    keep = {b: rig.bones[b].euler for b in free_bones if b in body}
    if first.converged:
        return PoseSolution({**first.angles, **keep}, first.residuals, first.iterations,
                            True, first.solve_ms)
    second = solve_pose(rig, targets, free_bones, options)
    total_ms = first.solve_ms + second.solve_ms
    iters = first.iterations + second.iterations
    if _score(second) >= _score(first):
        return PoseSolution(second.angles, second.residuals, iters, second.converged, total_ms)
    return PoseSolution({**first.angles, **keep}, first.residuals, iters, False, total_ms)
