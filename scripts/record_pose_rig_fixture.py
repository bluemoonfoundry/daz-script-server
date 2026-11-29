#!/usr/bin/env python
"""Record Genesis 9 upper-body rig fixtures for the pose solver tests (live, opt-in).

In ONE DazScript call this reads every bone ``read_pose_rig`` needs (plus the
figure node that parents ``hip``) at the current pose, applies a fixed set of
test angles, reads again, then restores the original angles before returning.
The pose is left unchanged; the script reports ``restored``.

Each output file is the raw read-script result (what ``read_pose_rig`` parses)
plus ``"ws"``: Studio's own ``getWSPos``/``getWSRot`` per bone, which the FK
tests compare against.

Usage:
    python scripts/record_pose_rig_fixture.py --figure Bob
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dazpy import DazClient  # noqa: E402
from dazpy._pose_rig import G9_UPPER_BODY, READ_RIG_JS  # noqa: E402
from dazpy._script_builder import ScriptBuilder  # noqa: E402

TEST_ANGLES = {
    "l_shoulder": [5, 10, -15],
    "l_upperarm": [40, -30, 25],
    "l_forearm": [15, -70, 0],
    "l_hand": [5, 15, -30],
    "r_upperarm": [60, 35, -20],
    "r_forearm": [0, 80, 0],
    "spine2": [15, 5, -8],
    "neck1": [10, -10, 5],
    "head": [-12, 8, 4],
}

_RECORD = """(function(){
READ_RIG_JS
var label = FIGURE, names = NAMES, prefixes = PREFIXES, test = TEST;
var sk = null, L = Scene.getSkeletonList();
for (var i = 0; i < L.length; i++) { if (L[i].getLabel() == label) { sk = L[i]; break; } }
if (!sk) return {error: "figure not found: " + label};
var rest = _readRig(sk, names, prefixes);
var saved = {};
for (var n in test) {
  if (!test.hasOwnProperty(n)) continue;
  var b = sk.findBone(n);
  saved[n] = [b.getXRotControl().getValue(), b.getYRotControl().getValue(), b.getZRotControl().getValue()];
  b.getXRotControl().setValue(test[n][0]);
  b.getYRotControl().setValue(test[n][1]);
  b.getZRotControl().setValue(test[n][2]);
}
var posed = _readRig(sk, names, prefixes);
var ok = true;
for (var m in saved) {
  if (!saved.hasOwnProperty(m)) continue;
  var c = sk.findBone(m), s = saved[m];
  c.getXRotControl().setValue(s[0]); c.getYRotControl().setValue(s[1]); c.getZRotControl().setValue(s[2]);
  var now = [c.getXRotControl().getValue(), c.getYRotControl().getValue(), c.getZRotControl().getValue()];
  for (var k = 0; k < 3; k++) { if (Math.abs(now[k] - s[k]) > 1e-4) ok = false; }
}
return {rest: rest, posed: posed, restored: ok};
})()"""


def _split_ws(raw: dict) -> dict:
    """Move Studio's per-bone ws_pos/ws_rot into a top-level "ws" map."""
    out = dict(raw)
    out["ws"] = {b["name"]: {"pos": b["ws_pos"], "rot": b["ws_rot"]} for b in raw["bones"]}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--figure", default="Bob")
    ap.add_argument("--out-dir", default="tests/fixtures/pose_rig")
    a = ap.parse_args()

    script = (
        _RECORD.replace("READ_RIG_JS", READ_RIG_JS)
        .replace("FIGURE", ScriptBuilder.to_js(a.figure))
        .replace("NAMES", ScriptBuilder.to_js(G9_UPPER_BODY.read_bones()))
        .replace("PREFIXES", ScriptBuilder.to_js(list(G9_UPPER_BODY.dial_prefix.values())))
        .replace("TEST", ScriptBuilder.to_js(TEST_ANGLES))
    )
    res = DazClient().execute(script).value
    if not res or "error" in res:
        print(f"failed: {res}")
        return 1
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "g9_bob_rest.json").write_text(json.dumps(_split_ws(res["rest"]), indent=1))
    posed = _split_ws(res["posed"])
    posed["test_angles"] = TEST_ANGLES
    (out / "g9_bob_test_angles.json").write_text(json.dumps(posed, indent=1))
    print(f"restored: {res['restored']}")
    return 0 if res["restored"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
