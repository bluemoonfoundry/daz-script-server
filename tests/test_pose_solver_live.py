"""Live checks for DazSkeleton.pose_upper_body on a seated Genesis 9.

Opt-in: skipped unless DAZ_LIVE_TESTS=1. Clears the scene (refuses a scene
with content unless DAZ_LIVE_ALLOW_CLEAR=1), loads Genesis 9, seats it with a
fixed leg pose, and poses the upper body against an explicit table box.

    DAZ_LIVE_TESTS=1 DAZ_LIVE_ALLOW_CLEAR=1 python -m pytest tests/test_pose_solver_live.py -q -s
"""
# Opt-in gate (tests/live_gate.py): skip this module unless DAZ_LIVE_TESTS=1.
import os as _os, sys as _sys  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from live_gate import clear_scene, require_live, user_root_nodes  # noqa: E402
require_live(__name__)

import os  # noqa: E402
import sys  # noqa: E402

import pytest  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from dazpy import DazClient, DazScene  # noqa: E402
from dazpy._pose_rig import G9_UPPER_BODY  # noqa: E402

G9_PATH = "/People/Genesis 9/Genesis 9.duf"
SEAT_HEIGHT = 45.0
TABLE = {"min": [-60, 0, 20], "max": [60, 75, 100]}
FAR_TABLE = {"min": [-60, 0, 300], "max": [60, 75, 380]}
UPPER = G9_UPPER_BODY.free_bones(allow_spine=True)
FIXED = ["hip", "pelvis", "l_thigh", "r_thigh", "l_shin", "r_shin", "l_foot", "r_foot"]
TIMINGS: dict[str, float] = {}

_STATE = """(function(){
var sk = null, L = Scene.getSkeletonList();
for (var i = 0; i < L.length; i++) if (L[i].getLabel() == "Genesis 9") sk = L[i];
var names = NAMES, out = {};
for (var j = 0; j < names.length; j++) {
  var b = sk.findBone(names[j]); if (!b) continue;
  var c = [b.getXRotControl(), b.getYRotControl(), b.getZRotControl()];
  out[names[j]] = {rot: [c[0].getValue(), c[1].getValue(), c[2].getValue()],
                   lim: [[c[0].getMin(), c[0].getMax()], [c[1].getMin(), c[1].getMax()],
                         [c[2].getMin(), c[2].getMax()]],
                   pos: [b.getXPosControl().getValue(), b.getYPosControl().getValue(),
                         b.getZPosControl().getValue()]};
}
var p = sk.getWSPos(), r = sk.getWSRot();
out.__root = {pos: [p.x, p.y, p.z], rot: [r.x, r.y, r.z, r.w]};
return out;
})()"""


_ROOT = """(function(){ var L = Scene.getSkeletonList();
for (var i = 0; i < L.length; i++) if (L[i].getLabel() == "Genesis 9") { var n = L[i];
  n.getScaleControl().setValue(%s); n.getXPosControl().setValue(%s);
  n.getZPosControl().setValue(%s); n.getYRotControl().setValue(%s); } })()"""

@pytest.fixture(scope="module")
def figure():
    client = DazClient(timeout=300)   # loading Genesis 9 takes over 30 s
    # Studio reports busy for a while after a clear or load; wait it out.
    with client.waiting_out_busy(max_wait=300):
        scene = DazScene(client)
        if user_root_nodes(client) == ["Genesis 9"]:
            # A scene with only a Genesis 9 (e.g. left by the last run): reuse it
            # rather than paying for another load (~40 s).
            client.execute(_ROOT % (1, 0, 0, 0))
        else:
            clear_scene(client)
            path = scene.content_path(G9_PATH)
            assert path, f"{G9_PATH} is not in any content directory"
            scene.load(path)
        skel = scene.find_skeleton_by_label("Genesis 9")
        skel.set_bone_rotations({**{b: (0, 0, 0) for b in UPPER + FIXED},
                                 "l_thigh": (-90, 0, 0), "r_thigh": (-90, 0, 0),
                                 "l_shin": (90, 0, 0), "r_shin": (90, 0, 0)})
        hip = skel.find_bone("hip")
        hip.find_property("YTranslate").value = 0
        thigh_y = skel.find_bone("l_thigh").position["y"]
        hip.find_property("YTranslate").value = SEAT_HEIGHT - thigh_y
        # Seated: knees forward of the hips at seat height, feet below the knees.
        hip_p = skel.find_bone("l_thigh").position
        knee = skel.find_bone("l_shin").position
        foot = skel.find_bone("l_foot").position
        assert abs(hip_p["y"] - SEAT_HEIGHT) < 1.0, hip_p
        assert knee["z"] > hip_p["z"] + 25 and abs(knee["y"] - hip_p["y"]) < 10, (hip_p, knee)
        assert foot["y"] < knee["y"] - 25, (knee, foot)
    yield client, scene, skel
    if TIMINGS:
        print("\npose_upper_body total ms:", {k: round(v) for k, v in TIMINGS.items()})


