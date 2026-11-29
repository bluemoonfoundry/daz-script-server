"""Goal helpers: turn a named goal or free-form targets into solver targets.

The solver core knows chains, targets and limits; this module knows what
"fold arms" or "chin in hands" means. Each helper reads only FK points of the
rig (shoulders, elbows, head, neck) in the figure's own frame (the ``hip``
bone's world rotation), plus a surface box where the goal needs one.

Offsets and finger dial values are tuned visually against Genesis 9 "Bob".
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .math3 import Vec3
from ._interaction_profile import ANCHOR_SURFACE_RADIUS
from ._pose_rig import HAND_DIAL_SUFFIXES, PoseRig, RigMapping, forward_kinematics
from ._pose_solver import ContactTarget, DirectionTarget, Effector, PositionTarget, Target

GOALS: tuple[str, ...] = (
    "fold_arms", "cover_face", "hand_behind_neck", "chin_in_hands", "hand_on_surface",
)
EFFECTORS: tuple[str, ...] = ("left_hand", "right_hand", "left_elbow", "right_elbow", "head")
SIDES = ("left", "right")

# Dial suffix -> value; unlisted suffixes are written as 0 so a preset fully
# replaces the previous hand pose.
FINGER_PRESETS: dict[str, dict[str, float]] = {
    "grip": {"HandGrasp": 0.7, "FingersGrasp": 0.3, "ThumbGrasp": 0.5},
    "flat": {"HandSpread": 0.1},
    "relaxed": {"HandRelax": 0.6},
    "cupped": {"HandGrasp": 0.35, "FingersGrasp": 0.2, "ThumbGrasp": 0.3},
}

# Palm outward normal in {l,r}_hand_anchor space: the hand bone's oriented -Y
# axis (its X runs wrist->fingers, +Y is the back of the hand). G9's rest
# (A-pose) palms face down and in; anchor world rotation is identity at rest.
PALM_NORMAL_LOCAL: dict[str, Vec3] = {
    "left": Vec3(-0.667, -0.744, -0.02),
    "right": Vec3(0.667, -0.744, -0.02),
}

# Body points, as offsets in a bone's frame (G9 adult; the figure frame at
# rest): in front of the face from the head joint (skull base), and behind
# the neck from neck2.
_FACE_FROM_HEAD = (4.5, 6.0, 12.0)        # x is mirrored per side
_BEHIND_NECK = (3.0, 8.0, -(ANCHOR_SURFACE_RADIUS["neck"] + 1.0))   # x mirrored per side

# Goals the arms can do alone: the spine and neck stay near where they are.
_ARMS_FIRST = {"spine1": 8.0, "spine2": 6.0, "spine3": 6.0, "spine4": 12.0,
               "neck1": 8.0, "neck2": 8.0, "head": 8.0}

_ELBOW_HINT_WEIGHT = 0.15
_ELBOW_HINT_TOL = 15.0
_ELBOW_INSET = 5.0   # chin_in_hands: elbows at least this far in from the near edge


@dataclass(frozen=True)
class SurfaceBox:
    """A world-space box whose top face a hand or elbow can rest on."""

    label: str
    min: Vec3
    max: Vec3

    @property
    def top_y(self) -> float:
        return self.max.y


@dataclass(frozen=True)
class GoalPlan:
    """What to solve for. *stiffness* overrides the solver's per-bone weights."""

    label: str
    targets: list[Target]
    free_bones: list[str]
    fingers: dict[str, float]
    stiffness: dict[str, float] = field(default_factory=dict)


class _Frame:
    """FK points and the figure's own axes (from the hip's world rotation)."""

    def __init__(self, rig: PoseRig, mapping: RigMapping) -> None:
        self.rig, self.m = rig, mapping
        self.fk = forward_kinematics(rig)
        rot = self.fk[mapping.pelvis][1]
        self.up = rot.rotate(Vec3(0, 1, 0))
        self.fwd = rot.rotate(Vec3(0, 0, 1))
        self.left = rot.rotate(Vec3(1, 0, 0))

    def p(self, bone: str) -> Vec3:
        return self.fk[bone][0]

    def sign(self, side: str) -> float:
        return 1.0 if side == "left" else -1.0

    def out(self, side: str) -> Vec3:
        return self.left * self.sign(side)

    def shoulder(self, side: str) -> Vec3:
        return self.p(self.m.arms[side][1])

    def upper_len(self, side: str) -> float:
        return self.shoulder(side).distance(self.p(self.m.elbow[side]))

    def fore_len(self, side: str) -> float:
        return self.p(self.m.elbow[side]).distance(self.p(self.m.arms[side][3]))

    def local(self, x: float, y: float, z: float, side: str = "left") -> Vec3:
        """A figure-frame vector; *x* is outward for *side*."""
        return (self.out(side) * x + self.up * y + self.fwd * z)

    def head_facing(self) -> Vec3:
        """Where the face points now (the head bone's +Z), so hints keep the user's head."""
        return self.fk[self.m.head][1].rotate(Vec3(0.0, 0.0, 1.0))

    def palm_offset(self, side: str) -> float:
        """Wrist (hand joint) to palm anchor distance."""
        return self.p(self.m.arms[side][3]).distance(self.p(self.m.palm[side]))

    def palm(self, side: str) -> Effector:
        return Effector(self.m.palm[side])

    def elbow(self, side: str) -> Effector:
        return Effector(self.m.elbow[side])


