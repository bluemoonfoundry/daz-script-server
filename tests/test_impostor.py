"""Unit tests for dazpy.impostor (billboard cards, impostor bakes). No Studio."""

import math
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy import impostor
from dazpy._render_api import RenderResult
from dazpy._result import ExecutionResult
from dazpy.exceptions import DazError
from dazpy.math3 import BoundingBox, Vec3
from dazpy_fakes import mock_client

# A standing figure: 60 wide (X), 30 deep (Z), 170 tall, feet at y=0, at x=10.
FIGURE = BoundingBox(Vec3(-20.0, 0.0, -15.0), Vec3(40.0, 170.0, 15.0))


class FrameTests(unittest.TestCase):
    def test_one_angle_frames_the_front_width(self):
        f = impostor.impostor_frame(FIGURE, 1, margin=0.0)
        self.assertAlmostEqual(f.width_cm, 60.0)
        self.assertAlmostEqual(f.height_cm, 170.0)
        self.assertEqual((f.aim.x, f.aim.y, f.aim.z), (10.0, 85.0, 0.0))

    def test_several_angles_frame_the_footprint_diagonal(self):
        f = impostor.impostor_frame(FIGURE, 4, margin=0.0)
        self.assertAlmostEqual(f.width_cm, math.hypot(60.0, 30.0))

    def test_margin_adds_headroom_but_keeps_feet_on_the_bottom_edge(self):
        f = impostor.impostor_frame(FIGURE, 1, margin=0.1)
        self.assertAlmostEqual(f.height_cm, 187.0)
        self.assertAlmostEqual(f.aim.y - f.height_cm / 2, FIGURE.min.y)

    def test_camera_position_fills_the_frame_height(self):
        f = impostor.impostor_frame(FIGURE, 4, margin=0.0)
        d = 170.0 * 200.0 / 36.0  # Frame Width spans the frame height
        front = f.camera_position(0, 200.0, 36.0)
        side = f.camera_position(90, 200.0, 36.0)
        self.assertAlmostEqual(front.z - f.aim.z, d)
        self.assertAlmostEqual(front.x, f.aim.x)
        self.assertAlmostEqual(side.x - f.aim.x, d)
        self.assertAlmostEqual(side.y, f.aim.y)  # level camera

    def test_pixel_size_follows_the_card_aspect(self):
        f = impostor.ImpostorFrame(50.0, 200.0, Vec3(0, 100, 0))
        self.assertEqual(f.pixel_size(512), (128, 512))

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            impostor.impostor_frame(FIGURE, 3)
        with self.assertRaises(ValueError):
            impostor.impostor_frame(BoundingBox(Vec3(0, 0, 0), Vec3(0, 0, 0)), 1)


class TileTests(unittest.TestCase):
    def test_angles(self):
        self.assertEqual(impostor.tile_angles(1), [0.0])
        self.assertEqual(impostor.tile_angles(4), [0.0, 90.0, 180.0, 270.0])
        self.assertEqual(len(impostor.tile_angles(8)), 8)
        with self.assertRaises(ValueError):
            impostor.tile_angles(2)

    def test_filenames_are_zero_padded(self):
        self.assertEqual(impostor.tile_filename("walker", 0), "walker_000.png")
        self.assertEqual(impostor.tile_filename("walker", 45.0), "walker_045.png")
        self.assertEqual(impostor.tile_filename("walker", 360), "walker_000.png")

    def test_pick_tile_wraps_around(self):
        four = impostor.tile_angles(4)
        self.assertEqual(impostor.pick_tile(four, 10), 0.0)
        self.assertEqual(impostor.pick_tile(four, 350), 0.0)
        self.assertEqual(impostor.pick_tile(four, 100), 90.0)
        self.assertEqual(impostor.pick_tile(four, -95), 270.0)
        self.assertEqual(impostor.pick_tile([0.0], 180), 0.0)
        with self.assertRaises(ValueError):
            impostor.pick_tile([], 0)


class BillboardTests(unittest.TestCase):
    def test_sends_size_image_and_cutout_and_binds_by_element_id(self):
        client = mock_client({"element_id": 77, "label": "Card", "material": "DzUberIrayMaterial",
                              "mapped": ["Base Color", "Cutout Opacity"]})
        node = impostor.create_billboard(client, "C:\\tiles\\a_000.png", 60, 180, label="Crowd A",
                                         parent="Crowd")
        script, args = client.execute.call_args[0]
        self.assertIn("new DzUberIrayMaterial()", script)
        self.assertIn("setFacetMesh", script)
        self.assertEqual(args["image"], "C:/tiles/a_000.png")
        self.assertEqual((args["width"], args["height"], args["cutout"]), (60.0, 180.0, True))
        self.assertEqual((args["label"], args["name"], args["parent"]), ("Crowd A", "Crowd_A", "Crowd"))
        self.assertIn("77", node._locator)

    def test_refuses_a_non_uber_result(self):
        client = mock_client({"element_id": 1, "material": "DzDefaultMaterial"})
        with self.assertRaises(DazError):
            impostor.create_billboard(client, None, 10, 10)

    def test_rejects_empty_size(self):
        with self.assertRaises(ValueError):
            impostor.create_billboard(mock_client(), None, 0, 10)


