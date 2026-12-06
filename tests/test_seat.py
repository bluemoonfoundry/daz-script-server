"""Unit tests for dazpy.seat: seat surfaces from vertex heights, fit_check. No Studio."""

import contextlib
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from dazpy import build_sit_recipe
from dazpy._interaction_profile import BalanceTarget, FootTarget
from dazpy.seat import (body_yaw, fit_check, find_seat_surface, pelvis_clearance, plan_sit, rear_reach,
                        overhang_reach, rest_height, settle_lift, sit_on, snap_direction, _turn_and_move)


# ── synthetic props: vertices only, like /geometry/frames gives them ─────────


def grid(x0, x1, z0, z1, y, step=2.0, dome=0.0):
    """A horizontal sheet of vertices at height *y*; *dome* raises its middle."""
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    rx, rz = (x1 - x0) / 2, (z1 - z0) / 2
    out = []
    nx, nz = int((x1 - x0) / step), int((z1 - z0) / step)
    for i in range(nx + 1):
        for k in range(nz + 1):
            x, z = x0 + i * step, z0 + k * step
            bump = dome * max(0.0, 1 - ((x - cx) / rx) ** 2) * max(0.0, 1 - ((z - cz) / rz) ** 2)
            out.append((x, y + bump, z))
    return out


def wall_x(x0, x1, z, y0, y1, step=2.0):
    """A vertical panel along x (a backrest or headboard)."""
    return [(x0 + i * step, y0 + j * step, z)
            for i in range(int((x1 - x0) / step) + 1) for j in range(int((y1 - y0) / step) + 1)]


def post(x, z, y0, y1, step=2.0):
    return [(x, y0 + j * step, z) for j in range(int((y1 - y0) / step) + 1)]


def chair(seat=45.0, back_top=100.0, dome=0.0, offset=(0.0, 0.0)):
    ox, oz = offset
    verts = grid(-22, 22, -22, 22, seat, dome=dome) + grid(-22, 22, -22, 22, seat - 4)
    for x in (-21, 21):
        for z in (-21, 21):
            verts += post(x, z, 0, seat - 4)
    verts += wall_x(-22, 22, -23, seat, back_top)
    return [(x + ox, y, z + oz) for x, y, z in verts]


def bed():
    mattress = grid(-45, 45, -95, 95, 55, step=4) + grid(-45, 45, -95, 95, 35, step=4)
    headboard = wall_x(-46, 46, -97, 0, 120, step=4)
    return mattress + headboard + post(-44, 94, 0, 35) + post(44, 94, 0, 35)


def sofa():
    seat = grid(-90, 90, -30, 30, 45, step=4) + grid(-90, 90, -30, 30, 20, step=4)
    arms = grid(-110, -90, -30, 30, 65, step=4) + grid(90, 110, -30, 30, 65, step=4)
    back = wall_x(-90, 90, -32, 20, 90, step=4)
    return seat + arms + back


class FindSeatSurfaceTests(unittest.TestCase):
    def test_tall_backrest_chair_seat_is_not_the_box_top(self):
        surface = find_seat_surface(chair(seat=45, back_top=111))
        self.assertIsNotNone(surface)
        self.assertAlmostEqual(surface.height, 45.0, delta=0.5)
        self.assertAlmostEqual(surface.prop_top, 111.0, delta=0.5)
        self.assertAlmostEqual(surface.center[0], 0.0, delta=2.5)
        self.assertAlmostEqual(surface.center[2], 0.0, delta=2.5)
        self.assertGreater(surface.area, 1500)

    def test_backrest_direction_points_at_the_back(self):
        surface = find_seat_surface(chair())
        bx, bz = surface.back_direction
        self.assertAlmostEqual(bx, 0.0, delta=0.1)
        self.assertAlmostEqual(bz, -1.0, delta=0.1)

    def test_stool_has_no_back(self):
        verts = grid(-15, 15, -15, 15, 70) + post(-14, -14, 0, 70) + post(14, 14, 0, 70)
        surface = find_seat_surface(verts)
        self.assertAlmostEqual(surface.height, 70.0, delta=0.5)
        self.assertIsNone(surface.back_direction)

    def test_domed_cushion_height_is_the_top_of_the_dome(self):
        surface = find_seat_surface(chair(seat=45, dome=5.0))
        self.assertAlmostEqual(surface.height, 50.0, delta=1.0)
        self.assertLess(surface.height_at(-20.5, 20.5), 46.0)  # the front rim stays low

    def test_bed_mattress_top(self):
        surface = find_seat_surface(bed())
        self.assertAlmostEqual(surface.height, 55.0, delta=0.5)
        self.assertAlmostEqual(surface.back_direction[1], -1.0, delta=0.1)

    def test_sofa_seat_not_the_arm_rests(self):
        surface = find_seat_surface(sofa())
        self.assertAlmostEqual(surface.height, 45.0, delta=0.5)
        self.assertAlmostEqual(surface.center[0], 0.0, delta=3.0)

    def test_footprint_restricts_to_one_chair(self):
        verts = chair(seat=45) + chair(seat=60, offset=(100.0, 0.0))
        surface = find_seat_surface(verts, footprint=(70, -30, 130, 30))
        self.assertAlmostEqual(surface.height, 60.0, delta=0.5)
        self.assertAlmostEqual(surface.center[0], 100.0, delta=2.5)

    def test_world_position_does_not_matter(self):
        moved = [(x + 333.0, y + 12.0, z - 71.0) for x, y, z in chair()]
        surface = find_seat_surface(moved)
        self.assertAlmostEqual(surface.height, 57.0, delta=0.5)
        self.assertAlmostEqual(surface.center[0], 333.0, delta=2.5)

    def test_nothing_to_sit_on(self):
        self.assertIsNone(find_seat_surface([]))
        self.assertIsNone(find_seat_surface(post(0, 0, 0, 200)))
        self.assertIsNone(find_seat_surface(wall_x(-50, 50, 0, 0, 200)))
        # a footprint with no vertices in it
        self.assertIsNone(find_seat_surface(chair(), footprint=(500, 500, 600, 600)))

    def test_to_dict(self):
        d = find_seat_surface(chair()).to_dict()
        self.assertEqual(set(d), {"height", "center", "area", "band", "prop_bottom", "prop_top",
                                  "back_direction", "cells", "cell", "thickness", "yaw",
                                  "obstacle_cells"})


# ── figure side ───────────────────────────────────────────────────────────────


def buttocks(center, bottom, radius=10.0, step=2.0):
    """A bowl of skin vertices whose lowest point is *bottom* under *center*."""
    cx, cz = center
    out = []
    n = int(radius / step)
    for i in range(-n, n + 1):
        for k in range(-n, n + 1):
            x, z = cx + i * step, cz + k * step
            r = math.hypot(i * step, k * step)
            if r <= radius:
                out.append((x, bottom + r * r / radius / 2, z))
    return out