def _fingers(mapping: RigMapping, side: str, preset: str) -> dict[str, float]:
    if preset not in FINGER_PRESETS:
        raise ValueError(f"Unknown fingers {preset!r}. Valid: {', '.join(FINGER_PRESETS)}.")
    vals = FINGER_PRESETS[preset]
    return {f"{mapping.dial_prefix[side]}{s}": float(vals.get(s, 0.0)) for s in HAND_DIAL_SUFFIXES}


def _palm_dir(f: _Frame, side: str, world_dir: Vec3, weight: float = 0.5) -> DirectionTarget:
    return DirectionTarget(f"{side}_palm", f.m.palm[side], PALM_NORMAL_LOCAL[side],
                           world_dir.normalize(), weight=weight)


def _elbow_hint(f: _Frame, side: str, direction: Vec3, reach: float = 0.9,
                weight: float = _ELBOW_HINT_WEIGHT,
                tolerance: float = _ELBOW_HINT_TOL, required: bool = False) -> PositionTarget:
    """Where the elbow should point; a soft hint unless *required*."""
    point = f.shoulder(side) + direction.normalize() * (f.upper_len(side) * reach)
    return PositionTarget(f"{side}_elbow", f.elbow(side), point,
                          weight=weight, tolerance_cm=tolerance, required=required)


def _free(f: _Frame, sides: Sequence[str], allow_spine: bool) -> list[str]:
    out = [*f.m.spine, *f.m.neck, f.m.head] if allow_spine else []
    for s in sides:
        out += list(f.m.arms[s])
    return out


def _folded_upper_arm_dir(f: _Frame, side: str) -> Vec3:
    """Upper arm of a folded pose: down, forward, elbow a little in of the shoulder.

    (G9's upper-arm Z limit stops the arm hanging straight; folded elbows sit
    in front of the ribs.)
    """
    return f.local(-0.19, -0.89, 0.41, side).normalize()


# ── goals ─────────────────────────────────────────────────────────────────

def _fold_arms(f: _Frame, allow_spine: bool, **_: Any) -> GoalPlan:
    targets: list[Target] = []
    fingers: dict[str, float] = {}
    for side, other in (("left", "right"), ("right", "left")):
        hang = _folded_upper_arm_dir(f, other)
        on_arm = f.shoulder(other) + hang * (f.upper_len(other) * 0.45)
        # Skin point on the front-outer face of the opposite upper arm.
        skin_dir = f.local(0.5, 0.0, 1.0, other).normalize()
        point = on_arm + skin_dir * ANCHOR_SURFACE_RADIUS["shoulder"]
        targets.append(PositionTarget(f"{side}_hand", f.palm(side), point))
        targets.append(_palm_dir(f, side, -skin_dir))
        # Full weight: the palms are placed on this predicted upper-arm line.
        targets.append(_elbow_hint(f, side, _folded_upper_arm_dir(f, side), reach=1.0,
                                   weight=1.0, tolerance=5.0, required=True))
        fingers.update(_fingers(f.m, side, "grip"))
    return GoalPlan("fold_arms", targets, _free(f, SIDES, allow_spine), fingers)


def _face_forward(f: _Frame) -> DirectionTarget:
    """Soft hint: keep the face pointing where it points now (no tipping back or sideways)."""
    return DirectionTarget("head_facing", f.m.head, Vec3(0.0, 0.0, 1.0), f.head_facing(),
                           weight=0.25, tolerance_deg=30.0, required=False)


def _cover_face(f: _Frame, allow_spine: bool, **_: Any) -> GoalPlan:
    # Contacts on the head bone, so the palms stay on the face if the head moves.
    targets: list[Target] = []
    fingers: dict[str, float] = {}
    x, y, z = _FACE_FROM_HEAD
    for side in SIDES:
        on_face = Effector(f.m.head, Vec3(x * f.sign(side), y, z))
        targets.append(ContactTarget(f"{side}_hand", f.palm(side), on_face))
        targets.append(_palm_dir(f, side, -f.head_facing()))
        targets.append(_elbow_hint(f, side, f.local(0.2, -1.0, 0.8, side)))
        fingers.update(_fingers(f.m, side, "flat"))
    targets.append(_face_forward(f))
    return GoalPlan("cover_face", targets, _free(f, SIDES, allow_spine), fingers,
                    dict(_ARMS_FIRST))