class _BakeClient:
    """Answers each impostor script by what it is."""

    def __init__(self, box=True):
        self.scripts = []
        self.box = box

    def execute(self, script, args=None, **_):
        self.scripts.append((script, args))
        if "getWSBoundingBox" in script:
            box = {"minX": -20, "minY": 0, "minZ": -15, "maxX": 40, "maxY": 170, "maxZ": 15}
            value = {"label": "Walker", "box": box if self.box else None}
        elif "new DzBasicCamera" in script:
            value = {"element_id": 5, "label": "Impostor Bake Camera", "frame_width": 36.0}
        elif "Draw Dome" in script and "getValue" in script:
            value = True
        elif "order.push" in script:
            value = 3
        elif "new DzUberIrayMaterial" in script:
            value = {"element_id": 90, "label": "card", "material": "DzUberIrayMaterial"}
        else:
            value = True
        return ExecutionResult(value=value, output=[], request_id="t")


def _fake_settings():
    calls = []

    class RS:
        def __init__(self, client):
            pass

        def _environment_holder(self):
            return "null"

        def _set_environment_property(self, name, value):
            calls.append((name, value))

    return RS, calls


class _Scene:
    def __init__(self, client):
        pass

    def viewport_camera(self):
        return type("VC", (), {"label": "Perspective View"})()

    def set_viewport_camera(self, label):
        _Scene.restored = label


class BakeTests(unittest.TestCase):
    def _bake(self, client, renders, **kw):
        rs, dome = _fake_settings()
        fail = kw.pop("fail", False)

        def fake_render(c, path, **opts):
            renders.append((path, opts))
            return RenderResult(success=not fail, output_path=path)

        with patch.object(impostor, "render", fake_render), \
                patch("dazpy._render.DazRenderSettings", rs), patch("dazpy._scene.DazScene", _Scene):
            return impostor.bake_impostor(client, "Walker", "C:\\out\\", **kw), dome

    def test_four_angles_render_four_named_tiles_and_restore(self):
        client, renders = _BakeClient(), []
        bake, dome = self._bake(client, renders, angles=4, height_px=400, iray_samples=50)
        self.assertEqual(bake.angles, [0.0, 90.0, 180.0, 270.0])
        self.assertEqual(bake.tiles[90.0], "C:/out/Walker_090.png")
        width = round(400 * bake.frame.aspect)
        self.assertTrue(all(o["width"] == width and o["height"] == 400 and o["engine"] == "iray"
                            and o["iray_samples"] == 50 and o["camera"] == "Impostor Bake Camera"
                            for _, o in renders))
        self.assertEqual(dome, [("Draw Dome", False), ("Draw Dome", True)])
        yaws = [a["yaw"] for s, a in client.scripts if a and "yaw" in a]
        self.assertEqual(yaws, [0.0, 90.0, 180.0, 270.0])
        self.assertTrue(any("removeNode" in s and a == {"id": 5} for s, a in client.scripts))
        self.assertEqual(_Scene.restored, "Perspective View")
        self.assertFalse(bake.source_removed)

    def test_failed_render_still_restores_dome_and_removes_the_camera(self):
        client, renders = _BakeClient(), []
        with self.assertRaises(DazError):
            self._bake(client, renders, fail=True)
        self.assertTrue(any("removeNode" in s and a == {"id": 5} for s, a in client.scripts))

    def test_remove_source_and_make_cards(self):
        client, renders = _BakeClient(), []
        bake, _ = self._bake(client, renders, angles=1, remove_source=True, make_cards=True)
        self.assertTrue(bake.source_removed)
        self.assertEqual(list(bake.cards), [0.0])
        card_args = [a for s, a in client.scripts if "new DzUberIrayMaterial" in s][0]
        self.assertEqual(card_args["image"], "C:/out/Walker_000.png")
        self.assertAlmostEqual(card_args["height"], bake.frame.height_cm)

    def test_missing_geometry(self):
        with self.assertRaises(DazError):
            self._bake(_BakeClient(box=False), [])


if __name__ == "__main__":
    unittest.main()