class FitCheckTests(unittest.TestCase):
    def setUp(self):
        self.surface = find_seat_surface(chair(seat=45))

    def test_resting_on_the_seat_passes(self):
        verts = buttocks((0.0, 0.0), 45.5)
        fit = fit_check(verts, (0.0, 55.0, 0.0), self.surface)
        self.assertAlmostEqual(fit.pelvis_gap, 0.5, delta=1e-6)
        self.assertEqual(fit.penetration, 0.0)
        self.assertTrue(fit.passed)
        self.assertTrue(fit.to_dict()["passed"])

    def test_floating_fails_the_gap(self):
        fit = fit_check(buttocks((0.0, 0.0), 49.0), (0.0, 60.0, 0.0), self.surface)
        self.assertAlmostEqual(fit.pelvis_gap, 4.0, delta=1e-6)
        self.assertFalse(fit.gap_ok)
        self.assertFalse(fit.passed)

    def test_sinking_fails_penetration(self):
        fit = fit_check(buttocks((0.0, 0.0), 42.0), (0.0, 52.0, 0.0), self.surface)
        self.assertAlmostEqual(fit.penetration, 3.0, delta=1e-6)
        self.assertGreater(fit.penetrating_vertices, 0)
        self.assertFalse(fit.passed)

    def test_limbs_under_the_seat_do_not_count(self):
        # Lower legs tucked under the seat pan, 30 cm below the surface.
        verts = buttocks((0.0, 0.0), 45.5) + post(5, 10, 5, 15)
        fit = fit_check(verts, (0.0, 55.0, 0.0), self.surface)
        self.assertTrue(fit.passed)

    def test_thigh_through_the_seat_fails(self):
        verts = buttocks((0.0, 0.0), 45.5) + [(8.0, 44.0, 15.0)]
        fit = fit_check(verts, (0.0, 55.0, 0.0), self.surface)
        self.assertAlmostEqual(fit.penetration, 1.0, delta=1e-6)
        self.assertFalse(fit.penetration_ok)

    def test_no_skin_over_the_seat(self):
        fit = fit_check(buttocks((200.0, 0.0), 45.5), (200.0, 55.0, 0.0), self.surface)
        self.assertIsNone(fit.pelvis_gap)
        self.assertFalse(fit.passed)

    def test_floor_is_not_checked_by_default(self):
        fit = fit_check(buttocks((0.0, 0.0), 45.5), (0.0, 55.0, 0.0), self.surface)
        self.assertIsNone(fit.floor_gap)
        self.assertTrue(fit.floor_ok)
        self.assertIsNone(fit.floor_warning())

    def test_feet_through_the_floor_are_reported_not_failed(self):
        verts = buttocks((0.0, 0.0), 45.5) + [(10.0, -3.6, 45.0)]  # a heel under the floor
        fit = fit_check(verts, (0.0, 55.0, 0.0), self.surface, floor=0.0)
        self.assertAlmostEqual(fit.floor_gap, -3.6)
        self.assertFalse(fit.floor_ok)
        self.assertTrue(fit.passed)  # the seat fits; the floor is a warning
        self.assertIn("3.6 cm through the floor", fit.floor_warning())
        self.assertEqual(fit.to_dict()["floor_gap"], fit.floor_gap)
        self.assertFalse(fit.to_dict()["floor_ok"])

    def test_dangling_feet_are_fine(self):
        verts = buttocks((0.0, 0.0), 45.5) + [(10.0, 6.0, 45.0)]
        fit = fit_check(verts, (0.0, 55.0, 0.0), self.surface, floor=0.0)
        self.assertAlmostEqual(fit.floor_gap, 6.0)
        self.assertTrue(fit.floor_ok)

    def test_pelvis_clearance(self):
        verts = buttocks((3.0, 4.0), 40.0) + [(3.0, 20.0, 60.0)]  # a foot far forward
        self.assertAlmostEqual(pelvis_clearance(verts, (3.0, 52.0, 4.0)), 12.0)
        self.assertIsNone(pelvis_clearance(verts, (100.0, 52.0, 0.0)))

    def test_seat_point_rests_the_buttocks_on_the_surface(self):
        verts = buttocks((0.0, 0.0), 0.0)  # standing at the origin
        pelvis = (0.0, 11.0, 0.0)
        target = self.surface.seat_point(pelvis_clearance(verts, pelvis))
        shift = [t - p for t, p in zip(target, pelvis)]
        moved = [(x + shift[0], y + shift[1], z + shift[2]) for x, y, z in verts]
        fit = fit_check(moved, target, self.surface)
        self.assertAlmostEqual(fit.pelvis_gap, 0.0, delta=1e-6)
        self.assertTrue(fit.passed)


class SitRecipeTests(unittest.TestCase):
    def test_seat_point_alone_leaves_the_feet_to_the_pose(self):
        recipe = build_sit_recipe("G9", seat_point=(0.0, 55.0, 0.0))
        self.assertEqual([type(c) for c in recipe.constraints], [BalanceTarget])

    def test_support_points_place_the_feet(self):
        recipe = build_sit_recipe("G9", seat_point=(0.0, 55.0, 0.0),
                                  support_points=[(-10.0, 0.0, 40.0), (10.0, 0.0, 40.0)])
        feet = [c for c in recipe.constraints if isinstance(c, FootTarget)]
        self.assertEqual([f.target_point for f in feet], [(-10.0, 0.0, 40.0), (10.0, 0.0, 40.0)])


# ── sit_on against a fake scene ───────────────────────────────────────────────


class _FakeFrames:
    def __init__(self, verts, pelvis, bones=None):
        self.vertices = [verts]
        self._pelvis = pelvis
        self._bones = bones or {}

    def bone(self, name):
        return [self._bones.get(name, self._pelvis)]


class _FakeClient:
    """export_geometry_frames returns the figure, moved by what the recipe applied."""

    def __init__(self, scene):
        self.scene = scene
        self.busy_waits = []

    @contextlib.contextmanager
    def waiting_out_busy(self, max_wait):
        self.busy_waits.append(max_wait)
        yield self

    def export_geometry_frames(self, frames, node=None, bones=None):
        dx, dy, dz = self.scene.offset
        verts = [(x + dx, y + dy, z + dz) for x, y, z in self.scene.figure]
        px, py, pz = self.scene.pelvis
        bones = {b: (x + dx, y + dy, z + dz) for b, (x, y, z) in self.scene.bones.items()}
        return _FakeFrames(verts, (px + dx, py + dy, pz + dz), bones)


def _y_quat(degrees):
    """A Y turn as Studio's getWSRot() returns it: the conjugate of the usual form."""
    h = math.radians(degrees) / 2.0
    return {"x": 0.0, "y": -math.sin(h), "z": 0.0, "w": math.cos(h)}


class _FakeNode:
    def __init__(self, euler=(0.0, 0.0, 0.0), world_yaw=None):
        self.local_euler = euler
        self.rotations = []
        self.rotation = _y_quat(euler[1] if world_yaw is None else world_yaw)

    def set_rotation(self, x, y, z):
        self.rotations.append((x, y, z))
        self.local_euler = (x, y, z)


class _FakeScene:
    frame = 0

    def __init__(self, prop_yaw=0.0, prop_world_yaw=None):
        self.figure = buttocks((0.0, 0.0), 0.0)  # sitting pose, at the origin
        self.pelvis = (0.0, 11.0, 0.0)
        self.bones = {}
        self.offset = (0.0, 0.0, 0.0)
        self._client = _FakeClient(self)
        self.recipes = []
        self.worn_reads = 0
        self.prop = _FakeNode((0.0, prop_yaw, 0.0), world_yaw=prop_world_yaw)
        self.skeleton = _FakeNode()

    def resolve_node(self, ref):
        return self.prop

    def find_skeleton_by_label(self, label):
        return self.skeleton

    def apply_interaction_recipe(self, recipe):
        self.recipes.append(recipe)
        target = recipe.constraints[0].center_of_mass_hint
        self.offset = tuple(t - p for t, p in zip(target, self.pelvis))
        return None


