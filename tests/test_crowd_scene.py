"""Unit tests for dazpy.crowd_scene (instanced crowd building). No Studio."""

import os
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy import crowd_scene
from dazpy.crowd_scene import CrowdMember
from dazpy.exceptions import DazError
from dazpy_fakes import mock_client


class AssignTests(unittest.TestCase):
    def test_even_split_and_seeded(self):
        order = crowd_scene.assign_sources(31, 3, seed=4)
        self.assertEqual(sorted(Counter(order).values()), [10, 10, 11])
        self.assertEqual(order, crowd_scene.assign_sources(31, 3, seed=4))
        self.assertNotEqual(order, crowd_scene.assign_sources(31, 3, seed=5))

    def test_needs_a_source(self):
        with self.assertRaises(ValueError):
            crowd_scene.assign_sources(3, 0)


class JitterTests(unittest.TestCase):
    MEMBERS = [CrowdMember(float(i), 0.0, yaw=10.0) for i in range(50)]

    def test_within_bounds_and_seeded(self):
        out = crowd_scene.jitter_members(self.MEMBERS, seed=1, yaw_deg=8, scale_frac=0.1)
        self.assertTrue(all(2.0 <= m.yaw <= 18.0 and 0.9 <= m.scale <= 1.1 for m in out))
        self.assertEqual([m.x for m in out], [m.x for m in self.MEMBERS])
        self.assertEqual(out, crowd_scene.jitter_members(self.MEMBERS, seed=1, yaw_deg=8, scale_frac=0.1))
        self.assertGreater(len({round(m.yaw, 6) for m in out}), 40)

    def test_zero_jitter_is_identity(self):
        self.assertEqual(crowd_scene.jitter_members(self.MEMBERS), self.MEMBERS)

    def test_bad_ranges(self):
        with self.assertRaises(ValueError):
            crowd_scene.jitter_members(self.MEMBERS, scale_frac=1.0)
        with self.assertRaises(ValueError):
            crowd_scene.jitter_members(self.MEMBERS, yaw_deg=-1)


class BuildTests(unittest.TestCase):
    def test_sends_members_per_source_and_reads_the_report(self):
        client = mock_client({"element_id": 42, "label": "Plaza crowd", "build_ms": 12,
                              "sources": [{"source": "A", "members": 4}, {"source": "B", "members": 3}]})
        members = [CrowdMember(i * 100.0, -500.0, yaw=5.0, scale=1.0) for i in range(7)]
        crowd = crowd_scene.build_instanced_crowd(client, ["A", "B"], members, label="Plaza crowd", seed=2)
        script, args = client.execute.call_args[0]
        self.assertIn("new DzInstanceGroupNode()", script)
        self.assertIn("getTargetControl().setValue(src)", script)
        self.assertEqual(args["name"], "Plaza_crowd")
        self.assertEqual([s["ref"] for s in args["sources"]], ["A", "B"])
        rows = [row for s in args["sources"] for row in s["members"]]
        self.assertEqual(len(rows), 7)
        self.assertEqual(sorted(r[0] for r in rows), [m.x for m in members])
        self.assertTrue(all(r[1] == 0.0 and r[2] == -500.0 and r[3] == 5.0 for r in rows))
        sizes = sorted(len(s["members"]) for s in args["sources"])
        self.assertEqual(sizes, [3, 4])
        self.assertEqual((crowd.count, crowd.build_ms, crowd.label), (7, 12, "Plaza crowd"))
        self.assertIn("42", crowd.group._locator)

    def test_jitter_is_applied(self):
        client = mock_client({"element_id": 1, "label": "C", "sources": []})
        crowd_scene.build_instanced_crowd(client, ["A"], [CrowdMember(0, 0)] * 5,
                                          yaw_jitter_deg=10, scale_jitter=0.1, seed=9)
        rows = client.execute.call_args[0][1]["sources"][0]["members"]
        self.assertTrue(any(r[3] != 0.0 for r in rows) and any(r[4] != 1.0 for r in rows))

    def test_empty_report_raises(self):
        with self.assertRaises(DazError):
            crowd_scene.build_instanced_crowd(mock_client(None), ["A"], [CrowdMember(0, 0)])

    def test_needs_sources(self):
        with self.assertRaises(ValueError):
            crowd_scene.build_instanced_crowd(mock_client(), [], [CrowdMember(0, 0)])

    def test_remove_crowd(self):
        client = mock_client(9)
        self.assertEqual(crowd_scene.remove_crowd(client, "Plaza crowd"), 9)
        self.assertEqual(client.execute.call_args[0][1], {"node": "Plaza crowd"})
        script = client.execute.call_args[0][0]
        self.assertIn('findAction("DzDeleteAction")', script)  # 0.1 s vs ~60 s per figure
        self.assertIn('!n.inherits("DzBone")', script)


class OrientTests(unittest.TestCase):
    def test_sends_camera_and_counts(self):
        client = mock_client({"cards": 3, "items": 27})
        self.assertEqual(crowd_scene.orient_crowd(client, "Plaza crowd", (100, 600)), 30)
        script, args = client.execute.call_args[0]
        self.assertEqual(args, {"node": "Plaza crowd", "camera": [100.0, 600.0]})
        self.assertIn("Math.atan2(cx - p.x, cz - p.z)", script)  # crowd.facing_yaw convention
        self.assertIn('n.className() != "DzFigure"', script)

    def test_missing_group(self):
        with self.assertRaises(DazError):
            crowd_scene.orient_crowd(mock_client(None), "Nope", (0, 0))


if __name__ == "__main__":
    unittest.main()