def _hand_behind_neck(f: _Frame, allow_spine: bool, side: str | None = None, **_: Any) -> GoalPlan:
    side = _need_side(side, "hand_behind_neck")
    bx, by, bz = _BEHIND_NECK
    behind = Effector(f.m.neck[-1], Vec3(bx * f.sign(side), by, bz))
    targets: list[Target] = [
        ContactTarget(f"{side}_hand", f.palm(side), behind),
        _palm_dir(f, side, f.fwd),
        _elbow_hint(f, side, f.local(1.0, 0.6, 0.1, side)),
        _face_forward(f),
    ]
    return GoalPlan("hand_behind_neck", targets, _free(f, [side], allow_spine),
                    _fingers(f.m, side, "relaxed"), dict(_ARMS_FIRST))


def _near_edge_point(f: _Frame, box: SurfaceBox, inset: float) -> Vec3:
    """A point on the box's footprint, *inset* cm in from the edge nearest the figure."""
    centre = (box.min + box.max) * 0.5
    hip = f.p(f.m.pelvis)
    # Walk from the box centre toward the figure until leaving the footprint.
    to_fig = Vec3(hip.x - centre.x, 0.0, hip.z - centre.z)
    if to_fig.length() < 1e-6:
        return centre
    d = to_fig.normalize()
    ts = []
    for axis in ("x", "z"):
        dv = getattr(d, axis)
        if abs(dv) > 1e-9:
            lim = getattr(box.max, axis) if dv > 0 else getattr(box.min, axis)
            ts.append((lim - getattr(centre, axis)) / dv)
    t = max(0.0, min(ts) - inset)
    return centre + d * t


def _clamp_xz(p: Vec3, box: SurfaceBox, margin: float = 2.0) -> Vec3:
    def c(v, lo, hi):
        lo, hi = lo + margin, hi - margin
        return min(hi, max(lo, v)) if lo <= hi else (lo + hi) * 0.5
    return Vec3(c(p.x, box.min.x, box.max.x), p.y, c(p.z, box.min.z, box.max.z))


# Under the chin, in the head bone's frame (offset from the head joint, which
# sits at the skull base): the chin is ~6 cm below and ~10 cm in front of it,
# and a cupping palm ~3 cm below the chin. G9 adult; the head bone's frame is
# the figure frame at rest.
_UNDER_CHIN = (0.0, -9.0, 10.0)
# A planted elbow can sit a little off its spot, and a chin a little off the
# palms, and still read as "chin in hands" (judged visually at ~2 cm).
_CHIN_ELBOW_TOL = 3.0
_CHIN_CONTACT_TOL = 2.5


def _chin_in_hands(f: _Frame, allow_spine: bool, surface: SurfaceBox | None = None,
                   **_: Any) -> GoalPlan:
    """Elbows planted on the table top; palms meet under the chin wherever the lean puts it.

    The palms use contact targets on the head bone, so the solver chooses how
    far the spine and neck lean to bring the chin down to the hands.
    """
    box = _need_surface(surface, "chin_in_hands")
    elbow_y = box.top_y + ANCHOR_SURFACE_RADIUS["elbow"]
    hip = f.p(f.m.pelvis)
    edge = _near_edge_point(f, box, _ELBOW_INSET)
    edge_fwd = (edge - hip).dot(f.fwd)
    targets: list[Target] = []
    for side in SIDES:
        width = abs((f.shoulder(side) - hip).dot(f.left))
        e = hip + f.fwd * edge_fwd + f.out(side) * width
        e = _clamp_xz(Vec3(e.x, elbow_y, e.z), box)
        targets.append(PositionTarget(f"{side}_elbow", f.elbow(side), Vec3(e.x, elbow_y, e.z),
                                      tolerance_cm=_CHIN_ELBOW_TOL))
    cx, cy, cz = _UNDER_CHIN
    for side in SIDES:
        under = Vec3(cx + f.sign(side) * 3.0, cy, cz)
        targets.append(ContactTarget(f"{side}_hand", f.palm(side), Effector(f.m.head, under),
                                     tolerance_cm=_CHIN_CONTACT_TOL))
        targets.append(_palm_dir(f, side, f.up - f.out(side) * 0.5))
    # A soft hint to keep the face where it points, so the neck doesn't tip the
    # head back to meet the hands (the head still flexes chin-down into them).
    targets.append(_face_forward(f))
    fingers = {**_fingers(f.m, "left", "cupped"), **_fingers(f.m, "right", "cupped")}
    return GoalPlan("chin_in_hands", targets, _free(f, SIDES, allow_spine), fingers)