class SitOnTests(unittest.TestCase):
    def sit(self, verts, scene=None, worn=None, clothes=None, **kwargs):
        """*clothes* maps an item label to its vertices relative to the figure's skin (moved with it)."""
        import dazpy.seat as seat_mod
        scene = scene or _FakeScene()
        original = seat_mod.prop_vertices, seat_mod.worn_lowest_point, seat_mod.worn_vertices
        seat_mod.prop_vertices = lambda _scene, _prop: verts
        seat_mod.worn_lowest_point = lambda _scene, _figure: worn

        def worn_vertices(_scene, _figure):
            scene.worn_reads += 1
            dx, dy, dz = scene.offset
            return [(label, [(x + dx, y + dy, z + dz) for x, y, z in item])
                    for label, item in (clothes or {}).items()]

        seat_mod.worn_vertices = worn_vertices
        try:
            return sit_on(scene, "G9", "Chair", **kwargs)
        finally:
            seat_mod.prop_vertices, seat_mod.worn_lowest_point, seat_mod.worn_vertices = original

    def skirt(self, scene, thickness):
        """A skirt hanging *thickness* cm under the seated figure's buttocks."""
        return {"Skirt": [(x, y - thickness, z) for x, y, z in scene.figure]}

    def test_clothing_is_not_read_by_default(self):
        scene = _FakeScene()
        result = self.sit(chair(seat=45), scene, clothes=self.skirt(scene, 3.0))
        self.assertEqual(scene.worn_reads, 0)
        self.assertTrue(result.passed)
        self.assertFalse(result.fit.clothing_checked)
        self.assertFalse(result.to_dict()["fit_check"]["clothing_checked"])

    def test_thick_clothing_sinking_into_the_cushion_fails(self):
        scene = _FakeScene()
        result = self.sit(chair(seat=45), scene, clothes=self.skirt(scene, 3.0), include_clothing=True)
        self.assertEqual(scene.worn_reads, 1)
        self.assertTrue(result.fit.clothing_checked)
        self.assertAlmostEqual(result.fit.penetration, 3.0, delta=0.6)
        self.assertGreater(result.fit.penetrating_vertices, 0)
        self.assertEqual(result.fit.penetrating_node, "Skirt")
        self.assertFalse(result.passed)
        d = result.to_dict()["fit_check"]
        self.assertEqual(d["penetrating_node"], "Skirt")
        self.assertTrue(d["clothing_checked"])

    def test_fitted_clothing_within_the_limit_passes(self):
        scene = _FakeScene()
        result = self.sit(chair(seat=45), scene, clothes=self.skirt(scene, 0.5), include_clothing=True)
        self.assertTrue(result.passed, result.fit)
        self.assertLess(result.fit.penetration, 1.0)

    def test_clothing_does_not_change_the_pelvis_gap(self):
        scene = _FakeScene()
        bare = self.sit(chair(seat=45), _FakeScene())
        dressed = self.sit(chair(seat=45), scene, clothes=self.skirt(scene, 3.0), include_clothing=True)
        self.assertAlmostEqual(dressed.fit.pelvis_gap, bare.fit.pelvis_gap)

    def test_merging_worn_fits_takes_the_deepest_and_sums_the_counts(self):
        from dazpy.seat import FitCheck, merge_worn_fit
        skin = FitCheck(pelvis_gap=0.2, penetration=0.4, penetrating_vertices=0, obstacle_vertices=2,
                        floor=0.0, floor_gap=1.5)
        coat = FitCheck(pelvis_gap=-5.0, penetration=2.5, penetrating_vertices=7, obstacle_vertices=14)
        shirt = FitCheck(pelvis_gap=None, penetration=0.1, penetrating_vertices=0, obstacle_vertices=1)
        fit = merge_worn_fit(skin, "G9", [("Coat", coat), ("Shirt", shirt)])
        self.assertEqual(fit.pelvis_gap, 0.2)  # the skin's: clothing between skin and seat is no gap
        self.assertEqual(fit.penetration, 2.5)
        self.assertEqual(fit.penetrating_vertices, 7)
        self.assertEqual(fit.penetrating_node, "Coat")
        self.assertEqual(fit.obstacle_vertices, 17)
        self.assertEqual(fit.obstacle_node, "Coat")
        self.assertEqual(fit.floor_gap, 1.5)
        self.assertTrue(fit.clothing_checked)
        self.assertFalse(fit.passed)

    def test_merging_keeps_the_skin_as_the_worst_node_when_clothing_is_clear(self):
        from dazpy.seat import FitCheck, merge_worn_fit
        skin = FitCheck(pelvis_gap=0.0, penetration=0.6, penetrating_vertices=0, obstacle_vertices=3)
        shirt = FitCheck(pelvis_gap=None, penetration=0.0, penetrating_vertices=0)
        fit = merge_worn_fit(skin, "G9", [("Shirt", shirt)])
        self.assertEqual(fit.penetrating_node, "G9")
        self.assertEqual(fit.obstacle_node, "G9")
        self.assertTrue(fit.passed)

    def test_merging_with_nothing_worn(self):
        from dazpy.seat import FitCheck, merge_worn_fit
        skin = FitCheck(pelvis_gap=0.0, penetration=0.0, penetrating_vertices=0)
        fit = merge_worn_fit(skin, "G9", [])
        self.assertTrue(fit.clothing_checked)
        self.assertIsNone(fit.penetrating_node)
        self.assertIsNone(fit.obstacle_node)

    def test_floor_is_the_props_bottom(self):
        result = self.sit(chair(seat=45))
        self.assertEqual(result.fit.floor, result.surface.prop_bottom)
        self.assertEqual(result.fit.lowest_node, "G9")
        self.assertTrue(result.fit.floor_ok)
        self.assertEqual(result.to_dict()["warnings"], [])

    def test_heels_through_the_floor_are_a_warning(self):
        result = self.sit(chair(seat=45), worn=(-3.6, "Aria Sandals"))
        self.assertAlmostEqual(result.fit.floor_gap, -3.6)
        self.assertEqual(result.fit.lowest_node, "Aria Sandals")
        self.assertTrue(result.passed)
        [warning] = result.warnings
        self.assertIn("'Aria Sandals'", warning)
        self.assertEqual(result.to_dict()["warnings"], [warning])

    def test_worn_items_above_the_skin_do_not_count(self):
        result = self.sit(chair(seat=45), worn=(500.0, "Hat"))
        self.assertEqual(result.fit.lowest_node, "G9")

    def test_floor_override(self):
        result = self.sit(chair(seat=45), worn=(-3.6, "Aria Sandals"), floor=-10.0)
        self.assertAlmostEqual(result.fit.floor_gap, 6.4)
        self.assertEqual(result.warnings, [])

    def test_sits_on_the_cushion_back_against_the_backrest(self):
        scene = _FakeScene()
        result = self.sit(chair(seat=45, back_top=110, offset=(50.0, 0.0)), scene)
        x, y, z = result.seat_point
        self.assertAlmostEqual(y, 56.0, delta=0.5)  # bowl bottom 11 cm under the pelvis, on the 45 cm seat
        self.assertAlmostEqual(x, 50.0, delta=2.5)
        self.assertAlmostEqual(z, -10.0, delta=1.0)  # buttocks (10 cm behind the pelvis) at the rear edge
        self.assertTrue(result.plan.against_back)
        self.assertAlmostEqual(result.yaw_degrees, 0.0)  # backrest at -Z: face +Z
        self.assertEqual(scene.skeleton.rotations, [])  # already facing that way
        self.assertTrue(result.passed, result.fit)
        d = result.to_dict()
        self.assertTrue(d["fit_check"]["passed"])
        self.assertEqual(len(d["plans"]), 3)  # +Z first, then the side axes; never facing the backrest

    def test_turns_to_face_away_from_a_backrest_on_the_side(self):
        turned = [(-z, y, x) for x, y, z in chair()]  # backrest now at +X
        scene = _FakeScene(prop_yaw=-90.0)
        result = self.sit(turned, scene)
        self.assertAlmostEqual(result.yaw_degrees, -90.0)  # face -X
        self.assertAlmostEqual(scene.skeleton.local_euler[1], -90.0)
        self.assertAlmostEqual(result.seat_point[0], 10.0, delta=1.0)
        self.assertTrue(result.passed)

    def test_no_turning(self):
        scene = _FakeScene()
        scene.skeleton.local_euler = (0.0, 90.0, 0.0)
        result = self.sit(chair(), scene, turn=False)
        self.assertAlmostEqual(result.yaw_degrees, 90.0)
        self.assertEqual(scene.skeleton.rotations, [])
        self.assertEqual(len(result.plans), 1)

    def test_waits_out_a_busy_studio(self):
        # Studio reports busy for a moment after a pose change on a clothed figure.
        scene = _FakeScene()
        self.sit(chair(), scene)
        self.assertEqual(scene._client.busy_waits, [120.0])

    def test_no_seat_raises(self):
        with self.assertRaisesRegex(ValueError, "no seat surface"):
            self.sit(post(0, 0, 0, 200))


def chair_pose(pelvis=(0.0, 20.0, 0.0)):
    """A figure in a chair pose facing +Z: buttocks 20 cm under the pelvis,
    thighs 42 cm forward at seat level, calves hanging 45 cm from the knees."""
    px, py, pz = pelvis
    seat = py - 20.0
    verts = [(x + px, y, z + pz) for x, y, z in buttocks((0.0, 0.0), seat)]
    verts += [(px + dx, seat + dy, pz + dz) for dx in (-8.0, 0.0, 8.0)
              for dz in range(0, 41, 4) for dy in (2.0, 8.0)]
    verts += [(px + dx, seat - dy, pz + 42.0) for dx in (-6.0, 6.0) for dy in range(0, 46, 3)]
    return verts, pelvis


