"""Unit tests for render frustum culling (dazpy._render_cull). No Studio needed."""

import math
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dazpy._render_cull import (CullResult, cull_offscreen, gather_script, hide_script,
                                out_of_view, plan_cull, restore_culled, restore_script)
from dazpy.exceptions import NodeNotFoundError

FOV_65MM = 2 * math.atan(36 / (2 * 65))
CAM = {"label": "Cam", "pos": [0.0, 50.0, 400.0], "rot": [0.0, 0.0, 0.0, 1.0],
       "fov": FOV_65MM}
CUBE = [-50, 0, -50, 50, 100, 50]


def shifted(box, dx=0.0, dz=0.0):
    x0, y0, z0, x1, y1, z1 = box
    return [x0 + dx, y0, z0 + dz, x1 + dx, y1, z1 + dz]


def node(i, box, label=None, keep=None):
    return {"id": i, "label": label or f"Prop {i}", "box": list(box), "keep": keep}


class OutOfViewTests(unittest.TestCase):
    def test_centred_box_is_in_view(self):
        self.assertFalse(out_of_view(CAM, 1.5, CUBE))

    def test_box_far_to_the_side_is_out(self):
        self.assertTrue(out_of_view(CAM, 1.5, shifted(CUBE, dx=2000)))
        self.assertTrue(out_of_view(CAM, 1.5, shifted(CUBE, dx=-2000)))

    def test_box_wholly_behind_camera_is_out(self):
        self.assertTrue(out_of_view(CAM, 1.5, shifted(CUBE, dz=1000)))

    def test_box_straddling_camera_plane_is_kept(self):
        # A long wall from behind the camera to beside the subject.
        self.assertFalse(out_of_view(CAM, 1.5, [300, 0, -100, 320, 100, 800]))

    def test_margin_keeps_box_just_past_the_edge(self):
        # Half-width of the frame at depth 400 for 3:2: 400 * tan(fov/2) * 1.5.
        half = 400 * math.tan(FOV_65MM / 2) * 1.5
        box = [half * 1.1, 40, -10, half * 1.15, 60, 10]  # 10-15% past the edge
        self.assertTrue(out_of_view(CAM, 1.5, box, margin=0.0))
        self.assertFalse(out_of_view(CAM, 1.5, box, margin=0.2))

    def test_aspect_widens_the_frame(self):
        half_v = 400 * math.tan(FOV_65MM / 2)
        box = [half_v * 1.3, 40, -10, half_v * 1.4, 60, 10]
        self.assertTrue(out_of_view(CAM, 1.0, box, margin=0.0))   # square: out
        self.assertFalse(out_of_view(CAM, 16 / 9, box, margin=0.0))  # wide: in

    def test_empty_box_counts_as_in_view(self):
        self.assertFalse(out_of_view(CAM, 1.5, [1, 1, 1, -1, -1, -1]))


class PlanCullTests(unittest.TestCase):
    def test_splits_and_honours_keep_rules(self):
        far = shifted(CUBE, dx=3000)
        nodes = [node(1, CUBE), node(2, far), node(3, far, keep="emissive"),
                 node(4, far, label="Big Wall")]
        hide, kept = plan_cull(CAM, 1.5, nodes, keep=["Big Wall"])
        self.assertEqual([n["id"] for n in hide], [2])
        self.assertEqual(sorted(n["id"] for n in kept), [1, 3, 4])


class ScriptTests(unittest.TestCase):
    def test_gather_script_skips_lights_and_marks_keep_rules(self):
        s = gather_script("Cam 1")
        self.assertIn('"Cam 1"', s)
        self.assertIn('inherits("DzLight")', s)
        for rule in ("emissive", "instance_target", "instance_group"):
            self.assertIn(rule, s)
        self.assertIn("var wanted = null", gather_script(None))
        self.assertIn("aspect: _camAspect(cam, ro.aspect)", s)  # local dimensions (dhu.35)

    def test_gather_script_maps_instance_boxes_from_their_target(self):
        # An instance's own box is a zero box at the origin (live, Studio 6).
        s = gather_script("Cam")
        self.assertIn("t.getWSTransform().inverse()", s)
        self.assertIn("m.multVec(inv.multVec(", s)
        self.assertIn("getCopyModeControl()", s)

    def test_hide_and_restore_scripts_share_the_global_record(self):
        h = hide_script("tok1", [11, 12])
        self.assertIn("[11, 12]", h)
        self.assertIn("setVisibleInRender(false)", h)
        self.assertIn('G.__dazpyCull["tok1"]', h)
        self.assertNotIn("globalThis", h)  # Studio 4 (QtScript) has none
        r = restore_script(None, ["keep"])
        self.assertIn("var only = null", r)
        self.assertIn('["keep"]', r)
        self.assertIn("setVisibleInRender(true)", r)
        self.assertIn('var only = "tok1"', restore_script("tok1"))


class FakeClient:
    def __init__(self, gathered, hidden=None, restored=None):
        self.scripts = []
        self._answers = [gathered, hidden, restored]

    def execute(self, script):
        self.scripts.append(script)
        return SimpleNamespace(value=self._answers[len(self.scripts) - 1])


class CullOffscreenTests(unittest.TestCase):
    def test_hides_out_of_view_nodes_and_reports(self):
        data = {"camera": CAM, "aspect": 1.5,
                "nodes": [node(1, CUBE), node(2, shifted(CUBE, dx=3000), label="Crate")]}
        client = FakeClient(data, hidden=["Crate"])
        res = cull_offscreen(client, "Cam")
        self.assertIsInstance(res, CullResult)
        self.assertEqual(res.hidden, ("Crate",))
        self.assertEqual((res.considered, res.kept, res.camera), (2, 1, "Cam"))
        self.assertEqual(len(client.scripts), 2)
        self.assertIn("[2]", client.scripts[1])
        self.assertIn(res.token, client.scripts[1])

    def test_nothing_to_hide_runs_one_script(self):
        client = FakeClient({"camera": CAM, "aspect": 1.5, "nodes": [node(1, CUBE)]})
        res = cull_offscreen(client, "Cam")
        self.assertEqual(res.hidden, ())
        self.assertEqual(len(client.scripts), 1)

    def test_resolution_overrides_aspect(self):
        half_v = 400 * math.tan(FOV_65MM / 2)
        box = [half_v * 1.3, 40, -10, half_v * 1.4, 60, 10]
        data = {"camera": CAM, "aspect": 1.0, "nodes": [node(1, box)]}
        self.assertEqual(cull_offscreen(FakeClient(data, hidden=[]), margin=0.0).considered, 1)
        wide = FakeClient(data)
        self.assertEqual(cull_offscreen(wide, margin=0.0, resolution=(1920, 1080)).hidden, ())
        self.assertEqual(len(wide.scripts), 1)

    def test_missing_camera_and_bad_margin_raise(self):
        with self.assertRaises(NodeNotFoundError):
            cull_offscreen(FakeClient({"camera": {"label": "Nope", "missing": True}}), "Nope")
        with self.assertRaises(ValueError):
            cull_offscreen(FakeClient({}), margin=-0.1)

    def test_restore_returns_labels(self):
        client = FakeClient(["Crate"])
        self.assertEqual(restore_culled(client, "tok"), ["Crate"])
        self.assertIn('"tok"', client.scripts[0])


if __name__ == "__main__":
    unittest.main()
