"""Unit tests for dazpy.crowd (focus zones, Poisson-disk scatter, clamped yaw). No Studio."""

import itertools
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from dazpy import crowd
from dazpy.crowd import FocusZones, KeepOut, Region, clamped_yaw, facing_yaw, focus_zones, scatter
from dazpy.math3 import BoundingBox, Vec3
from dazpy.shot_library import depth_of_field_limits

# Camera at eye height on +Z looking level down -Z.
CAM = Vec3(0.0, 160.0, 1000.0)
AIM = Vec3(0.0, 160.0, 0.0)


def min_pair_distance(points):
    return min(math.dist(a, b) for a, b in itertools.combinations(points, 2))


class FocusZoneTests(unittest.TestCase):
    def zones(self, **kw):
        args = dict(focal_length=85.0, f_stop=2.0, focal_distance=500.0)
        args.update(kw)
        return focus_zones(CAM, AIM, **args)

    def test_uses_shot_library_limits(self):
        z = self.zones()
        near, far = depth_of_field_limits(85.0, 2.0, 500.0)
        self.assertAlmostEqual(z.near, near)
        self.assertAlmostEqual(z.far, far)
        self.assertLess(z.near, 500.0)
        self.assertGreater(z.far, 500.0)

    def test_boundaries_level_camera(self):
        # Level camera: depth is just the distance along -Z, the same at feet and head.
        z = self.zones()
        eps = 0.01
        at = lambda d: (0.0, CAM.z - d)  # noqa: E731
        self.assertEqual(z.classify(at(500.0)), "sharp")
        self.assertEqual(z.classify(at(z.near + eps)), "sharp")
        self.assertEqual(z.classify(at(z.far - eps)), "sharp")
        self.assertEqual(z.classify(at(z.near - eps)), "blurred")
        self.assertEqual(z.classify(at(z.far + eps)), "blurred")
        # Off to the side at the same depth stays in the same zone (plane of focus, not sphere).
        self.assertEqual(z.classify((400.0, CAM.z - 500.0)), "sharp")

    def test_behind_camera_is_blurred(self):
        self.assertEqual(self.zones().classify((0.0, CAM.z + 50.0)), "blurred")

    def test_margin_widens_sharp_range(self):
        base = self.zones()
        wide = self.zones(margin_cm=40.0)
        self.assertAlmostEqual(wide.near, base.near - 40.0)
        self.assertAlmostEqual(wide.far, base.far + 40.0)
        p = (0.0, CAM.z - (base.far + 20.0))
        self.assertEqual(base.classify(p), "blurred")
        self.assertEqual(wide.classify(p), "sharp")

    def test_hyperfocal_has_no_far_limit(self):
        z = self.zones(focal_length=24.0, f_stop=16.0, focal_distance=500.0)
        self.assertIsNone(z.far)
        self.assertEqual(z.classify((0.0, CAM.z - 1e6)), "sharp")

    def test_tilted_camera_uses_figure_span(self):
        # Camera looking down: head and feet sit at different depths. A figure whose
        # feet are past the far limit but whose head reaches back into range is sharp.
        cam = Vec3(0.0, 600.0, 1000.0)
        aim = Vec3(0.0, 0.0, 0.0)
        z = focus_zones(cam, aim, focal_length=85.0, f_stop=2.0, focal_distance=500.0)
        straddler = None
        for d in range(0, 3000):
            p = (0.0, 1000.0 - d)
            lo, hi = z.depth_span(p)
            if lo <= z.far < hi:
                straddler = p
                break
        self.assertIsNotNone(straddler)
        self.assertEqual(z.classify(straddler), "sharp")
        short = FocusZones(z.camera, z.forward, z.near, z.far, figure_height=0.0)
        self.assertEqual(short.classify(straddler), "blurred")

    def test_split_keeps_order_and_partitions(self):
        z = self.zones()
        pts = [(0.0, CAM.z - d) for d in (100.0, 500.0, 2000.0, 505.0)]
        sharp, blurred = z.split(pts)
        self.assertEqual(sharp, [pts[1], pts[3]])
        self.assertEqual(blurred, [pts[0], pts[2]])

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            focus_zones(CAM, CAM, focal_length=50.0, f_stop=2.0, focal_distance=100.0)
        with self.assertRaises(ValueError):
            self.zones(margin_cm=-1.0)
        with self.assertRaises(ValueError):
            self.zones(f_stop=0.0)