class PlanSitTests(unittest.TestCase):
    def test_chair_faces_away_from_the_back(self):
        verts, pelvis = chair_pose()
        plans = plan_sit(find_seat_surface(chair(seat=45)), verts, pelvis)
        best = plans[0]
        self.assertTrue(best.fit.passed, best.fit)
        self.assertTrue(best.against_back)
        self.assertAlmostEqual(best.yaw_degrees, 0.0)
        self.assertAlmostEqual(best.seat_point[1], 65.0, delta=0.6)

    def test_bed_faces_off_its_side_not_down_its_length(self):
        verts, pelvis = chair_pose()
        surface = find_seat_surface(bed())
        plans = plan_sit(surface, verts, pelvis)
        along = [p for p in plans if p.against_back]
        self.assertEqual(len(along), 1)
        self.assertFalse(along[0].fit.passed)  # calves through the mattress
        best = plans[0]
        self.assertTrue(best.fit.passed, best.fit)
        self.assertAlmostEqual(abs(best.yaw_degrees), 90.0)
        # the knees end at the long edge (x = +-45), the calves hang past it
        self.assertAlmostEqual(abs(best.seat_point[0]), 45.0 - 42.0, delta=2.5)
        self.assertAlmostEqual(best.seat_point[1], 75.0, delta=0.6)

    def test_turned_figure_is_planned_from_its_own_facing(self):
        # The same pose already turned to face +X (yaw 90).
        verts, pelvis = chair_pose()
        turned = [(z, y, -x) for x, y, z in verts]
        plans = plan_sit(find_seat_surface(chair(seat=45)), turned, pelvis, figure_yaw=90.0)
        self.assertAlmostEqual(plans[0].yaw_degrees, 0.0)
        self.assertTrue(plans[0].fit.passed, plans[0].fit)

    def test_no_turn_keeps_the_facing(self):
        verts, pelvis = chair_pose()
        plans = plan_sit(find_seat_surface(bed()), verts, pelvis, turn=False)
        self.assertEqual([p.yaw_degrees for p in plans], [0.0])

    def test_standing_figure_is_refused(self):
        # Feet under the pelvis, 95 cm down: it would "sit" standing on the cushion.
        standing = buttocks((0.0, 0.0), 0.0) + [(dx, 0.0, 0.0) for dx in (-8.0, 8.0)]
        pelvis = (0.0, 95.0, 0.0)
        standing = [(x, y + 85.0, z) if y > 0.5 else (x, y, z) for x, y, z in standing]
        with self.assertRaisesRegex(ValueError, "sitting pose"):
            plan_sit(find_seat_surface(chair()), standing, pelvis)

    def test_nothing_to_sit_with(self):
        self.assertEqual(plan_sit(find_seat_surface(chair()), [(0.0, 50.0, 0.0)], (0.0, 40.0, 0.0)), [])

    def test_rest_height_follows_the_dome(self):
        surface = find_seat_surface(chair(seat=45, dome=5.0))
        bowl = buttocks((0.0, 0.0), 0.0)
        self.assertAlmostEqual(rest_height(bowl, (0.0, 20.0, 0.0), surface), 70.0, delta=0.6)
        self.assertIsNone(rest_height(bowl, (300.0, 20.0, 0.0), surface))

    def test_overhang_reach(self):
        verts, pelvis = chair_pose()
        self.assertAlmostEqual(overhang_reach(verts, pelvis, (0.0, 1.0), 20.0), 42.0)
        # shins slanting back under the seat: the edge goes where the slant starts
        slanted = verts + [(0.0, 0.0 - d, 42.0 - d) for d in range(2, 30, 2)]
        self.assertAlmostEqual(overhang_reach(slanted, pelvis, (0.0, 1.0), 20.0), 30.0)  # 12 cm deep
        # sideways, the right calf is 6 cm out
        self.assertAlmostEqual(overhang_reach(verts, pelvis, (1.0, 0.0), 20.0), 6.0)
        self.assertIsNone(overhang_reach(buttocks((0.0, 0.0), 0.0), (0.0, 20.0, 0.0), (0.0, 1.0), 20.0))


class PlacementTests(unittest.TestCase):
    def test_seat_point_without_a_back_is_the_center(self):
        surface = find_seat_surface(grid(-15, 15, -15, 15, 70) + post(-14, -14, 0, 70))
        self.assertEqual(surface.seat_point(10.0, rear_reach=12.0), (surface.center[0], 80.0, surface.center[2]))

    def test_setback_never_passes_the_middle(self):
        surface = find_seat_surface(chair())
        self.assertAlmostEqual(surface.seat_point(0.0, rear_reach=80.0)[2], surface.center[2])

    def test_rear_reach(self):
        verts = buttocks((0.0, 0.0), 0.0) + [(0.0, 60.0, -30.0)]  # a hand far behind, above the band
        self.assertAlmostEqual(rear_reach(verts, (0.0, 11.0, 0.0), (0.0, -1.0), below=11.0), 10.0)
        self.assertEqual(rear_reach([], (0.0, 11.0, 0.0), (0.0, -1.0)), 0.0)

    def test_snap_direction(self):
        sx, sz = snap_direction((-0.97, -0.23))
        self.assertAlmostEqual(sx, -1.0)
        self.assertAlmostEqual(sz, 0.0, places=9)
        # a prop turned 30 degrees snaps to its own axes
        sx, sz = snap_direction((math.sin(math.radians(25)), math.cos(math.radians(25))), yaw_degrees=30.0)
        self.assertAlmostEqual(math.degrees(math.atan2(sx, sz)), 30.0)
        # too far from any axis: unchanged
        self.assertEqual(snap_direction((0.7071, 0.7071)), (0.7071, 0.7071))


def cushion_sofa(n=3, width=60.0, seam=3.0, depth=44.0):
    """A sofa of *n* cushions, each *width* cm wide, *depth* deep and domed, with a seam dip between them."""
    verts = []
    x0 = -n * width / 2
    d = depth / 2
    for c in range(n):
        a = x0 + c * width
        verts += grid(a + seam / 2, a + width - seam / 2, -d, d, 45, step=2, dome=3.0)
    verts += grid(x0, -x0, -d, d, 20, step=4)
    verts += wall_x(x0, -x0, -d - 2, 20, 90, step=4)
    return verts


def deep_back_sofa(arm_inner=100.0, shift=0.0):
    """A sofa shaped like a real one: three 46 cm cushions (x -54..0, z -90..90)
    on a wider 15 cm base, chunky 66 cm arms (102 x 24 cm, wider than most)
    with a low lip at their front, and a
    deep back cushion block (x 0..46) whose flat top at 88 cm is about as wide
    as the seat. Its front face fills every band from the base to the top.
    *arm_inner* is |z| of the arms' inner faces; *shift* moves it all along z."""
    verts = []
    for a, b in ((-90, -32), (-28, 28), (32, 90)):
        verts += grid(-54, -2, a, b, 46, step=4, dome=1.0)
    verts += grid(-56, 46, -124, 124, 15, step=4)  # base, wider than everything
    for z0, z1 in ((-124, -arm_inner), (arm_inner, 124)):  # 10 cm clear of the end cushions, as on the live sofa
        verts += grid(-56, 46, z0, z1, 66, step=4)  # arms
        verts += grid(-58, -56, z0, z1, 44, step=2)  # the arm's front lip, at seat height
    verts += grid(2, 46, -96, 96, 88, step=4)  # back cushion top
    verts += [(0.0, y, z) for y in range(15, 89, 2) for z in range(-96, 97, 4)]  # its front face
    return [(x, y, z + shift) for x, y, z in verts]


def boxy_sofa():
    """sofa() with arms solid down to the floor, as on a real sofa: vertices at their top and bottom only."""
    return sofa() + grid(-110, -90, -30, 30, 0, step=4) + grid(90, 110, -30, 30, 0, step=4)


def long_legged_pose(pelvis=(0.0, 65.0, 0.0), splay_dip=0.0):
    """chair_pose with thighs reaching 64 cm forward (knees well past a 30 cm deep seat's arm rest
    when sitting sideways); *splay_dip* cm sinks a thigh splayed 20 cm to the side into the seat."""
    verts, pelvis = chair_pose(pelvis)
    px, py, pz = pelvis
    seat = py - 20.0
    verts += [(px + dx, seat + dy, pz + dz) for dx in (-6.0, -3.0, 0.0, 3.0, 6.0)
              for dz in range(44, 65, 2) for dy in (2.0, 6.0)]
    if splay_dip:
        verts += [(px - 20.0, seat - splay_dip, pz + dz) for dz in (0.0, 2.0)]
    return verts, pelvis


