"""Shared helpers for the pose solver tests (not a test module).

Loads the live-recorded Genesis 9 "Bob" rig fixtures from
``tests/fixtures/pose_rig`` (see ``scripts/record_pose_rig_fixture.py``).
"""
from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

from dazpy.math3 import Quat, Vec3

FIXTURES = Path(__file__).parent / "fixtures" / "pose_rig"


def load_raw(name: str = "g9_bob_rest") -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def load_rig(name: str = "g9_bob_rest"):
    from dazpy._pose_rig import rig_from_raw
    return rig_from_raw(load_raw(name))


def quat_angle_deg(a: Quat, b: Quat) -> float:
    d = abs(a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w)
    return math.degrees(2.0 * math.acos(min(1.0, d)))


ROOT_TURN = Quat.from_axis_angle(Vec3(0, 1, 0), 90.0)
ROOT_MOVE = Vec3(50.0, 0.0, -30.0)


def rotated_root_rig(rig):
    """The same figure turned 90 deg about world Y and moved by ROOT_MOVE."""
    return dataclasses.replace(
        rig,
        root_ws_pos=ROOT_TURN.rotate(rig.root_ws_pos) + ROOT_MOVE,
        root_ws_rot=ROOT_TURN.multiply(rig.root_ws_rot),
    )


def move_point(p: Vec3) -> Vec3:
    """Where a world point goes when the figure is turned/moved like rotated_root_rig."""
    return ROOT_TURN.rotate(p) + ROOT_MOVE