class RegionTests(unittest.TestCase):
    def test_box_area_bounds_contains(self):
        r = Region.box(-100.0, -50.0, 100.0, 50.0)
        self.assertAlmostEqual(r.area, 20000.0)
        self.assertEqual(r.bounds, (-100.0, -50.0, 100.0, 50.0))
        self.assertTrue(r.contains((0.0, 0.0)))
        self.assertFalse(r.contains((150.0, 0.0)))

    def test_concave_polygon(self):
        # L shape: the notch (top right) is outside.
        r = Region.polygon([(0, 0), (200, 0), (200, 100), (100, 100), (100, 200), (0, 200)])
        self.assertAlmostEqual(r.area, 30000.0)
        self.assertTrue(r.contains((50.0, 150.0)))
        self.assertFalse(r.contains((150.0, 150.0)))

    def test_from_bounding_box_and_vec3(self):
        r = Region.from_bounding_box(BoundingBox(Vec3(-10, 0, -20), Vec3(10, 5, 20)))
        self.assertEqual(r.bounds, (-10.0, -20.0, 10.0, 20.0))
        p = Region.polygon([Vec3(0, 9, 0), Vec3(10, 9, 0), Vec3(0, 9, 10)])
        self.assertEqual(p.vertices[1], (10.0, 0.0))

    def test_rejects_degenerate(self):
        with self.assertRaises(ValueError):
            Region.polygon([(0, 0), (1, 1)])
        with self.assertRaises(ValueError):
            Region.polygon([(0, 0), (1, 1), (2, 2)])
        with self.assertRaises(ValueError):
            Region.box(0, 0, 0, 10)


class ScatterTests(unittest.TestCase):
    REGION = Region.box(0.0, 0.0, 1000.0, 800.0)

    def test_min_spacing_and_inside(self):
        pts = scatter(self.REGION, min_spacing=60.0, seed=1)
        self.assertGreater(len(pts), 50)
        self.assertGreaterEqual(min_pair_distance(pts), 60.0)
        self.assertTrue(all(self.REGION.contains(p) for p in pts))

    def test_fill_is_reasonably_dense(self):
        # Bridson packs roughly 0.6-0.7 of the hexagonal maximum.
        pts = scatter(self.REGION, min_spacing=60.0, seed=1)
        hex_max = self.REGION.area / (math.sqrt(3) / 2 * 60.0 ** 2)
        self.assertGreater(len(pts), 0.5 * hex_max)

    def test_keep_out(self):
        hero = KeepOut((500.0, 400.0), 150.0)
        table = KeepOut(Vec3(200.0, 0.0, 200.0), 80.0)
        pts = scatter(self.REGION, min_spacing=50.0, seed=7, keep_out=[hero, table])
        for p in pts:
            self.assertGreaterEqual(math.dist(p, hero.center), hero.radius)
            self.assertGreaterEqual(math.dist(p, table.center), table.radius)
        self.assertGreaterEqual(min_pair_distance(pts), 50.0)

    def test_fills_parts_cut_off_by_keep_out(self):
        # A keep-out wall splits a long strip in two; both halves get points.
        strip = Region.box(0.0, 0.0, 1000.0, 100.0)
        wall = KeepOut((500.0, 50.0), 120.0)
        pts = scatter(strip, min_spacing=40.0, seed=3, keep_out=[wall])
        self.assertTrue(any(p[0] < 380.0 for p in pts))
        self.assertTrue(any(p[0] > 620.0 for p in pts))

    def test_polygon_region(self):
        r = Region.polygon([(0, 0), (600, 0), (600, 300), (300, 300), (300, 600), (0, 600)])
        pts = scatter(r, min_spacing=40.0, seed=2)
        self.assertTrue(all(r.contains(p) for p in pts))
        self.assertFalse(any(p[0] > 300 and p[1] > 300 for p in pts))

    def test_seed_determinism(self):
        a = scatter(self.REGION, min_spacing=60.0, seed=42, count=30)
        b = scatter(self.REGION, min_spacing=60.0, seed=42, count=30)
        c = scatter(self.REGION, min_spacing=60.0, seed=43, count=30)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_count_and_density(self):
        self.assertEqual(len(scatter(self.REGION, min_spacing=60.0, count=25)), 25)
        # 80 m² × 0.5 / m² = 40 figures.
        self.assertEqual(len(scatter(self.REGION, min_spacing=60.0, density=0.5)), 40)
        self.assertEqual(scatter(self.REGION, min_spacing=60.0, count=0), [])
        # Asking for more than fits returns what fits.
        tiny = Region.box(0.0, 0.0, 100.0, 100.0)
        pts = scatter(tiny, min_spacing=60.0, count=100)
        self.assertLess(len(pts), 100)
        self.assertGreaterEqual(min_pair_distance(pts), 60.0)

    def test_subset_spreads_over_region(self):
        pts = scatter(self.REGION, min_spacing=40.0, seed=5, count=20)
        self.assertTrue(any(p[0] < 500 for p in pts) and any(p[0] > 500 for p in pts))
        self.assertTrue(any(p[1] < 400 for p in pts) and any(p[1] > 400 for p in pts))

    def test_fully_blocked_region_is_empty(self):
        r = Region.box(0.0, 0.0, 100.0, 100.0)
        self.assertEqual(scatter(r, min_spacing=10.0, keep_out=[KeepOut((50.0, 50.0), 200.0)]), [])

    def test_rejects_bad_input(self):
        for kw in ({"min_spacing": 0.0}, {"min_spacing": 10.0, "count": 5, "density": 1.0},
                   {"min_spacing": 10.0, "count": -1}, {"min_spacing": 10.0, "density": -1.0},
                   {"min_spacing": 10.0, "attempts": 0}):
            with self.assertRaises(ValueError, msg=kw):
                scatter(self.REGION, **kw)
        with self.assertRaises(ValueError):
            KeepOut((0.0, 0.0), -1.0)