def turned_hips_pose(degrees, pelvis=(0.0, 65.0, -10.0)):
    """chair_pose with the hips turned *degrees* about Y away from the root (a perched pose's
    hips are turned 50 degrees), and the hip joints (the thighs' origins) turned with them."""
    verts, pelvis = chair_pose(pelvis)
    px, py, pz = pelvis
    joints = [(px + 10.0, py - 8.0, pz), (px - 10.0, py - 8.0, pz)]  # left, right: facing +Z, left is +X
    verts = _turn_and_move(verts, pelvis, degrees, pelvis)
    left, right = _turn_and_move(joints, pelvis, degrees, pelvis)
    return verts, pelvis, left, right


class BodyFrameTests(unittest.TestCase):
    """The seat is sat on with the hips, which a pose can turn away from the root node."""

    def test_body_yaw_from_the_hip_joints(self):
        self.assertAlmostEqual(body_yaw((10.0, 0.0, 0.0), (-10.0, 0.0, 0.0)), 0.0)
        self.assertAlmostEqual(body_yaw((0.0, 0.0, -10.0), (0.0, 0.0, 10.0)), 90.0)  # facing +X
        _, _, left, right = turned_hips_pose(-52.0)
        self.assertAlmostEqual(body_yaw(left, right), -52.0)
        self.assertIsNone(body_yaw((1.0, 0.0, 1.0), (1.0, 5.0, 1.0)))

    def test_thighs_in_front_are_not_buttocks(self):
        # A perched pose: the thighs slope down, so skin 8 cm in front of the
        # pelvis is lower than the buttocks under it.
        verts = buttocks((0.0, 0.0), 40.0) + [(dx, 35.0, 8.0) for dx in (-4.0, 0.0, 4.0)]
        self.assertAlmostEqual(pelvis_clearance(verts, (0.0, 52.0, 0.0)), 17.0)
        self.assertAlmostEqual(pelvis_clearance(verts, (0.0, 52.0, 0.0), forward=(0.0, 1.0)), 12.0)
        surface = find_seat_surface(chair(seat=40.0))
        self.assertAlmostEqual(rest_height(verts, (0.0, 52.0, 0.0), surface, forward=(0.0, 1.0)), 52.0)
        fit = fit_check(verts, (0.0, 52.0, 0.0), surface, forward=(0.0, 1.0))
        self.assertAlmostEqual(fit.pelvis_gap, 0.0)

    def test_thighs_over_the_cushion_crown_lift_the_pelvis(self):
        # dhu.37: the upper thighs' underside, 4-6 cm in front of the pelvis,
        # hangs 1.2 cm below the buttocks (a cushion that crowns in front of
        # the buttocks does the same). With the buttocks on the seat they sink
        # 1.2 cm in; the plan lifts the pelvis until they sink at most half the
        # limit, and the buttocks float that much, well inside max_gap.
        verts, pelvis = chair_pose()
        verts += [(dx, -1.2, dz) for dx in (-8.0, 8.0) for dz in (4.0, 6.0)]
        plan = plan_sit(find_seat_surface(chair(seat=45)), verts, pelvis)[0]
        self.assertTrue(plan.against_back)
        self.assertTrue(plan.fit.passed, plan.fit)
        self.assertAlmostEqual(plan.fit.penetration, 0.5, delta=1e-6)
        self.assertAlmostEqual(plan.fit.pelvis_gap, 0.7, delta=1e-6)
        self.assertAlmostEqual(plan.seat_point[1], 65.7, delta=0.6)

    def test_settling_never_floats_the_buttocks_past_max_gap(self):
        # Thighs 3.5 cm under the buttocks need more lift than max_gap allows:
        # the buttocks stay on the seat and the fit fails on penetration.
        verts, pelvis = chair_pose()
        verts += [(dx, -3.5, dz) for dx in (-8.0, 8.0) for dz in (4.0, 6.0)]
        plan = plan_sit(find_seat_surface(chair(seat=45)), verts, pelvis, turn=False)[0]
        self.assertFalse(plan.fit.penetration_ok)
        self.assertAlmostEqual(plan.fit.pelvis_gap, 0.0, delta=1e-6)

    def test_settle_lift(self):
        surface = find_seat_surface(chair(seat=45))
        self.assertEqual(settle_lift([(0.0, 46.0, 0.0)], surface), 0.0)  # nothing in the seat
        self.assertAlmostEqual(settle_lift([(0.0, 43.8, 0.0)], surface), 0.7)  # 1.2 in, to 0.5
        # 2.2 in: half the limit needs 1.7, inside max_gap 2
        self.assertAlmostEqual(settle_lift([(0.0, 42.8, 0.0)], surface), 1.7)
        # 2.8 in: half the limit needs 2.3, past max_gap; just under the limit (1.0) needs 1.8+
        self.assertAlmostEqual(settle_lift([(0.0, 42.2, 0.0)], surface), 1.81, delta=0.01)
        self.assertEqual(settle_lift([(0.0, 41.5, 0.0)], surface), 0.0)  # 3.5 in: can't clear
        # Vertices deeper than the seat's depth are under it (tucked legs) and never count.
        tucked = (0.0, 45.0 - surface.penetration_depth - 5.0, 0.0)
        self.assertAlmostEqual(settle_lift([(0.0, 43.8, 0.0), tucked], surface), 0.7)

    def test_turned_hips_are_planned_square_to_the_seat(self):
        surface = find_seat_surface(boxy_sofa())
        verts, pelvis, left, right = turned_hips_pose(-52.0)
        plan = plan_sit(surface, verts, pelvis, figure_yaw=body_yaw(left, right))[0]
        self.assertAlmostEqual(plan.yaw_degrees, 0.0, delta=1e-6)
        self.assertTrue(plan.against_back)
        self.assertTrue(plan.fit.passed, plan.fit)

    def test_sit_on_turns_the_root_by_what_squares_the_hips(self):
        import dazpy.seat as seat_mod
        scene = _FakeScene()
        verts, pelvis, left, right = turned_hips_pose(-52.0)
        scene.figure, scene.pelvis = verts, pelvis
        scene.bones = {"l_thigh": left, "r_thigh": right}
        original = seat_mod.prop_vertices, seat_mod.worn_lowest_point, seat_mod._seat_bones
        seat_mod.prop_vertices = lambda _scene, _prop: boxy_sofa()
        seat_mod.worn_lowest_point = lambda _scene, _figure: None
        seat_mod._seat_bones = lambda _scene, _figure: ("pelvis", ("l_thigh", "r_thigh"))
        try:
            result = sit_on(scene, "G9", "Sofa")
        finally:
            seat_mod.prop_vertices, seat_mod.worn_lowest_point, seat_mod._seat_bones = original
        self.assertAlmostEqual(result.yaw_degrees, 0.0, delta=1e-6)  # the hips face out of the sofa
        self.assertAlmostEqual(result.root_yaw, 52.0, delta=1e-6)  # the root turns the other way
        self.assertAlmostEqual(scene.skeleton.local_euler[1], 52.0, delta=1e-6)
        self.assertEqual(result.to_dict()["root_yaw"], result.root_yaw)