def _hand_on_surface(f: _Frame, allow_spine: bool, side: str | None = None,
                     surface: SurfaceBox | None = None, **_: Any) -> GoalPlan:
    side = _need_side(side, "hand_on_surface")
    box = _need_surface(surface, "hand_on_surface")
    sh = f.shoulder(side)
    p = _clamp_xz(Vec3(sh.x, box.top_y, sh.z) + f.out(side) * 5.0, box, margin=8.0)
    point = Vec3(p.x, box.top_y + 1.0, p.z)
    targets: list[Target] = [
        PositionTarget(f"{side}_hand", f.palm(side), point),
        _palm_dir(f, side, Vec3(0.0, -1.0, 0.0), weight=1.0),   # the tabletop is level
    ]
    return GoalPlan("hand_on_surface", targets, _free(f, [side], allow_spine),
                    _fingers(f.m, side, "flat"), dict(_ARMS_FIRST))


_GOAL_FUNCS: dict[str, Callable[..., GoalPlan]] = {
    "fold_arms": _fold_arms,
    "cover_face": _cover_face,
    "hand_behind_neck": _hand_behind_neck,
    "chin_in_hands": _chin_in_hands,
    "hand_on_surface": _hand_on_surface,
}


def _need_side(side: str | None, goal: str) -> str:
    if side not in SIDES:
        raise ValueError(f"Goal {goal!r} needs side='left' or side='right'.")
    return side


def _need_surface(surface: SurfaceBox | None, goal: str) -> SurfaceBox:
    if surface is None:
        raise ValueError(f"Goal {goal!r} needs a surface (a node label or a box).")
    return surface


def goal_plan(goal: str, rig: PoseRig, mapping: RigMapping, *, side: str | None = None,
              surface: SurfaceBox | None = None, allow_spine: bool = True) -> GoalPlan:
    """Targets, free bones and finger dials for a named goal (see :data:`GOALS`)."""
    if goal not in _GOAL_FUNCS:
        raise ValueError(f"Unknown goal {goal!r}. Valid goals: {', '.join(GOALS)}.")
    return _GOAL_FUNCS[goal](_Frame(rig, mapping), allow_spine, side=side, surface=surface)


# ── free-form targets ─────────────────────────────────────────────────────

_NAMED_DIRS = {
    "down": (0, -1, 0), "up": (0, 1, 0), "forward": (0, 0, 1), "back": (0, 0, -1),
    "out": (1, 0, 0), "in": (-1, 0, 0),
}


def _direction(f: _Frame, spec: Any, side: str, what: str) -> Vec3:
    if isinstance(spec, str):
        if spec not in _NAMED_DIRS:
            raise ValueError(f"Unknown {what} direction {spec!r}. "
                             f"Valid: {', '.join(_NAMED_DIRS)} or [x, y, z].")
        return f.local(*_NAMED_DIRS[spec], side=side).normalize()
    x, y, z = (float(c) for c in spec)
    if abs(x) + abs(y) + abs(z) < 1e-9:
        raise ValueError(f"{what} direction must not be zero.")
    # Figure frame: x = the figure's left, y = up, z = forward.
    return (f.left * x + f.up * y + f.fwd * z).normalize()


def custom_plan(targets: Sequence[Mapping[str, Any]], rig: PoseRig, mapping: RigMapping, *,
                resolve: Callable[[Mapping[str, Any]], Vec3],
                allow_spine: bool = True) -> GoalPlan:
    """Solver targets from free-form entries (``effector``, ``at``, ``palm``, ``elbow``, ``fingers``).

    *resolve* turns an entry's ``at`` into a world point (it receives the whole entry).
    """
    f = _Frame(rig, mapping)
    out: list[Target] = []
    fingers: dict[str, float] = {}
    sides: list[str] = []
    for entry in targets:
        eff = entry.get("effector")
        if eff not in EFFECTORS:
            raise ValueError(f"Unknown effector {eff!r}. Valid: {', '.join(EFFECTORS)}.")
        point = resolve(entry)
        if eff == "head":
            out.append(PositionTarget("head", Effector(mapping.head), point))
            continue
        side, part = eff.split("_")
        if side not in sides:
            sides.append(side)
        if part == "elbow":
            out.append(PositionTarget(eff, f.elbow(side), point))
            continue
        out.append(PositionTarget(eff, f.palm(side), point))
        palm = entry.get("palm")
        if palm == "toward_target":
            out.append(_palm_dir(f, side, point - f.shoulder(side)))
        elif palm is not None:
            out.append(_palm_dir(f, side, _direction(f, palm, side, "palm")))
        if entry.get("elbow") is not None:
            out.append(_elbow_hint(f, side, _direction(f, entry["elbow"], side, "elbow")))
        if entry.get("fingers") is not None:
            fingers.update(_fingers(mapping, side, entry["fingers"]))
    return GoalPlan("targets", out, _free(f, sides, allow_spine), fingers)
