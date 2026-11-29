"""Pose rig model, live read and Python forward kinematics (Genesis 9 upper body).

FK is checked against Studio's own getWSPos/getWSRot, recorded live from the
user's G9 figure "Bob" by scripts/record_pose_rig_fixture.py.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy.math3 import Quat, Vec3  # noqa: E402
from dazpy._node import NodeIdentifier  # noqa: E402
from dazpy_fakes import mock_client  # noqa: E402
from pose_fixtures import (  # noqa: E402
    load_raw, load_rig, move_point, quat_angle_deg, rotated_root_rig,
)

from dazpy._pose_rig import (  # noqa: E402
    G9_UPPER_BODY, PoseRig, detect_mapping, forward_kinematics, read_pose_rig, world_point,
)
from dazpy.exceptions import UnsupportedRigError  # noqa: E402


def _assert_fk_matches(rig, ws, angles=None):
    fk = forward_kinematics(rig, angles)
    assert set(ws) <= set(fk)
    for name, rec in ws.items():
        pos, rot = fk[name]
        studio_pos = Vec3.from_list(rec["pos"])
        studio_rot = Quat.from_dz(rec["rot"])
        assert pos.distance(studio_pos) < 0.01, (name, pos, studio_pos)
        assert quat_angle_deg(rot, studio_rot) < 0.01, (name, rot, studio_rot)


def test_fk_matches_studio_at_rest():
    _assert_fk_matches(load_rig("g9_bob_rest"), load_raw("g9_bob_rest")["ws"])


def test_fk_matches_studio_at_test_angles():
    _assert_fk_matches(load_rig("g9_bob_test_angles"), load_raw("g9_bob_test_angles")["ws"])


def test_fk_angles_override_matches_recorded():
    posed_raw = load_raw("g9_bob_test_angles")
    posed = load_rig("g9_bob_test_angles")
    # The values Studio actually applied (after limits) for the test-angle bones.
    angles = {n: posed.bones[n].euler for n in posed_raw["test_angles"]}
    _assert_fk_matches(load_rig("g9_bob_rest"), posed_raw["ws"], angles)


def test_fk_follows_rotated_root():
    rig = load_rig()
    rest = forward_kinematics(rig)
    turned = forward_kinematics(rotated_root_rig(rig))
    for name, (pos, _rot) in rest.items():
        assert turned[name][0].distance(move_point(pos)) < 1e-6, name


def test_world_point_offset_in_bone_frame():
    fk = forward_kinematics(load_rig())
    pos, rot = fk["l_hand"]
    want = pos + rot.rotate(Vec3(0, 0, 5))
    assert world_point(fk, "l_hand", Vec3(0, 0, 5)).distance(want) < 1e-9


def test_detect_mapping_accepts_g9():
    names = [b["name"] for b in load_raw()["bones"]]
    assert detect_mapping(names) is G9_UPPER_BODY


def test_detect_mapping_rejects_genesis8():
    with pytest.raises(UnsupportedRigError) as e:
        detect_mapping(["hip", "abdomenLower", "lShldrBend", "lForearmBend", "lHand"])
    assert "l_upperarm" in str(e.value)


def test_read_pose_rig_single_execute():
    from dazpy._skeleton import DazSkeleton
    client = mock_client(return_value=load_raw())
    rig = read_pose_rig(DazSkeleton(client, NodeIdentifier("Genesis9")), G9_UPPER_BODY)
    assert client.execute.call_count == 1
    assert rig.bones["l_forearm"].limits["z"] == (0.0, 0.0)


def test_pose_rig_round_trips_dict():
    rig = load_rig()
    assert PoseRig.from_dict(rig.to_dict()) == rig


def test_fk_scales_with_figure_scale():
    import dataclasses
    rig = load_rig()
    rest = forward_kinematics(rig)
    small = forward_kinematics(dataclasses.replace(rig, root_scale=0.9))
    for name, (pos, _rot) in rest.items():
        want = rig.root_ws_pos + (pos - rig.root_ws_pos) * 0.9
        assert small[name][0].distance(want) < 1e-6, name
    assert PoseRig.from_dict(dataclasses.replace(rig, root_scale=0.9).to_dict()).root_scale == 0.9