def _state(client):
    script = _STATE.replace("NAMES", str(UPPER + FIXED).replace("'", '"'))
    return client.execute(script).value


def _reset(skel):
    skel.set_bone_rotations({b: (0, 0, 0) for b in UPPER})


def _pose(figure, name, **kw):
    client, _scene, skel = figure
    _reset(skel)
    before = _state(client)
    res = skel.pose_upper_body(**kw)
    after = _state(client)
    TIMINGS[name] = res.timings_ms["total"]
    print(f"\n{name}: reached={res.reached} ms={ {k: round(v) for k, v in res.timings_ms.items()} }"
          f" readback={[r.to_dict() for r in res.readback]}")
    return res, before, after


def _assert_fixed_unchanged(before, after):
    for b in FIXED + ["__root"]:
        if b not in before:
            continue
        for key in ("rot", "pos"):
            if key in before[b]:
                assert before[b][key] == pytest.approx(after[b][key], abs=1e-4), (b, key)


def _assert_within_limits(after):
    for b in UPPER:
        for v, (lo, hi) in zip(after[b]["rot"], after[b]["lim"]):
            assert lo - 1e-3 <= v <= hi + 1e-3, (b, v, lo, hi)


def _assert_good(res):
    assert res.reached, [r.to_dict() for r in res.readback]
    assert not res.warnings, res.warnings      # e.g. hand dials not found
    assert res.timings_ms["total"] < 1000, res.timings_ms


def test_live_fold_arms(figure):
    res, before, after = _pose(figure, "fold_arms", goal="fold_arms")
    _assert_good(res)
    _assert_fixed_unchanged(before, after)


def test_live_cover_face(figure):
    res, before, after = _pose(figure, "cover_face", goal="cover_face")
    _assert_good(res)
    _assert_fixed_unchanged(before, after)


def test_live_hand_behind_neck(figure):
    res, before, after = _pose(figure, "hand_behind_neck", goal="hand_behind_neck", side="right")
    _assert_good(res)
    _assert_fixed_unchanged(before, after)


def test_live_chin_in_hands(figure):
    res, before, after = _pose(figure, "chin_in_hands", goal="chin_in_hands", surface=TABLE)
    _assert_good(res)
    assert {"spine1", "spine2", "spine3"} & set(res.changed_bones)
    _assert_fixed_unchanged(before, after)


def test_live_hand_on_surface(figure):
    res, before, after = _pose(figure, "hand_on_surface", goal="hand_on_surface",
                               side="left", surface=TABLE)
    _assert_good(res)
    _assert_fixed_unchanged(before, after)


def test_live_unreachable_reports(figure):
    res, _before, after = _pose(figure, "unreachable", goal="hand_on_surface",
                                side="left", surface=FAR_TABLE)
    assert not res.reached
    assert res.changed_bones                      # best attempt written
    hand = next(r for r in res.readback if r.name == "left_hand")
    assert hand.error > 100
    _assert_within_limits(after)


def test_live_limits_and_fixed_bones(figure):
    goals = [("fold_arms", {}), ("cover_face", {}), ("hand_behind_neck", {"side": "left"}),
             ("chin_in_hands", {"surface": TABLE}),
             ("hand_on_surface", {"side": "right", "surface": TABLE})]
    for goal, kw in goals:
        _res, before, after = _pose(figure, f"limits:{goal}", goal=goal, **kw)
        _assert_within_limits(after)
        _assert_fixed_unchanged(before, after)


def test_live_single_undo_restores(figure):
    client, scene, skel = figure
    _reset(skel)
    skel.set_bone_rotations({"l_upperarm": (10, -20, 15), "spine2": (5, 0, 0)})
    before = _state(client)
    skel.pose_upper_body(goal="fold_arms")
    scene.undo_last()
    after = _state(client)
    for b in UPPER:
        assert before[b]["rot"] == pytest.approx(after[b]["rot"], abs=1e-3), b




def test_live_moved_turned_scaled_figure(figure):
    # Review focus 2 live: the figure moved, turned 90 deg and at 90% scale.
    client, _scene, _skel = figure
    client.execute(_ROOT % (0.9, 40, -25, 90))
    try:
        for goal, kw in (("fold_arms", {}), ("cover_face", {}),
                         ("hand_behind_neck", {"side": "left"})):
            res, before, after = _pose(figure, f"turned:{goal}", goal=goal, **kw)
            _assert_good(res)
            _assert_fixed_unchanged(before, after)
    finally:
        client.execute(_ROOT % (1, 0, 0, 0))