class ObstacleTests(unittest.TestCase):
    """dhu.36: the rest of the prop (arm rests, the backrest) counts in the fit."""

    def setUp(self):
        self.surface = find_seat_surface(boxy_sofa())

    def test_arm_rests_are_obstacles_solid_to_the_floor(self):
        self.assertEqual(self.surface.obstacle_span(104.0, 0.0), (0.0, 65.0))
        self.assertIsNone(self.surface.obstacle_span(0.0, 0.0))  # the seat
        self.assertIsNone(self.surface.obstacle_span(0.0, 80.0))  # nothing there
        self.assertGreater(self.surface.to_dict()["obstacle_cells"], 0)

    def test_cells_next_to_the_seat_do_not_count(self):
        # Skin against the inside of an arm or the front of the backrest is not inside it.
        i_max = max(i for i, _ in self.surface.heights)
        self.assertIsNone(self.surface.obstacle_span((i_max + 1.5) * self.surface.cell, 0.0))

    def test_legs_through_the_arm_fail(self):
        verts, pelvis = chair_pose((0.0, 65.0, 0.0))
        sideways = [(60.0 + z, y, -x) for x, y, z in verts]  # facing +X, pelvis at x=60
        fit = fit_check(sideways, (60.0, 65.0, 0.0), self.surface)
        self.assertGreater(fit.obstacle_vertices, fit.max_obstacle_vertices)
        self.assertFalse(fit.obstacle_ok)
        self.assertFalse(fit.passed)
        self.assertEqual(fit.to_dict()["obstacle_vertices"], fit.obstacle_vertices)

    def test_sitting_out_of_the_sofa_clears_the_arms(self):
        verts, pelvis = chair_pose((0.0, 65.0, -10.0))
        fit = fit_check(verts, pelvis, self.surface)
        self.assertEqual(fit.obstacle_vertices, 0)
        self.assertTrue(fit.passed)

    def test_open_arm_rail_is_only_as_deep_as_the_rail(self):
        rail = sofa() + grid(90, 110, -30, 30, 61, step=4)  # a 4 cm rail, open below
        surface = find_seat_surface(rail)
        self.assertEqual(surface.obstacle_span(104.0, 0.0), (61.0, 65.0))

    def test_sideways_plans_with_legs_through_the_arms_rank_last(self):
        verts, pelvis = long_legged_pose()
        plans = plan_sit(self.surface, verts, pelvis)
        self.assertTrue(plans[0].against_back)
        self.assertTrue(plans[0].fit.passed)
        self.assertTrue(all(not p.fit.obstacle_ok for p in plans[1:]))

    def test_a_thigh_in_the_cushion_beats_legs_through_an_arm(self):
        # Live 2026-12-05: a splayed thigh 3 cm into the cushion failed the right
        # facing, and the sideways ones, legs through the arms, won.
        verts, pelvis = long_legged_pose(splay_dip=3.0)
        plans = plan_sit(self.surface, verts, pelvis)
        self.assertFalse(any(p.fit.passed for p in plans))
        self.assertTrue(plans[0].against_back)
        self.assertTrue(plans[0].fit.obstacle_ok)


class SeatSpotTests(unittest.TestCase):
    def test_real_sofa_shape_finds_the_cushions_not_the_arms_or_back_top(self):
        surface = find_seat_surface(deep_back_sofa())
        self.assertAlmostEqual(surface.height, 47.0, delta=1.0)
        bx, bz = surface.back_direction
        self.assertAlmostEqual(bx, 1.0, delta=0.1)
        seats = surface.seats((-1.0, 0.0))  # facing away from the back
        self.assertEqual(len(seats), 3)
        for seat, z in zip(seats, (61.0, 0.0, -61.0)):  # the arm lips do not widen the end seats
            self.assertAlmostEqual(seat.center[1], z, delta=5.0)


    def test_back_direction_ignores_arms_close_beside_the_seat(self):
        # Arms 2-7 cm clear of the end cushions, at every phase of the 4 cm
        # cell grid: mirrored arms count both or neither, never one (dhu.29).
        for arm_inner in (92.0, 93.0, 94.0, 95.0, 96.0, 97.0):
            for shift in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
                with self.subTest(arm_inner=arm_inner, shift=shift):
                    back = find_seat_surface(deep_back_sofa(arm_inner, shift)).back_direction
                    angle = math.degrees(math.atan2(back[1], back[0]))
                    self.assertLess(abs(angle), 5.0)

    def test_turned_sofa_back_direction_and_seats(self):
        # The sofa turned about Y, as DAZ Studio turns a node: on a world-axis
        # grid the back direction was 5-40 degrees off (dhu.33).
        upright = find_seat_surface(deep_back_sofa())
        for yaw in (10.0, 30.0, 45.0, 60.0, 90.0, -135.0):
            with self.subTest(yaw=yaw):
                c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
                turned = [(x * c + z * s, y, -x * s + z * c) for x, y, z in deep_back_sofa()]
                surface = find_seat_surface(turned, yaw=yaw)
                self.assertEqual(surface.yaw, yaw)
                bx, bz = surface.back_direction
                self.assertAlmostEqual(bx, c, delta=0.03)  # the sofa's +X, turned
                self.assertAlmostEqual(bz, -s, delta=0.03)
                self.assertAlmostEqual(surface.height, 47.0, delta=1.0)
                seats = surface.seats((-c, s))  # facing away from the back
                self.assertEqual(len(seats), 3)
                for seat, z in zip(seats, (61.0, 0.0, -61.0)):
                    self.assertAlmostEqual(surface.to_frame(*seat.center)[1], z, delta=5.0)  # along the sofa
                    self.assertIsNotNone(surface.height_at(*seat.center))
                self.assertAlmostEqual(surface.rear_edge((c, -s)), upright.rear_edge((1.0, 0.0)), delta=4.0)

    def test_sit_on_reads_the_seat_in_the_turned_prop_frame(self):
        yaw = 30.0
        c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        turned = [(x * c + z * s, y, -x * s + z * c) for x, y, z in deep_back_sofa()]
        result = SitOnTests().sit(turned, _FakeScene(prop_yaw=yaw))
        self.assertTrue(result.plan.against_back)
        self.assertAlmostEqual(result.yaw_degrees, yaw - 90.0)  # facing the sofa's -X, turned
        self.assertEqual(result.plan.seat_count, 3)

    def test_world_yaw(self):
        from dazpy.seat import _world_yaw

        def quat(axis, degrees):
            h = math.radians(degrees) / 2.0
            q = {"x": 0.0, "y": 0.0, "z": 0.0, "w": math.cos(h)}
            q[axis] = math.sin(h)
            return q

        def mul(a, b):  # Hamilton product: b's rotation, then a's
            return {"w": a["w"] * b["w"] - a["x"] * b["x"] - a["y"] * b["y"] - a["z"] * b["z"],
                    "x": a["w"] * b["x"] + a["x"] * b["w"] + a["y"] * b["z"] - a["z"] * b["y"],
                    "y": a["w"] * b["y"] - a["x"] * b["z"] + a["y"] * b["w"] + a["z"] * b["x"],
                    "z": a["w"] * b["z"] + a["x"] * b["y"] - a["y"] * b["x"] + a["z"] * b["w"]}

        class Node:  # holds the rotation as Studio reports it: conjugated
            def __init__(self, rotation, local_euler=(0.0, 0.0, 0.0)):
                self.local_euler = local_euler
                self.rotation = None if rotation is None else {
                    "x": -rotation["x"], "y": -rotation["y"], "z": -rotation["z"], "w": rotation["w"]}

        # what Studio 6.26 returned for a node rotated X 20, Y 40
        studio = {"w": 0.92541659780642, "x": -0.163175900866952, "y": -0.336824042811348, "z": 0.0593911615046344}
        tilted = Node(None)
        tilted.rotation = studio
        self.assertAlmostEqual(_world_yaw(tilted), 40.0, places=4)

        self.assertAlmostEqual(_world_yaw(Node(quat("y", 30.0))), 30.0)
        self.assertAlmostEqual(_world_yaw(Node(quat("y", -135.0))), -135.0)
        # turned 40 about Y, then tipped 20 about its own X: the yaw stays 40
        self.assertAlmostEqual(_world_yaw(Node(mul(quat("y", 40.0), quat("x", 20.0)))), 40.0)
        # +Z straight up: the yaw comes from +X
        self.assertAlmostEqual(_world_yaw(Node(mul(quat("y", 25.0), quat("x", -90.0)))), 25.0)
        # no world rotation to read: the local Y control
        self.assertAlmostEqual(_world_yaw(Node(None, (0.0, 15.0, 0.0))), 15.0)

    def test_sit_on_uses_the_props_world_yaw(self):
        # The sofa unturned under a group turned 30 degrees: its local Y
        # rotation is 0, its world yaw 30 (dhu.34).
        yaw = 30.0
        c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        turned = [(x * c + z * s, y, -x * s + z * c) for x, y, z in deep_back_sofa()]
        scene = _FakeScene(prop_yaw=0.0, prop_world_yaw=yaw)
        result = SitOnTests().sit(turned, scene)
        self.assertAlmostEqual(result.surface.yaw, yaw)
        self.assertTrue(result.plan.against_back)
        self.assertAlmostEqual(result.yaw_degrees, yaw - 90.0)
        self.assertEqual(result.plan.seat_count, 3)

    def test_cushion_seams_split_the_seats(self):
        surface = find_seat_surface(cushion_sofa(3))
        seats = surface.seats((0.0, 1.0))  # facing +Z, away from the back
        self.assertEqual(len(seats), 3)
        # the figure's left is +X: seat 0 is the +X cushion
        self.assertEqual([s.index for s in seats], [0, 1, 2])
        for seat, x in zip(seats, (60.0, 0.0, -60.0)):
            self.assertAlmostEqual(seat.center[0], x, delta=4.0)
            self.assertAlmostEqual(seat.width, 60.0, delta=8.0)

    def test_two_cushions_are_two_seats_not_one_on_the_seam(self):
        seats = find_seat_surface(cushion_sofa(2)).seats((0.0, 1.0))
        self.assertEqual(len(seats), 2)
        self.assertAlmostEqual(abs(seats[0].center[0]), 30.0, delta=4.0)

    def test_seamless_bench_splits_by_width(self):
        surface = find_seat_surface(sofa())  # 180 cm, one flat seat
        self.assertEqual(len(surface.seats((0.0, 1.0))), 3)
        bed_surface = find_seat_surface(bed())
        self.assertEqual(len(bed_surface.seats((1.0, 0.0))), 3)  # sat on from the side: along its length
        self.assertEqual(len(bed_surface.seats((0.0, 1.0))), 1)  # across its 90 cm width
        self.assertEqual(len(find_seat_surface(chair()).seats((0.0, 1.0))), 1)

    def test_plan_defaults_to_the_seat_nearest_the_middle(self):
        verts, pelvis = chair_pose()
        best = plan_sit(find_seat_surface(cushion_sofa(3)), verts, pelvis)[0]
        self.assertTrue(best.against_back)
        self.assertAlmostEqual(best.seat_point[0], 0.0, delta=4.0)
        self.assertEqual((best.seat_index, best.seat_count), (1, 3))
        # two cushions: on one of them, not the seam
        best = plan_sit(find_seat_surface(cushion_sofa(2)), verts, pelvis)[0]
        self.assertAlmostEqual(abs(best.seat_point[0]), 30.0, delta=4.0)
        self.assertTrue(best.fit.passed, best.fit)

    def test_plan_seat_index(self):
        verts, pelvis = chair_pose()
        surface = find_seat_surface(cushion_sofa(3))
        left = plan_sit(surface, verts, pelvis, seat=0)[0]
        self.assertAlmostEqual(left.seat_point[0], 60.0, delta=4.0)
        self.assertTrue(left.fit.passed, left.fit)
        right = plan_sit(surface, verts, pelvis, seat=-1)[0]
        self.assertAlmostEqual(right.seat_point[0], -60.0, delta=4.0)
        self.assertEqual(right.seat_index, 2)
        with self.assertRaisesRegex(ValueError, "seat 5"):
            plan_sit(surface, verts, pelvis, seat=5)
        with self.assertRaisesRegex(ValueError, "not both"):
            plan_sit(surface, verts, pelvis, seat=0, near=(0.0, 0.0))

    def test_plan_near_point(self):
        verts, pelvis = chair_pose()
        surface = find_seat_surface(cushion_sofa(3))
        plan = plan_sit(surface, verts, pelvis, near=(-70.0, 50.0))[0]
        self.assertEqual(plan.seat_index, 2)
        self.assertAlmostEqual(plan.seat_point[0], -70.0, delta=1.0)  # inside that cushion: right there
        # near the seam: pulled into the nearer cushion, hips clear of the seam
        plan = plan_sit(surface, verts, pelvis, near=(-31.0, 0.0))[0]
        self.assertEqual(plan.seat_index, 2)
        self.assertLessEqual(plan.seat_point[0], -31.0 - 10.0)

    def test_plan_near_point_on_a_bed_side(self):
        verts, pelvis = chair_pose()
        best = plan_sit(find_seat_surface(bed()), verts, pelvis, near=(-60.0, 50.0))[0]
        self.assertAlmostEqual((best.yaw_degrees + 180.0) % 360.0 - 180.0, -90.0)  # off the -X side, towards it
        self.assertAlmostEqual(best.seat_point[2], 50.0, delta=1.0)
        self.assertTrue(best.fit.passed, best.fit)

    def test_deep_sofa_sits_forward_with_the_knees_over_the_edge(self):
        # 60 cm deep: back against the backrest, the 42 cm thighs end inside the
        # cushion and the calves go through it, so the pelvis comes forward.
        verts, pelvis = chair_pose()
        best = plan_sit(find_seat_surface(cushion_sofa(3, depth=60.0)), verts, pelvis)[0]
        self.assertTrue(best.against_back)  # still faces away from the backrest
        self.assertTrue(best.fit.passed, best.fit)
        self.assertAlmostEqual(best.seat_point[2], 30.0 - 42.0, delta=2.5)  # knees at the front edge

    def test_stray_cells_behind_the_seat_do_not_move_the_rear_edge(self):
        verts = chair(seat=45) + grid(-4, 4, -40, -36, 44)  # a scrap of low geometry behind the backrest
        surface = find_seat_surface(verts)
        self.assertAlmostEqual(surface.rear_edge(), surface.center[2] + 22.0, delta=3.0)  # back edge at z = -22

    def test_sit_on_passes_the_seat_through(self):
        scene = _FakeScene()
        result = SitOnTests().sit(cushion_sofa(3), scene, seat=2)
        self.assertAlmostEqual(result.seat_point[0], -60.0, delta=4.0)
        self.assertEqual(result.to_dict()["seat"], {"index": 2, "count": 3})


