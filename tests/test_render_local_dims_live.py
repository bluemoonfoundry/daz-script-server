"""
Live tests: /render width/height on a camera with "Use Local Dimensions" (dhu.35).
Opt-in: skipped unless DAZ_LIVE_TESTS=1.
Run scoped:
    DAZ_LIVE_TESTS=1 python -m pytest tests/test_render_local_dims_live.py -v

A camera with local dimensions renders at its own Pixel Size and ignores the
Render Settings size, so /render writes the requested size to the camera for
the render and restores it. Starts from an empty scene (clear_scene refuses one
with content unless DAZ_LIVE_ALLOW_CLEAR=1) and leaves one behind. Viewport
engine only, so it takes a few seconds.
"""

# Opt-in gate (tests/live_gate.py): skip unless DAZ_LIVE_TESTS=1 or run directly.
import os as _os, sys as _sys  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from live_gate import clear_scene, require_live  # noqa: E402
require_live(__name__)

import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from dazpy import DazClient

_CLIENT = DazClient()
_CAM = "LocalDimsCam"

_BUILD = f"""(function(){{
var cam = new DzBasicCamera(); cam.setLabel("{_CAM}"); Scene.addNode(cam);
cam.setWSPos(new DzVec3(0, 50, 400));
var axes = ["XRotate", "YRotate", "ZRotate"];
for (var a = 0; a < axes.length; a++) cam.findProperty(axes[a]).setValue(0);
cam.findProperty("Local Dimensions").setValue(true);
cam.findProperty("Constrain Proportions").setValue(true);
cam.findProperty("Pixel Size").setInt2Value(new DzInt2(1042, 1231));
var s = new DzSettings(); Geometry.getDefaultPrimitiveOptions(Geometry.Cube, s);
Geometry.createPrimitive(s).setLabel("LocalDimsCube");
return true;
}})()"""

_CAMERA_STATE = f"""(function(){{
var cam = Scene.findNodeByLabel("{_CAM}"), v = cam.findProperty("Pixel Size").getInt2Value();
return [v.x, v.y, cam.findProperty("Constrain Proportions").getValue()];
}})()"""


def _png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


def _render(name, **size):
    path = os.path.join(tempfile.gettempdir(), f"dazpy_local_dims_{name}.png")
    if os.path.exists(path):
        os.remove(path)
    sub = _CLIENT.render_submit(path, camera=_CAM, engine="viewport", **size)
    result = _CLIENT.get_request_result(sub["request_id"], wait=True, wait_timeout=60)
    return path, result


class LocalDimensionsRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clear_scene(_CLIENT)
        _CLIENT.execute(_BUILD)

    @classmethod
    def tearDownClass(cls):
        clear_scene(_CLIENT)

    def test_explicit_size_wins_and_the_camera_is_restored(self):
        path, result = _render("explicit", width=694, height=800)
        self.assertEqual(_png_size(path), (694, 800))
        dims = (result.get("result") or {}).get("local_dimensions")
        self.assertEqual(dims, {"camera": _CAM, "previous": [1042, 1231], "applied": [694, 800]})
        self.assertEqual(_CLIENT.execute(_CAMERA_STATE).value, [1042, 1231, True])

    def test_no_size_renders_at_the_camera_pixel_size(self):
        path, result = _render("camera")
        self.assertEqual(_png_size(path), (1042, 1231))
        self.assertIsNone((result.get("result") or {}).get("local_dimensions"))


if __name__ == "__main__":
    unittest.main()
