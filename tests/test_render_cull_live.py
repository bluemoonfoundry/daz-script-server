"""
Live tests for render frustum culling (DazScene.cull_offscreen / restore_culled).
Opt-in: skipped unless DAZ_LIVE_TESTS=1.
Run scoped:
    DAZ_LIVE_TESTS=1 python -m pytest tests/test_render_cull_live.py -v

Starts from an empty scene (clear_scene refuses one with content unless
DAZ_LIVE_ALLOW_CLEAR=1) and leaves one behind.
"""

# Opt-in gate (tests/live_gate.py): skip unless DAZ_LIVE_TESTS=1 or run directly.
import os as _os, sys as _sys  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from live_gate import clear_scene, require_live  # noqa: E402
require_live(__name__)

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from dazpy import DazClient, DazScene

_CLIENT = DazClient()

# Camera "CullCam" at (0, 100, 500) looking down -Z; 1 m cubes in view, 30 m to
# the side, 10 m behind the camera, and an emissive one 30 m to the other side.
_BUILD = """(function(){
var cam = new DzBasicCamera(); cam.setName("CullCam"); cam.setLabel("CullCam");
Scene.addNode(cam); cam.setWSPos(new DzVec3(0, 100, 500));
var axes = ["XRotate", "YRotate", "ZRotate"];  // a new camera is not at identity
for (var a = 0; a < axes.length; a++) cam.findProperty(axes[a]).setValue(0);
var make = function(label, x, z) {
    var s = new DzSettings(); Geometry.getDefaultPrimitiveOptions(Geometry.Cube, s);
    var n = Geometry.createPrimitive(s); n.setLabel(label);
    n.setWSPos(new DzVec3(x, 0, z)); return n;
};
make("Cull In View", 0, 0); make("Cull Side", 3000, 0); make("Cull Behind", 0, 1500);
var glow = make("Cull Glow", -3000, 0), shape = glow.getObject().getCurrentShape();
for (var i = 0; i < shape.getNumMaterials(); i++) {
    var m = shape.getMaterial(i);  // DzDefaultMaterial: Iray emits Ambient Color
    var p = m.findProperty("Emission Color") || m.findProperty("Ambient Color");
    if (p && p.setFloatColorValue) p.setFloatColorValue(new DzFloatColor(1, 1, 1, 1));
    else if (p) p.setColorValue(new Color(255, 255, 255));
}
return true;
})()"""

_VISIBLE = """(function(){
var out = {}, labels = ["Cull In View", "Cull Side", "Cull Behind", "Cull Glow"];
for (var i = 0; i < labels.length; i++) {
    var n = Scene.findNodeByLabel(labels[i]); out[labels[i]] = n ? n.isVisibleInRender() : null;
}
return out;
})()"""


class RenderCullLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clear_scene(_CLIENT)
        _CLIENT.execute(_BUILD)
        cls.scene = DazScene(_CLIENT)

    @classmethod
    def tearDownClass(cls):
        cls.scene.restore_culled()
        clear_scene(_CLIENT)

    def visible(self):
        return _CLIENT.execute(_VISIBLE).value

    def test_hides_off_view_cubes_and_restores_them(self):
        res = self.scene.cull_offscreen("CullCam")
        try:
            self.assertEqual(sorted(res.hidden), ["Cull Behind", "Cull Side"])
            vis = self.visible()
            self.assertTrue(vis["Cull In View"])
            self.assertTrue(vis["Cull Glow"], "an emissive mesh must stay visible")
            self.assertFalse(vis["Cull Side"])
            self.assertFalse(vis["Cull Behind"])
        finally:
            restored = self.scene.restore_culled(res.token)
        self.assertEqual(sorted(restored), ["Cull Behind", "Cull Side"])
        self.assertTrue(all(self.visible().values()))

    def test_restore_all_recovers_a_forgotten_token(self):
        self.scene.cull_offscreen("CullCam", keep=["Cull Behind"])
        self.assertFalse(self.visible()["Cull Side"])
        self.assertTrue(self.visible()["Cull Behind"])
        self.assertEqual(self.scene.restore_culled(), ["Cull Side"])
        self.assertTrue(all(self.visible().values()))

    def test_instances_are_tested_where_they_are_not_at_the_origin(self):
        # An instance's own getWSBoundingBox() is a zero box at the world
        # origin (Studio 6); the cull maps its target's box to the instance.
        # The source cube is out of view, one instance in view, one far out.
        _CLIENT.execute("""(function(){
            var s = new DzSettings(); Geometry.getDefaultPrimitiveOptions(Geometry.Cube, s);
            var src = Geometry.createPrimitive(s); src.setLabel("Cull Source");
            src.setWSPos(new DzVec3(-3000, 0, -3000));
            var place = function(label, x, z) {
                var i = new DzInstanceNode(); i.setLabel(label); Scene.addNode(i);
                i.getTargetControl().setValue(src); i.setWSPos(new DzVec3(x, 0, z));
            };
            place("Cull Inst In", 0, -300); place("Cull Inst Out", 5000, 0);
            return true; })()""")
        try:
            res = self.scene.cull_offscreen("CullCam")
            self.scene.restore_culled(res.token)
            self.assertIn("Cull Inst Out", res.hidden)
            self.assertNotIn("Cull Inst In", res.hidden)
            self.assertNotIn("Cull Source", res.hidden, "an instance target must stay")
        finally:
            _CLIENT.execute("""(function(){
                var l = ["Cull Inst In", "Cull Inst Out", "Cull Source"];
                for (var i = 0; i < l.length; i++) { var n = Scene.findNodeByLabel(l[i]);
                    if (n) Scene.removeNode(n); }
                return true; })()""")

    def test_a_node_already_hidden_is_left_hidden(self):
        _CLIENT.execute('Scene.findNodeByLabel("Cull Side").setVisibleInRender(false)')
        try:
            res = self.scene.cull_offscreen("CullCam")
            self.assertEqual(res.hidden, ("Cull Behind",))
            self.scene.restore_culled(res.token)
            self.assertFalse(self.visible()["Cull Side"])
        finally:
            _CLIENT.execute('Scene.findNodeByLabel("Cull Side").setVisibleInRender(true)')


if __name__ == "__main__":
    unittest.main()