class ThicknessTests(unittest.TestCase):
    def test_measured_thickness(self):
        self.assertAlmostEqual(find_seat_surface(bed()).thickness, 20.0, delta=0.5)
        self.assertAlmostEqual(find_seat_surface(chair()).thickness, 4.0, delta=0.5)
        stool = grid(-15, 15, -15, 15, 70) + post(-14, -14, 0, 70)
        self.assertIsNone(find_seat_surface(stool).thickness)  # a single sheet
        self.assertIn("thickness", find_seat_surface(bed()).to_dict())

    def test_shin_in_a_thick_mattress_is_caught(self):
        surface = find_seat_surface(bed())
        verts = buttocks((0.0, 0.0), 55.5) + [(0.0, 55.0 - 16.0, 20.0)]  # 16 cm into the 20 cm mattress
        fit = fit_check(verts, (0.0, 66.0, 0.0), surface)
        self.assertAlmostEqual(fit.penetration, 16.0, delta=1e-6)
        self.assertFalse(fit.passed)

    def test_legs_under_a_thin_seat_are_not_penetration(self):
        surface = find_seat_surface(chair(seat=45))
        verts = buttocks((0.0, 0.0), 45.5) + [(0.0, 45.0 - 8.0, 5.0)]  # under the 4 cm seat pan
        self.assertTrue(fit_check(verts, (0.0, 55.0, 0.0), surface).passed)
        # an explicit depth still wins
        self.assertFalse(fit_check(verts, (0.0, 55.0, 0.0), surface, depth=12.0).passed)


class _DrapeClient:
    """Answers the drape scan, records every other script."""

    def __init__(self, scan):
        self.scan = scan
        self.scripts = []

    def execute(self, script):
        from types import SimpleNamespace
        self.scripts.append(script)
        if "y_keys" in script:  # the scan
            return SimpleNamespace(value=dict(self.scan) if self.scan is not None else None)
        return SimpleNamespace(value=True)


class _DrapeScene:
    def __init__(self, own=(), others=(), y=-14.0, y_keys=((0, -14.0),), fail=False):
        from dazpy._node import NodeIdentifier
        self._client = _DrapeClient({"own": list(own), "others": list(others), "y": y,
                                     "y_keys": [list(k) for k in y_keys]})
        self.identifier = NodeIdentifier("Alice", "label")
        self.settings = {"Frames To Simulate": "Current Frame", "Simulation Range": [1, 30],
                         "Start Bones From Memorized Pose": True, "Subframes": 8}
        self.events = []
        self.fail = fail
        self.frame_set = None

    def resolve_node(self, ref):
        from types import SimpleNamespace
        return SimpleNamespace(_identifier=self.identifier)

    def get_dforce_settings(self):
        return dict(self.settings)

    def set_dforce_settings(self, settings):
        self.events.append(("settings", dict(settings)))
        self.settings.update(settings)
        return dict(self.settings)

    def run_dforce_simulation(self, **kwargs):
        self.events.append(("simulate", kwargs))
        if self.fail:
            from dazpy.exceptions import ScriptRuntimeError
            raise ScriptRuntimeError("dForce simulation failed: boom")

    def set_frame(self, frame):
        self.frame_set = frame


