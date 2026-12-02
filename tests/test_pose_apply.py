"""pose_upper_body: one read, a Python solve, one write with read-back, one undo step.

A fake Studio answers the read with the recorded Bob rig and answers the write
by running FK on the angles the write script sets, so read-back positions equal
the predicted ones unless a test shifts them.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy._client import DazClient  # noqa: E402
from dazpy._node import NodeIdentifier  # noqa: E402
from dazpy._result import ExecutionResult  # noqa: E402
from dazpy._skeleton import DazSkeleton  # noqa: E402
from dazpy.exceptions import NodeNotFoundError, UnsupportedRigError  # noqa: E402
from dazpy.math3 import Vec3  # noqa: E402
from pose_fixtures import load_raw  # noqa: E402

from dazpy._pose_rig import forward_kinematics, rig_from_raw  # noqa: E402
from dazpy._pose_apply import PoseResult, pose_upper_body  # noqa: E402

_SET = re.compile(r'findBone\("(\w+)"\)\.get([XYZ])RotControl\(\)\.setValue\((-?[\d.e+-]+)\)')
TABLE = {"min": [-60, 0, 95], "max": [60, 90, 170]}
FAR_TABLE = {"min": [-60, 0, 300], "max": [60, 90, 380]}


class FakeStudio:
    def __init__(self, raw=None, readback_shift=Vec3(0, 0, 0)):
        self.raw = raw if raw is not None else load_raw()
        self.shift = readback_shift
        self.scripts: list[str] = []
        self.client = MagicMock(spec=DazClient)
        self.client.execute.side_effect = self.execute

    def execute(self, script, *args, **kwargs):
        self.scripts.append(script)
        if "_readRig(" in script and "return _readRig" in script:
            return self._ok(copy.deepcopy(self.raw))
        if "__pose_write__" in script:
            return self._ok(self._write(script))
        return self._ok(None)

    def _write(self, script):
        rig = rig_from_raw(self.raw)
        angles = {n: list(b.euler) for n, b in rig.bones.items()}
        for bone, axis, val in _SET.findall(script):
            angles[bone]["XYZ".index(axis)] = float(val)
        fk = forward_kinematics(rig, {k: tuple(v) for k, v in angles.items()})
        bones = json.loads(re.search(r"var _rb = (\[.*?\]);", script).group(1))
        rb = {}
        for b in bones:
            pos, rot = fk[b]
            rb[b] = {"pos": (pos + self.shift).to_list(), "rot": rot.to_dz()}
        return {"readback": rb, "missing_dials": []}

    @staticmethod
    def _ok(value):
        return ExecutionResult(value=value, output=[], request_id="t")

    def calls(self, needle):
        return [s for s in self.scripts if needle in s]

    @property
    def write_script(self):
        return self.calls("__pose_write__")[0]


def _skel(studio):
    return DazSkeleton(studio.client, NodeIdentifier("Genesis9"))


def test_studio_called_read_then_one_write():
    # Two calls: the read, then one write that opens and closes its own undo
    # group (a group spanning separate requests records nothing on DS4).
    st = FakeStudio()
    pose_upper_body(_skel(st), goal="fold_arms")
    assert len(st.scripts) == 2
    assert "_readRig" in st.scripts[0]
    w = st.scripts[1]
    assert "__pose_write__" in w
    assert w.index("UndoStack.beginHold()") < w.index("setValue(") < w.index("UndoStack.accept(")
    assert "UndoStack.cancel()" in w


def test_write_sets_only_changed_channels():
    st = FakeStudio()
    res = pose_upper_body(_skel(st), goal="hand_on_surface", side="left", surface=TABLE)
    sets = _SET.findall(st.write_script)
    assert sets
    rig = rig_from_raw(load_raw())
    for bone, axis, val in sets:
        assert abs(float(val) - rig.bones[bone].euler["XYZ".index(axis)]) > 0.01
    for bad in ("hip", "thigh", "shin", "foot"):
        assert not [s for s in sets if bad in s[0]], bad
    assert not [s for s in sets if s[0].endswith("forearm") and s[1] == "Z"]
    assert {s[0] for s in sets} == set(res.changed_bones)
    assert not [s for s in sets if s[0].startswith("r_")]


def test_write_sets_hand_dials():
    st = FakeStudio()
    pose_upper_body(_skel(st), goal="fold_arms")
    assert 'findProperty("body_ctrl_lHandGrasp")' in st.write_script


def test_undo_label_names_goal():
    st = FakeStudio()
    pose_upper_body(_skel(st), goal="fold_arms")
    assert 'UndoStack.accept("Pose: fold_arms")' in st.write_script
    st = FakeStudio()
    pose_upper_body(_skel(st), targets=[{"effector": "left_hand", "at": [40, 110, 95]}])
    assert 'UndoStack.accept("Pose: targets")' in st.write_script


def test_unreachable_still_writes_and_reports():
    st = FakeStudio()
    res = pose_upper_body(_skel(st), goal="hand_on_surface", side="left", surface=FAR_TABLE)
    assert st.calls("__pose_write__")
    assert not res.reached
    hand = next(r for r in res.residuals if r.name == "left_hand")
    assert not hand.reached and hand.error > 100


def test_readback_mismatch_is_reported():
    st = FakeStudio(readback_shift=Vec3(5, 0, 0))
    res = pose_upper_body(_skel(st), goal="fold_arms")
    assert all(r.reached for r in res.residuals if r.kind == "position")
    hand = next(r for r in res.readback if r.name == "left_hand")
    assert not hand.reached
    assert not res.reached


def test_pose_upper_body_unknown_surface_writes_nothing():
    st = FakeStudio()
    with patch("dazpy._pose_apply.DazScene.resolve_node",
               side_effect=NodeNotFoundError("Node not found: 'Desk'")):
        with pytest.raises(NodeNotFoundError):
            pose_upper_body(_skel(st), goal="chin_in_hands", surface="Desk")
    assert not st.calls("UndoStack.beginHold")
    assert not st.calls("__pose_write__")


def test_missing_hand_dials_warn_and_still_pose():
    raw = load_raw()
    raw["dial_names"] = [d for d in raw["dial_names"] if d != "body_ctrl_lHandGrasp"]
    st = FakeStudio(raw=raw)
    res = pose_upper_body(_skel(st), goal="fold_arms")
    assert "body_ctrl_lHandGrasp" not in st.write_script
    assert _SET.findall(st.write_script)
    assert any("body_ctrl_lHandGrasp" in w for w in res.warnings)


def test_goal_and_targets_are_exclusive():
    st = FakeStudio()
    with pytest.raises(ValueError):
        pose_upper_body(_skel(st))
    with pytest.raises(ValueError):
        pose_upper_body(_skel(st), goal="fold_arms",
                        targets=[{"effector": "head", "at": [0, 150, 90]}])
    assert not st.scripts


def test_non_g9_raises_before_write():
    g8 = ["hip", "abdomenLower", "lShldrBend", "lForearmBend", "lHand"]
    raw = {"figure_label": "BobG8", "root": load_raw()["root"], "bones": [],
           "missing": ["spine1", "l_upperarm"], "dial_names": [], "present": g8}
    st = FakeStudio(raw=raw)
    with pytest.raises(UnsupportedRigError) as e:
        pose_upper_body(_skel(st), goal="fold_arms")
    assert "Genesis 9" in str(e.value)
    assert len(st.scripts) == 1


def test_timings_present():
    st = FakeStudio()
    res = pose_upper_body(_skel(st), goal="cover_face")
    assert isinstance(res, PoseResult)
    assert set(res.timings_ms) == {"read", "solve", "write", "total"}
    assert all(v >= 0 for v in res.timings_ms.values())
    d = res.to_dict()
    assert d["goal"] == "cover_face" and "readback" in d


def test_public_exports():
    import dazpy
    from dazpy import POSE_GOALS, PoseResult as Exported  # noqa: F401
    from dazpy.exceptions import UnsupportedRigError as Exc  # noqa: F401
    assert POSE_GOALS == ("fold_arms", "cover_face", "hand_behind_neck",
                          "chin_in_hands", "hand_on_surface")
    assert dazpy.UnsupportedRigError is UnsupportedRigError
    assert dazpy.__version__ == "2.19.0"


def test_contact_targets_are_read_back():
    # chin_in_hands uses palm-to-head contacts: the write reads back both bones.
    st = FakeStudio()
    res = pose_upper_body(_skel(st), goal="chin_in_hands",
                          surface={"min": [-60, 0, 90], "max": [60, 105, 170]})
    rb = json.loads(re.search(r"var _rb = (\[.*?\]);", st.write_script).group(1))
    assert "head" in rb and "l_hand_anchor" in rb
    assert {r.name for r in res.readback} == {r.name for r in res.residuals}


def test_arm_reachable_goal_leaves_the_spine_alone():
    st = FakeStudio()
    res = pose_upper_body(_skel(st), goal="hand_on_surface", side="left", surface=TABLE)
    bones = {b for b, _axis, _v in _SET.findall(st.write_script)}
    assert res.reached
    assert not bones & {"spine1", "spine2", "spine3", "spine4", "neck1", "neck2", "head"}