class YawTests(unittest.TestCase):
    def test_facing_yaw_axes(self):
        self.assertAlmostEqual(facing_yaw((0, 0), (0, 100)), 0.0)
        self.assertAlmostEqual(facing_yaw((0, 0), (100, 0)), 90.0)
        self.assertAlmostEqual(facing_yaw((0, 0), (-100, 0)), -90.0)
        self.assertAlmostEqual(abs(facing_yaw((0, 0), (0, -100))), 180.0)
        self.assertAlmostEqual(facing_yaw(Vec3(0, 0, 0), Vec3(100, 500, 100)), 45.0)
        self.assertEqual(facing_yaw((5, 5), (5, 5)), 0.0)

    def test_clamp_inside_limit_is_exact(self):
        self.assertAlmostEqual(clamped_yaw((0, 0), (100, 1000), 0.0), facing_yaw((0, 0), (100, 1000)))

    def test_clamp_bounds(self):
        self.assertAlmostEqual(clamped_yaw((0, 0), (100, 0), 0.0), 25.0)
        self.assertAlmostEqual(clamped_yaw((0, 0), (-100, 0), 0.0), -25.0)
        self.assertAlmostEqual(clamped_yaw((0, 0), (100, 0), 0.0, max_deg=None), 90.0)
        self.assertAlmostEqual(clamped_yaw((0, 0), (100, 0), 0.0, max_deg=0.0), 0.0)

    def test_clamp_wraps_across_180(self):
        # Base 170, target at -170 (20° turn the short way, through 180).
        target = (math.sin(math.radians(-170)), math.cos(math.radians(-170)))
        self.assertAlmostEqual(clamped_yaw((0, 0), target, 170.0), -170.0)
        self.assertAlmostEqual(clamped_yaw((0, 0), target, 170.0, max_deg=5.0), 175.0)

    def test_clamp_never_exceeds_limit(self):
        for base in range(-180, 180, 17):
            for ang in range(0, 360, 13):
                t = (math.sin(math.radians(ang)) * 300, math.cos(math.radians(ang)) * 300)
                y = clamped_yaw((0, 0), t, float(base), max_deg=25.0)
                self.assertLessEqual(abs(crowd.wrap_degrees(y - base)), 25.0 + 1e-9)
                self.assertTrue(-180.0 <= y < 180.0)

    def test_rejects_negative_limit(self):
        with self.assertRaises(ValueError):
            clamped_yaw((0, 0), (1, 1), 0.0, max_deg=-1.0)


if __name__ == "__main__":
    unittest.main()
