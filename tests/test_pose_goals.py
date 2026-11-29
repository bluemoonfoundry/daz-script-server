"""Goal helpers: named goals and free-form targets -> solver targets + finger dials."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy.math3 import Vec3  # noqa: E402
from pose_fixtures import load_rig  # noqa: E402

from dazpy._interaction_profile import ANCHOR_SURFACE_RADIUS  # noqa: E402
from dazpy._pose_rig import G9_UPPER_BODY, HAND_DIAL_SUFFIXES, forward_kinematics  # noqa: E402
from dazpy._pose_solver import DirectionTarget, PositionTarget  # noqa: E402
from dazpy._pose_goals import (  # noqa: E402
    FINGER_PRESETS, GOALS, SurfaceBox, custom_plan, goal_plan,
)

# A table in front of the rest-pose figure (Bob stands at z ~ 76, faces +Z).
TABLE = SurfaceBox("Table", Vec3(-60.0, 0.0, 90.0), Vec3(60.0, 100.0, 170.0))
SPINE = {"spine1", "spine2", "spine3", "spine4", "neck1", "neck2", "head"}


def _plan(goal, **kw):
    return goal_plan(goal, load_rig(), G9_UPPER_BODY, **kw)


def _pos(plan, name):
    return next(t for t in plan.targets if isinstance(t, PositionTarget) and t.name == name)


def _seg_dist(p, a, b):
    ab = b - a
    t = max(0.0, min(1.0, (p - a).dot(ab) / ab.dot(ab)))
    return p.distance(a + ab * t), t


def test_every_goal_builds_targets():
    kw = {"fold_arms": {}, "cover_face": {}, "hand_behind_neck": {"side": "right"},
          "chin_in_hands": {"surface": TABLE},
          "hand_on_surface": {"side": "left", "surface": TABLE}}
    assert set(kw) == set(GOALS)
    for goal in GOALS:
        plan = _plan(goal, **kw[goal])
        assert plan.targets, goal
        assert plan.label == goal


def test_fold_arms_targets_opposite_upper_arms():
    plan = _plan("fold_arms")
    fk = forward_kinematics(load_rig())
    for side, other, joint in (("right", "left", "l_upperarm"), ("left", "right", "r_upperarm")):
        palm = _pos(plan, f"{side}_hand").point
        elbow = _pos(plan, f"{other}_elbow").point   # where the folded upper arm is aimed
        dist, frac = _seg_dist(palm, fk[joint][0], elbow)
        assert abs(dist - ANCHOR_SURFACE_RADIUS["shoulder"]) < 2.0, (side, dist)
        assert 0.25 <= frac <= 0.6, (side, frac)
    assert plan.fingers["body_ctrl_lHandGrasp"] > 0
    assert plan.fingers["body_ctrl_rHandGrasp"] > 0


def test_chin_in_hands_plants_elbows_on_surface():
    plan = _plan("chin_in_hands", surface=TABLE)
    want_y = TABLE.top_y + ANCHOR_SURFACE_RADIUS["elbow"]
    for side in ("left", "right"):
        p = _pos(plan, f"{side}_elbow").point
        assert abs(p.y - want_y) <= 0.5
        assert TABLE.min.x <= p.x <= TABLE.max.x and TABLE.min.z <= p.z <= TABLE.max.z
    assert SPINE <= set(plan.free_bones)


def test_hand_behind_neck_points_elbow_out():
    plan = _plan("hand_behind_neck", side="right")
    fk = forward_kinematics(load_rig())
    shoulder = fk["r_upperarm"][0]
    elbow = _pos(plan, "right_elbow")
    assert elbow.weight < 1.0
    assert abs(elbow.point.x) > abs(shoulder.x)
    assert elbow.point.y > shoulder.y


def test_allow_spine_false_excludes_spine():
    plan = _plan("fold_arms", allow_spine=False)
    assert not SPINE & set(plan.free_bones)


def test_unknown_goal_lists_valid_goals():
    with pytest.raises(ValueError) as e:
        _plan("juggle")
    for g in GOALS:
        assert g in str(e.value)


def test_surface_goal_without_surface_raises():
    with pytest.raises(ValueError, match="surface"):
        _plan("chin_in_hands")


def test_custom_plan_maps_effectors_and_resolves():
    spot = Vec3(20.0, 110.0, 100.0)
    entry = {"effector": "left_hand", "at": {"node": "Cup"}, "palm": "down", "fingers": "flat"}
    plan = custom_plan([entry], load_rig(), G9_UPPER_BODY, resolve=lambda e: spot)
    pos = [t for t in plan.targets if isinstance(t, PositionTarget)]
    dirs = [t for t in plan.targets if isinstance(t, DirectionTarget)]
    assert pos[0].effector.bone == "l_hand_anchor" and pos[0].point == spot
    assert dirs[0].bone == "l_hand_anchor"
    assert dirs[0].world_direction.distance(Vec3(0.0, -1.0, 0.0)) < 1e-9
    flat = FINGER_PRESETS["flat"]
    for suffix in HAND_DIAL_SUFFIXES:
        assert plan.fingers[f"body_ctrl_l{suffix}"] == flat.get(suffix, 0.0)
    assert plan.label == "targets"


def test_custom_plan_rejects_bad_effector():
    with pytest.raises(ValueError) as e:
        custom_plan([{"effector": "tail", "at": [0, 0, 0]}], load_rig(), G9_UPPER_BODY,
                    resolve=lambda e: Vec3(0, 0, 0))
    for name in ("left_hand", "right_hand", "left_elbow", "right_elbow", "head"):
        assert name in str(e.value)


def test_body_contact_goals_anchor_palms_on_the_body():
    # Targets on the figure itself move with the spine: cover_face anchors the
    # palms on the head bone, hand_behind_neck on a neck bone.
    from dazpy._pose_solver import ContactTarget
    face = _plan("cover_face")
    anchors = {t.name: t.anchor.bone for t in face.targets if isinstance(t, ContactTarget)}
    assert anchors == {"left_hand": "head", "right_hand": "head"}
    neck = _plan("hand_behind_neck", side="left")
    anchors = {t.name: t.anchor.bone for t in neck.targets if isinstance(t, ContactTarget)}
    assert anchors == {"left_hand": "neck2"}


def test_arm_goals_stiffen_the_spine():
    # Goals the arms can do alone make the spine stiffer than the default lean.
    from dazpy._pose_solver import G9_SPINE_WEIGHTS
    for goal, kw in (("cover_face", {}), ("hand_behind_neck", {"side": "left"}),
                     ("hand_on_surface", {"side": "left", "surface": TABLE})):
        plan = _plan(goal, **kw)
        for b in ("spine1", "spine2", "spine3"):
            assert plan.stiffness[b] > G9_SPINE_WEIGHTS[b], (goal, b)


def _with_euler(rig, **eulers):
    import dataclasses
    bones = dict(rig.bones)
    for name, e in eulers.items():
        bones[name] = dataclasses.replace(bones[name], euler=e)
    return dataclasses.replace(rig, bones=bones)


def test_hand_on_surface_palm_faces_world_down_with_tilted_hip():
    # The tabletop is level in the world, whatever the hips do.
    rig = _with_euler(load_rig(), hip=(20.0, 0.0, 0.0))
    plan = goal_plan("hand_on_surface", rig, G9_UPPER_BODY, side="left", surface=TABLE)
    palm = next(t for t in plan.targets if isinstance(t, DirectionTarget) and t.name == "left_palm")
    assert palm.world_direction.distance(Vec3(0.0, -1.0, 0.0)) < 1e-9


def test_head_hints_follow_the_current_head():
    # A head the user already turned keeps its facing: hints start from it.
    from dazpy._pose_solver import G9_SPINE_WEIGHTS, SolveOptions, solve_staged
    rig = _with_euler(load_rig(), neck1=(0.0, 20.0, 0.0), neck2=(0.0, 20.0, 0.0),
                      head=(0.0, 20.0, 0.0))
    plan = goal_plan("cover_face", rig, G9_UPPER_BODY)
    sol = solve_staged(rig, plan.targets, plan.free_bones,
                       SolveOptions(bone_weights={**G9_SPINE_WEIGHTS, **plan.stiffness}),
                       body_bones=SPINE)
    for b in ("neck1", "neck2", "head"):
        assert sol.angles[b] == rig.bones[b].euler, (b, sol.angles[b])


def test_custom_array_directions_are_in_the_figure_frame():
    import dataclasses
    from pose_fixtures import rotated_root_rig, ROOT_TURN
    rig = rotated_root_rig(load_rig())
    entry = {"effector": "left_hand", "at": [0, 0, 0], "palm": [0, 0, 1]}
    plan = custom_plan([entry], rig, G9_UPPER_BODY, resolve=lambda e: Vec3(0, 0, 0))
    d = next(t for t in plan.targets if isinstance(t, DirectionTarget))
    assert d.world_direction.distance(ROOT_TURN.rotate(Vec3(0, 0, 1))) < 1e-9