def _item(label, id_, frozen=False):
    return {"id": id_, "label": label, "frozen": frozen}


class DrapeSeatedTests(unittest.TestCase):
    def drape(self, scene, **kwargs):
        from dazpy.seat import drape_seated
        return drape_seated(scene, "Alice", **kwargs)

    def scripts(self, scene, marker):
        return [s for s in scene._client.scripts if marker in s]

    def test_lifts_simulates_the_range_and_puts_everything_back(self):
        scene = _DrapeScene(own=[_item("Skirt", 11)], others=[_item("Pants", 21), _item("Baked", 22, frozen=True)])
        result = self.drape(scene, lift=25.0, frames=30)
        self.assertEqual(result.items, ["Skirt"])
        self.assertEqual(result.held, ["Pants"])  # already frozen items are left alone
        self.assertEqual(result.frame, 30)
        self.assertEqual(scene.frame_set, 30)
        sim = [e for e in scene.events if e[0] == "simulate"]
        self.assertEqual(sim[0][1]["memorized_pose"], False)
        self.assertEqual(sim[0][1]["frames"], (0, 30))
        keys = self.scripts(scene, "y.setValue(0 * st")[0]
        self.assertIn("y.setValue(0 * st, 11.0)", keys)  # -14 + 25
        self.assertIn("y.setValue(30 * st, -14.0)", keys)
        self.assertIn("y.deleteAllKeys()", keys)  # the static key goes, so it cannot bend the lift
        unkey = self.scripts(scene, "keys.length")[0]
        self.assertIn("keys = [[0.0, -14.0]]", unkey)  # and comes back
        freeze, release = self.scripts(scene, "Freeze Simulation")[1:]  # [0] is the scan
        self.assertIn("var ids = [21]", freeze)
        self.assertIn("p.setValue(true)", freeze)
        self.assertIn("var ids = [21]", release)
        self.assertIn("p.setValue(false)", release)
        # Only the three settings it changed are put back, to their old values.
        self.assertEqual(scene.events[-1], ("settings", {"Frames To Simulate": "Current Frame",
                                                         "Simulation Range": [1, 30],
                                                         "Start Bones From Memorized Pose": True}))
        self.assertTrue(result.to_dict()["simulated"])
        self.assertIsNone(result.warning())

    def test_order_is_freeze_key_simulate_unkey_release(self):
        scene = _DrapeScene(own=[_item("Skirt", 11)], others=[_item("Pants", 21)])
        self.drape(scene)
        order = [("freeze" if "p.setValue(true)" in s else "release" if "p.setValue(false)" in s
                  else "key" if "y.setValue(0 * st" in s else "unkey" if "keys.length" in s else "scan")
                 for s in scene._client.scripts]
        self.assertEqual(order, ["scan", "freeze", "key", "unkey", "release"])

    def test_nothing_to_drape_changes_nothing(self):
        scene = _DrapeScene(own=[_item("Skirt", 11, frozen=True)], others=[_item("Pants", 21)])
        result = self.drape(scene)
        self.assertEqual(result.items, [])
        self.assertEqual(result.skipped, ["Skirt"])
        self.assertIsNone(result.frame)
        self.assertEqual(scene.events, [])
        self.assertEqual(len(scene._client.scripts), 1)  # the scan only
        self.assertIsNone(scene.frame_set)
        self.assertIn("frozen", result.warning())

    def test_animated_figure_is_refused_before_anything_changes(self):
        scene = _DrapeScene(own=[_item("Skirt", 11)], y_keys=((0, -14.0), (160, -10.0)))
        with self.assertRaises(ValueError):
            self.drape(scene)
        self.assertEqual(scene.events, [])
        self.assertEqual(len(scene._client.scripts), 1)

    def test_one_static_key_is_not_animation(self):
        scene = _DrapeScene(own=[_item("Skirt", 11)], y_keys=((4800, -14.0),))
        self.assertEqual(self.drape(scene).items, ["Skirt"])
        self.assertIn("keys = [[4800.0, -14.0]]", self.scripts(scene, "keys.length")[0])

    def test_failed_simulation_still_restores(self):
        from dazpy.exceptions import ScriptRuntimeError
        scene = _DrapeScene(own=[_item("Skirt", 11)], others=[_item("Pants", 21)], fail=True)
        with self.assertRaises(ScriptRuntimeError):
            self.drape(scene)
        self.assertTrue(self.scripts(scene, "keys.length"))
        self.assertTrue(self.scripts(scene, "p.setValue(false)"))
        self.assertEqual(scene.events[-1][0], "settings")
        self.assertIsNone(scene.frame_set)

    def test_bad_arguments(self):
        for kwargs in ({"lift": 0}, {"lift": -3.0}, {"lift": float("nan")}, {"lift": True},
                       {"frames": 0}, {"frames": 2.5}, {"frames": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.drape(_DrapeScene(own=[_item("Skirt", 11)]), **kwargs)


class SitOnDrapeTests(unittest.TestCase):
    def sit(self, scene, scan, drape_result=None, **kwargs):
        import dazpy.seat as seat_mod
        from dazpy.seat import DrapeResult
        calls = []

        def drape_seated(_scene, figure, *, lift, frames):
            calls.append((scene.recipes[:], lift, frames))
            return drape_result or DrapeResult(figure=figure, items=["Skirt"], frame=frames,
                                               lift=lift, frames=frames)

        original = seat_mod.drape_seated, seat_mod._drape_scan
        seat_mod.drape_seated = drape_seated
        seat_mod._drape_scan = lambda _scene, _figure: scan
        try:
            return SitOnTests().sit(chair(seat=45), scene, **kwargs), calls
        finally:
            seat_mod.drape_seated, seat_mod._drape_scan = original

    def test_drape_runs_after_seating_and_checks_the_clothing(self):
        scene = _FakeScene()
        result, calls = self.sit(scene, {"own": [_item("Skirt", 11)], "y_keys": [[0, 0.0]]},
                                 clothes={"Skirt": []}, drape_dforce=True, drape_lift=20.0, drape_frames=24)
        self.assertEqual(len(calls), 1)
        recipes_then, lift, frames = calls[0]
        self.assertEqual(len(recipes_then), 1)  # the sit recipe was applied first
        self.assertEqual((lift, frames), (20.0, 24))
        self.assertEqual(scene.worn_reads, 1)  # drape implies include_clothing
        self.assertTrue(result.fit.clothing_checked)
        self.assertEqual(result.drape.items, ["Skirt"])
        self.assertEqual(result.to_dict()["drape"]["frame"], 24)

    def test_no_drape_by_default(self):
        scene = _FakeScene()
        result, calls = self.sit(scene, None)
        self.assertEqual(calls, [])
        self.assertIsNone(result.drape)
        self.assertIsNone(result.to_dict()["drape"])

    def test_nothing_to_drape_is_a_warning(self):
        from dazpy.seat import DrapeResult
        scene = _FakeScene()
        result, _ = self.sit(scene, {"own": [], "y_keys": []}, drape_result=DrapeResult(figure="G9", items=[]),
                             drape_dforce=True)
        self.assertTrue(any("drape_dforce" in w for w in result.warnings))
        self.assertTrue(result.passed)

    def test_animated_figure_is_refused_before_it_moves(self):
        scene = _FakeScene()
        with self.assertRaises(ValueError):
            self.sit(scene, {"own": [_item("Skirt", 11)], "y_keys": [[0, 0.0], [10, 1.0], [20, 2.0]]},
                     drape_dforce=True)
        self.assertEqual(scene.recipes, [])
        self.assertEqual(scene.skeleton.rotations, [])

    def test_bad_drape_arguments_are_refused_before_it_moves(self):
        scene = _FakeScene()
        with self.assertRaises(ValueError):
            self.sit(scene, {"own": [], "y_keys": []}, drape_dforce=True, drape_frames=0)
        self.assertEqual(scene.recipes, [])


if __name__ == "__main__":
    unittest.main()
