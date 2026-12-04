"""Seat surfaces from vertex heights, and a fit check for a seated figure.

A prop's bounding-box top is the backrest on most chairs, so it is no seat
height. Vertices alone (no faces or normals) still show a seat: a flat surface
puts many vertices in one thin height band spread over a wide footprint, while
a backrest, legs or arm rails fill each band with only a thin strip.

:func:`find_seat_surface` bins the vertex heights, measures how much floor area
each band covers, and takes the highest band whose area is close to the
largest one (a cushion top over the seat pan, a mattress over the bed frame).
The result is a height map of that surface, so a domed cushion has a height
under the pelvis rather than one flat number.

:func:`fit_check` measures a seated figure against that surface: the gap
between the lowest skin under the pelvis and the surface, and how deep any
figure vertex sinks into it.

:func:`plan_sit` works out, offline, which way a figure in a sitting pose
should face and where its pelvis goes. :func:`sit_on` does it all against a
live scene: reads the prop, plans, stages the figure with
:func:`~dazpy.build_sit_recipe` and checks the fit.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

Point = tuple[float, float, float]
Cell = tuple[int, int]

#: Height-band width for the histogram, in cm.
BIN_CM = 2.0
#: Floor-plan cell size for area and the height map, in cm.
CELL_CM = 4.0
#: Bands lower than this above the prop's bottom are never a seat (crossbars, feet, bed slats on the floor).
MIN_SEAT_HEIGHT_CM = 15.0
#: Least floor area a seat covers (about 25 cm x 25 cm), in cm2.
MIN_SEAT_AREA_CM2 = 600.0
#: A band counts as a candidate when its area is at least this share of the widest band.
AREA_SHARE = 0.5
#: A surface is everything within this many cm of the chosen band.
SURFACE_SLAB_CM = 8.0

#: fit_check limits, in cm.
MAX_PELVIS_GAP_CM = 2.0
MAX_PENETRATION_CM = 1.0
#: Figure vertices this far below the surface are under the seat (tucked lower legs), not in it.
PENETRATION_DEPTH_CM = 12.0
#: Radius around the pelvis bone, in the floor plane, that counts as the buttocks.
PELVIS_RADIUS_CM = 12.0


@dataclass(frozen=True)
class SeatSurface:
    """A support surface found in a prop's vertices.

    Attributes:
        height: Surface height (y) at :attr:`center`, in world cm.
        center: Middle of the surface's floor area, with ``y = height``.
        heights: Height map: top vertex height per floor-plan cell
            (``(floor(x / cell), floor(z / cell))``).
        cell: Cell size of :attr:`heights`, in cm.
        area: Floor area the surface covers, in cm2.
        band: The histogram band ``(low, high)`` that picked the surface.
        prop_bottom: Lowest prop vertex height.
        prop_top: Highest prop vertex height (the backrest on most chairs).
        back_direction: Unit ``(x, z)`` direction from :attr:`center` toward
            whatever rises above the surface (the backrest), or ``None`` when
            nothing does (a stool, a bed without a headboard). A figure sitting
            down faces the other way.
    """

    height: float
    center: Point
    heights: dict[Cell, float] = field(repr=False)
    cell: float = CELL_CM
    area: float = 0.0
    band: tuple[float, float] = (0.0, 0.0)
    prop_bottom: float = 0.0
    prop_top: float = 0.0
    back_direction: tuple[float, float] | None = None

    def height_at(self, x: float, z: float) -> float | None:
        """Surface height above floor point ``(x, z)``, or ``None`` off the surface."""
        return self.heights.get(_cell_of(x, z, self.cell))

    def is_interior(self, x: float, z: float) -> bool:
        """Whether ``(x, z)`` is over the surface and so are its four neighbouring cells.

        An edge cell's height is the top of the rim, while its floor area also
        holds whatever hangs just past the edge (calves below the front of a
        chair), so penetration is measured over interior cells only.
        """
        i, k = _cell_of(x, z, self.cell)
        return all(c in self.heights for c in ((i, k), (i - 1, k), (i + 1, k), (i, k - 1), (i, k + 1)))

    def rear_edge(self, direction: tuple[float, float] | None = None, lateral: float = 15.0) -> float | None:
        """How far the surface reaches from :attr:`center` toward *direction*, in cm.

        Measured along the centre line: only cells within *lateral* cm of it
        sideways count, so a strip of mattress beside the pillows does not set
        the rear edge. *direction* defaults to :attr:`back_direction`.
        """
        direction = direction or self.back_direction
        if direction is None:
            return None
        dx, dz = direction
        cx, _, cz = self.center
        reach = None
        for i, k in self.heights:
            ox, oz = (i + 0.5) * self.cell - cx, (k + 0.5) * self.cell - cz
            if abs(ox * dz - oz * dx) <= lateral:
                along = ox * dx + oz * dz + self.cell / 2 * (abs(dx) + abs(dz))
                reach = along if reach is None else max(reach, along)
        return reach

    def seat_point(self, pelvis_clearance: float = 0.0, rear_reach: float | None = None) -> Point:
        """Where the pelvis bone goes.

        Args:
            pelvis_clearance: Height of the pelvis bone above the lowest skin
                beneath it, from :func:`pelvis_clearance`.
            rear_reach: How far the buttocks reach behind the pelvis bone,
                from :func:`rear_reach`. With a :attr:`back_direction`, the
                pelvis then sits back against the backrest (never past the
                middle of the surface); otherwise at :attr:`center`.
        """
        x, _, z = self.center
        rear = self.rear_edge()
        if rear is not None and rear_reach is not None and self.back_direction is not None:
            t = max(0.0, rear - rear_reach)
            x += self.back_direction[0] * t
            z += self.back_direction[1] * t
        height = _height_near(self.heights, x, z, self.cell)
        return (x, height + pelvis_clearance, z)

    def to_dict(self) -> dict:
        return {
            "height": self.height,
            "center": list(self.center),
            "area": self.area,
            "band": list(self.band),
            "prop_bottom": self.prop_bottom,
            "prop_top": self.prop_top,
            "back_direction": list(self.back_direction) if self.back_direction else None,
            "cells": len(self.heights),
            "cell": self.cell,
        }


@dataclass(frozen=True)
class FitCheck:
    """How well a seated figure rests on a :class:`SeatSurface`.

    Attributes:
        pelvis_gap: Lowest skin under the pelvis minus the surface under it,
            in cm: positive floats above the seat, negative sinks into it.
            ``None`` when no figure vertex lies over the surface near the pelvis.
        penetration: Deepest figure vertex below the surface over it, in cm
            (0 when nothing sinks in). Only interior cells count (see
            :meth:`SeatSurface.is_interior`), and vertices more than
            :data:`PENETRATION_DEPTH_CM` below are under the seat.
        penetrating_vertices: How many vertices sink in more than the limit.
        max_gap: The ``pelvis_gap`` limit used.
        max_penetration: The ``penetration`` limit used.
    """

    pelvis_gap: float | None
    penetration: float
    penetrating_vertices: int
    max_gap: float = MAX_PELVIS_GAP_CM
    max_penetration: float = MAX_PENETRATION_CM

    @property
    def gap_ok(self) -> bool:
        return self.pelvis_gap is not None and self.pelvis_gap <= self.max_gap

    @property
    def penetration_ok(self) -> bool:
        return self.penetration < self.max_penetration

    @property
    def passed(self) -> bool:
        return self.gap_ok and self.penetration_ok

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "pelvis_gap": self.pelvis_gap,
            "penetration": self.penetration,
            "penetrating_vertices": self.penetrating_vertices,
            "max_gap": self.max_gap,
            "max_penetration": self.max_penetration,
        }


def _cell_of(x: float, z: float, cell: float) -> Cell:
    return (math.floor(x / cell), math.floor(z / cell))


def _in_footprint(p: Sequence[float], footprint: tuple[float, float, float, float] | None) -> bool:
    if footprint is None:
        return True
    min_x, min_z, max_x, max_z = footprint
    return min_x <= p[0] <= max_x and min_z <= p[2] <= max_z


def find_seat_surface(
    vertices: Iterable[Sequence[float]],
    *,
    footprint: tuple[float, float, float, float] | None = None,
    bin_size: float = BIN_CM,
    cell: float = CELL_CM,
    min_height: float = MIN_SEAT_HEIGHT_CM,
    min_area: float = MIN_SEAT_AREA_CM2,
    area_share: float = AREA_SHARE,
) -> SeatSurface | None:
    """Find the surface a figure sits on in a prop's world-space vertices.

    Args:
        vertices: Prop vertex positions ``(x, y, z)`` in world cm, y up.
        footprint: Optional ``(min_x, min_z, max_x, max_z)``: only vertices
            above this floor rectangle count (one seat of several props
            merged in one node, say).
        bin_size: Height-band width, in cm.
        cell: Floor-plan cell size, in cm.
        min_height: Bands lower than this above the prop's bottom are skipped.
        min_area: Least floor area of a seat, in cm2.
        area_share: A band is a candidate when its area is at least this share
            of the widest band above *min_height*; the highest candidate wins.

    Returns:
        The :class:`SeatSurface`, or ``None`` when no band is wide enough
        (no vertices, a pole, a wall).
    """
    points = [(float(p[0]), float(p[1]), float(p[2])) for p in vertices if _in_footprint(p, footprint)]
    if not points:
        return None
    bottom = min(p[1] for p in points)
    top = max(p[1] for p in points)

    # Floor-plan cells each height band touches; area = cells x cell^2.
    bands: dict[int, set[Cell]] = {}
    for x, y, z in points:
        bands.setdefault(math.floor((y - bottom) / bin_size), set()).add(_cell_of(x, z, cell))
    first = math.floor(min_height / bin_size)
    cell_area = cell * cell
    areas = {b: len(cells) * cell_area for b, cells in bands.items() if b >= first}
    if not areas:
        return None
    widest = max(areas.values())
    if widest < min_area:
        return None
    floor_area = max(min_area, area_share * widest)
    chosen = max(b for b, a in areas.items() if a >= floor_area)
    band_low = bottom + chosen * bin_size
    band_high = band_low + bin_size

    # The surface: every cell inside the outline of the wide bands at and just
    # below the chosen one (on a domed cushion the highest wide band is a ring
    # inside the rim), at its top vertex up to a slab above the band. Cells
    # with vertices rising past the slab are the backrest or arm sides.
    slab_low = band_low - SURFACE_SLAB_CM
    outline = [c for b, a in areas.items()
               if a >= floor_area and b <= chosen and bottom + b * bin_size >= slab_low
               for c in bands[b]]
    i_lo, i_hi = min(c[0] for c in outline), max(c[0] for c in outline)
    k_lo, k_hi = min(c[1] for c in outline), max(c[1] for c in outline)
    slab_high = band_high + SURFACE_SLAB_CM
    heights: dict[Cell, float] = {}
    rising: set[Cell] = set()
    tall: set[Cell] = set()  # one cell wider, to catch a backrest standing just behind the seat
    for x, y, z in points:
        if y < slab_low:
            continue
        c = _cell_of(x, z, cell)
        if not (i_lo - 1 <= c[0] <= i_hi + 1 and k_lo - 1 <= c[1] <= k_hi + 1):
            continue
        if y > slab_high + SURFACE_SLAB_CM:
            tall.add(c)
        if not (i_lo <= c[0] <= i_hi and k_lo <= c[1] <= k_hi):
            continue
        if y > slab_high:
            rising.add(c)
        elif y > heights.get(c, -math.inf):
            heights[c] = y
    for c in rising:
        heights.pop(c, None)
    if not heights:
        return None
    cx = sum((i + 0.5) * cell for i, _ in heights) / len(heights)
    cz = sum((k + 0.5) * cell for _, k in heights) / len(heights)
    height = _height_near(heights, cx, cz, cell)

    return SeatSurface(
        height=height,
        center=(cx, height, cz),
        heights=heights,
        cell=cell,
        area=len(heights) * cell_area,
        band=(band_low, band_high),
        prop_bottom=bottom,
        prop_top=top,
        back_direction=_back_direction(tall, cx, cz, cell),
    )


def _height_near(heights: dict[Cell, float], x: float, z: float, cell: float) -> float:
    """Height of the cell under ``(x, z)``, else of the nearest cell (a ring seat has a hole in the middle)."""
    here = heights.get(_cell_of(x, z, cell))
    if here is not None:
        return here
    nearest = min(heights, key=lambda c: ((c[0] + 0.5) * cell - x) ** 2 + ((c[1] + 0.5) * cell - z) ** 2)
    return heights[nearest]


def _back_direction(tall: set[Cell], cx: float, cz: float, cell: float) -> tuple[float, float] | None:
    """Direction from the seat centre toward the cells that rise well above it (the backrest).

    *tall* holds the floor cells, within the seat's outline grown by one cell,
    that have a vertex well above the surface. Cells, not vertices, are
    averaged: a low-poly backrest's vertices bunch at its corners and would
    pull the direction sideways.
    """
    if not tall:
        return None
    dx = sum((i + 0.5) * cell for i, _ in tall) / len(tall) - cx
    dz = sum((k + 0.5) * cell for _, k in tall) / len(tall) - cz
    length = math.hypot(dx, dz)
    if length < cell:
        return None  # rises all round (a tub) or straight up the middle
    return (dx / length, dz / length)


def pelvis_clearance(
    figure_vertices: Iterable[Sequence[float]],
    pelvis: Sequence[float],
    *,
    radius: float = PELVIS_RADIUS_CM,
) -> float | None:
    """Height of the pelvis bone above the lowest skin within *radius* of it in the floor plane.

    In a sitting pose that skin is the buttocks, so the pelvis goes this far
    above the seat surface. ``None`` when no vertex lies below the pelvis there.
    """
    px, py, pz = (float(v) for v in pelvis[:3])
    r2 = radius * radius
    lowest = min(
        (float(p[1]) for p in figure_vertices
         if (float(p[0]) - px) ** 2 + (float(p[2]) - pz) ** 2 <= r2 and float(p[1]) <= py),
        default=None,
    )
    return None if lowest is None else py - lowest


def rear_reach(
    figure_vertices: Iterable[Sequence[float]],
    pelvis: Sequence[float],
    back_direction: tuple[float, float],
    *,
    below: float = 30.0,
    above: float = 5.0,
) -> float:
    """How far the figure reaches behind its pelvis bone toward *back_direction*, in cm.

    Only vertices from *below* cm under the pelvis to *above* cm over it
    count: in a sitting pose that is the buttocks and lower back, which touch
    the backrest first. 0 when none reach behind the pelvis.
    """
    px, py, pz = (float(v) for v in pelvis[:3])
    dx, dz = back_direction
    return max(
        (((float(p[0]) - px) * dx + (float(p[2]) - pz) * dz) for p in figure_vertices
         if py - below <= float(p[1]) <= py + above),
        default=0.0,
    )


def snap_direction(
    direction: tuple[float, float], yaw_degrees: float = 0.0, tolerance: float = 20.0,
) -> tuple[float, float]:
    """Snap a floor direction to the nearest axis of a prop turned *yaw_degrees* about Y.

    Props are authored facing along an axis, so a backrest direction a few
    degrees off one (an uneven mesh) is that axis. Directions more than
    *tolerance* degrees from every axis are returned unchanged.
    """
    angle = math.degrees(math.atan2(direction[0], direction[1]))
    nearest = yaw_degrees + 90.0 * round((angle - yaw_degrees) / 90.0)
    if abs((angle - nearest + 180.0) % 360.0 - 180.0) > tolerance:
        return direction
    rad = math.radians(nearest)
    return (math.sin(rad), math.cos(rad))


def fit_check(
    figure_vertices: Iterable[Sequence[float]],
    pelvis: Sequence[float],
    surface: SeatSurface,
    *,
    max_gap: float = MAX_PELVIS_GAP_CM,
    max_penetration: float = MAX_PENETRATION_CM,
    pelvis_radius: float = PELVIS_RADIUS_CM,
    depth: float = PENETRATION_DEPTH_CM,
) -> FitCheck:
    """Check a seated figure against the surface it sits on.

    Args:
        figure_vertices: World-space figure vertices in the seated pose.
        pelvis: World-space pelvis bone origin.
        surface: The seat, from :func:`find_seat_surface`.
        max_gap: Largest allowed gap between buttocks and surface, in cm.
        max_penetration: Penetration must stay below this, in cm.
        pelvis_radius: Floor-plane radius around the pelvis that counts as the
            buttocks.
        depth: Vertices deeper than this below the surface are under the seat
            and are not counted.
    """
    px, pz = float(pelvis[0]), float(pelvis[2])
    r2 = pelvis_radius * pelvis_radius
    gap: float | None = None
    deepest = 0.0
    sinking = 0
    for p in figure_vertices:
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        surface_y = surface.height_at(x, z)
        if surface_y is None:
            continue
        below = surface_y - y
        if (x - px) ** 2 + (z - pz) ** 2 <= r2:
            above = y - surface_y
            if gap is None or above < gap:
                gap = above
        if 0.0 < below <= depth and surface.is_interior(x, z):
            deepest = max(deepest, below)
            if below >= max_penetration:
                sinking += 1
    return FitCheck(
        pelvis_gap=gap,
        penetration=deepest,
        penetrating_vertices=sinking,
        max_gap=max_gap,
        max_penetration=max_penetration,
    )


# ── planning a sit: facing and placement, offline ─────────────────────────────


def overhang_reach(
    figure_vertices: Iterable[Sequence[float]],
    pelvis: Sequence[float],
    forward: tuple[float, float],
    clearance: float,
    *,
    depth: float = PENETRATION_DEPTH_CM,
    tolerance: float = MAX_PENETRATION_CM,
) -> float | None:
    """How far in front of the pelvis bone the figure first drops below its buttocks, in cm.

    That is where the seat's front edge has to be: everything lower than the
    buttocks (calves, the backs of the knees, a shin slanting back under the
    seat) must hang past it. Counts vertices from *tolerance* to *depth* cm
    below the bottom of the buttocks (*clearance* under the pelvis) and in
    front of the pelvis. ``None`` when none do (legs stretched out level).
    """
    px, py, pz = (float(v) for v in pelvis[:3])
    low = py - clearance
    fx, fz = forward
    return min(
        (d for p in figure_vertices
         if low - depth <= float(p[1]) <= low - tolerance
         and (d := (float(p[0]) - px) * fx + (float(p[2]) - pz) * fz) > 0.0),
        default=None,
    )


def rest_height(
    figure_vertices: Iterable[Sequence[float]],
    pelvis: Sequence[float],
    surface: SeatSurface,
    *,
    radius: float = PELVIS_RADIUS_CM,
) -> float | None:
    """Pelvis height at which the buttocks just touch the surface's height map.

    Unlike ``surface.height + clearance`` this follows a domed or sloped
    cushion under each vertex. ``None`` when no vertex within *radius* of the
    pelvis lies over the surface.
    """
    px, py, pz = (float(v) for v in pelvis[:3])
    r2 = radius * radius
    lift = None
    for p in figure_vertices:
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        if (x - px) ** 2 + (z - pz) ** 2 > r2:
            continue
        h = surface.height_at(x, z)
        if h is not None and (lift is None or h - y > lift):
            lift = h - y
    return None if lift is None else py + lift


def _turn_and_move(
    vertices: Sequence[Sequence[float]], pivot: Sequence[float], degrees: float, to: Point,
) -> list[Point]:
    """Turn *vertices* about *pivot* by *degrees* around Y (as DAZ Studio's Y rotation does), then move *pivot* to *to*."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    px, py, pz = (float(v) for v in pivot[:3])
    tx, ty, tz = to
    out = []
    for p in vertices:
        dx, dy, dz = float(p[0]) - px, float(p[1]) - py, float(p[2]) - pz
        out.append((tx + dx * c + dz * s, ty + dy, tz - dx * s + dz * c))
    return out


def _yaw_of(direction: tuple[float, float]) -> float:
    """Y rotation, in degrees, that turns a figure's +Z to *direction*."""
    return math.degrees(math.atan2(direction[0], direction[1]))


def _angle_between(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


@dataclass(frozen=True)
class SitPlan:
    """One way to sit on a surface, worked out from the figure's current vertices.

    Attributes:
        yaw_degrees: The figure's Y rotation.
        forward: The direction the figure faces, ``(x, z)``.
        against_back: Whether the figure sits back against the backrest
            (otherwise its knees are at the front edge).
        seat_point: Where the pelvis bone goes.
        fit: :func:`fit_check` of the figure moved there.
    """

    yaw_degrees: float
    forward: tuple[float, float]
    against_back: bool
    seat_point: Point
    fit: FitCheck

    def to_dict(self) -> dict:
        return {
            "yaw_degrees": self.yaw_degrees,
            "forward": list(self.forward),
            "against_back": self.against_back,
            "seat_point": list(self.seat_point),
            "fit_check": self.fit.to_dict(),
        }


def plan_sit(
    surface: SeatSurface,
    figure_vertices: Sequence[Sequence[float]],
    pelvis: Sequence[float],
    *,
    figure_yaw: float = 0.0,
    prop_yaw: float = 0.0,
    turn: bool = True,
    max_gap: float = MAX_PELVIS_GAP_CM,
    max_penetration: float = MAX_PENETRATION_CM,
) -> list[SitPlan]:
    """Try the ways a figure in a sitting pose can sit on *surface*; best first.

    Facings tried, in order: away from the backrest (snapped to the prop's
    axes), then the prop's other axes nearest the figure's current facing
    first; never facing the backrest. With *turn* false only the current
    facing is tried. For each, the figure's vertices are turned, the pelvis
    placed (back against the backrest, or knees at the front edge when there
    is none behind, see :func:`overhang_reach`), lowered until the buttocks touch the height map, and
    checked with :func:`fit_check`.

    Args:
        surface: The seat.
        figure_vertices: The figure's world-space vertices, in its sitting pose.
        pelvis: Its pelvis bone origin.
        figure_yaw: The figure's current Y rotation, in degrees.
        prop_yaw: The prop's Y rotation, in degrees.
        turn: Try other facings than the current one.
        max_gap: fit_check gap limit, in cm.
        max_penetration: fit_check penetration limit, in cm.

    Returns:
        Plans that pass fit_check in the order above, then the rest by least
        penetration. Empty when the pelvis cannot be placed over the surface.
    """
    clearance = pelvis_clearance(figure_vertices, pelvis)
    if clearance is None:
        return []
    back = surface.back_direction
    if back is not None:
        back = snap_direction(back, prop_yaw)

    yaws: list[float] = []
    if not turn:
        yaws.append(figure_yaw)
    else:
        if back is not None:
            yaws.append(_yaw_of((-back[0], -back[1])))
        axes = [prop_yaw + 90.0 * k for k in range(4)]
        axes.sort(key=lambda a: _angle_between(a, figure_yaw))
        for a in axes:
            if back is not None and _angle_between(a, _yaw_of(back)) < 1.0:
                continue  # facing the backrest
            if all(_angle_between(a, y) >= 1.0 for y in yaws):
                yaws.append(a)

    cx, _, cz = surface.center
    plans: list[SitPlan] = []
    for yaw in yaws:
        rad = math.radians(yaw)
        forward = (math.sin(rad), math.cos(rad))
        turned = _turn_and_move(figure_vertices, pelvis, yaw - figure_yaw, (float(pelvis[0]), float(pelvis[1]), float(pelvis[2])))
        against_back = back is not None and _angle_between(yaw, _yaw_of((-back[0], -back[1]))) < 1.0
        if against_back:
            assert back is not None
            edge = surface.rear_edge(back)
            t = (edge or 0.0) - rear_reach(turned, pelvis, back, below=clearance)
            direction = back
        else:
            edge = surface.rear_edge(forward)
            reach = overhang_reach(turned, pelvis, forward, clearance)
            t = (edge or 0.0) - (reach if reach is not None else 0.0)
            direction = forward
        t = max(0.0, t)
        x, z = cx + direction[0] * t, cz + direction[1] * t
        placed = _turn_and_move(turned, pelvis, 0.0, (x, float(pelvis[1]), z))
        y = rest_height(placed, (x, float(pelvis[1]), z), surface)
        if y is None:
            continue
        lifted = [(px, py + y - float(pelvis[1]), pz) for px, py, pz in placed]
        fit = fit_check(lifted, (x, y, z), surface, max_gap=max_gap, max_penetration=max_penetration)
        plans.append(SitPlan(yaw_degrees=yaw, forward=forward, against_back=against_back,
                             seat_point=(x, y, z), fit=fit))
    passing = [p for p in plans if p.fit.passed]
    failing = sorted((p for p in plans if not p.fit.passed), key=lambda p: (p.fit.penetration, abs(p.fit.pelvis_gap or 99.0)))
    return passing + failing


# ── live scene ────────────────────────────────────────────────────────────────


@dataclass
class SitResult:
    """What :func:`sit_on` did: the seat it found, the plan it applied and the fit it measured afterwards."""

    figure: str
    prop: str
    surface: SeatSurface
    plan: SitPlan
    fit: FitCheck
    plans: list[SitPlan] = field(default_factory=list)
    interaction: Any = None

    @property
    def passed(self) -> bool:
        return self.fit.passed

    @property
    def seat_point(self) -> Point:
        return self.plan.seat_point

    @property
    def yaw_degrees(self) -> float:
        return self.plan.yaw_degrees

    def to_dict(self) -> dict:
        return {
            "figure": self.figure,
            "prop": self.prop,
            "surface": self.surface.to_dict(),
            "seat_point": list(self.plan.seat_point),
            "yaw_degrees": self.plan.yaw_degrees,
            "against_back": self.plan.against_back,
            "fit_check": self.fit.to_dict(),
            "plans": [plan.to_dict() for plan in self.plans],
            "interaction": self.interaction.to_dict() if self.interaction is not None else None,
        }


#: Vertices read per DazScript call by :func:`prop_vertices`.
PROP_CHUNK = 20000

_PROP_VERTS_JS = """(function(){
    var root = %(find)s;
    if (!root) return null;
    var meshes = [];
    (function walk(n) {
        var o = n.getObject();
        if (o && o.getCurrentShape()) meshes.push(n);
        for (var i = 0; i < n.getNumNodeChildren(); i++) {
            var c = n.getNodeChild(i);
            if (!c.inherits("DzBone")) walk(c);
        }
    })(root);
    var skip = %(start)d, want = %(count)d, total = 0, flat = [];
    for (var m = 0; m < meshes.length; m++) {
        var obj = meshes[m].getObject();
        obj.forceCacheUpdate(meshes[m], false);
        var g = obj.getCachedGeom();
        if (!g) continue;
        var n = g.getNumVertices();
        var from = Math.max(0, skip - total), to = Math.min(n, skip + want - total);
        for (var i = from; i < to; i++) {
            var v = g.getVertex(i);
            flat.push(Math.round(v.x * 100) / 100, Math.round(v.y * 100) / 100, Math.round(v.z * 100) / 100);
        }
        total += n;
    }
    return {total: total, flat: flat};
})()"""


def prop_vertices(scene: Any, prop: str, *, chunk: int = PROP_CHUNK) -> list[Point]:
    """World-space vertices of *prop* and of every node parented under it, as posed.

    Many props are groups (a bed's mattress, headboard and pillows are child
    nodes), so the whole subtree counts; bones are skipped, so a rigged chair
    reads as one mesh. Works on props and figures alike, unlike
    ``/geometry/frames`` (figures only).
    """
    from ._script_builder import ScriptBuilder

    node = scene.resolve_node(prop)
    find = ScriptBuilder.find_node_expr(node._identifier)
    points: list[Point] = []
    total = None
    while total is None or len(points) < total:
        result = scene._client.execute(_PROP_VERTS_JS % {"find": find, "start": len(points), "count": chunk}).value
        if result is None:
            raise ValueError(f"prop {prop!r} not found")
        total = int(result["total"])
        flat = result["flat"]
        if not flat:
            break
        points.extend(zip(flat[0::3], flat[1::3], flat[2::3]))
    if not points:
        raise ValueError(f"{prop!r} has no geometry to sit on")
    return points


def figure_vertices(scene: Any, figure: str, pelvis_bone: str = "pelvis") -> tuple[list[Point], Point]:
    """World-space figure vertices at the current frame, and the pelvis bone origin."""
    frame = scene.frame
    frame = frame() if callable(frame) else frame
    result = scene._client.export_geometry_frames([int(frame)], node=figure, bones=[pelvis_bone])
    return list(result.vertices[0]), tuple(result.bone(pelvis_bone)[0])  # type: ignore[return-value]


def _recipe_pelvis_bone(scene: Any, figure: str) -> str:
    """The bone the sit recipe's ``pelvis`` anchor puts on the seat point.

    It is the rig profile's ``pelvis`` anchor, which on Genesis figures is the
    ``hip`` bone, about 2 cm below the ``pelvis`` bone: measuring the wrong one
    floats the figure that much above the seat.
    """
    from ._interaction_profile import _lookup_rig_profile, build_rig_profiles_from_snapshot

    snapshot = getattr(scene, "scene_snapshot", None)
    if snapshot is None:
        return "pelvis"
    profile = _lookup_rig_profile(build_rig_profiles_from_snapshot(snapshot()), figure)
    if profile is None:
        raise ValueError(f"figure {figure!r} not found")
    return profile.anchor_or_bone("pelvis") or "pelvis"


def sit_on(
    scene: Any,
    figure: str,
    prop: str,
    *,
    footprint: tuple[float, float, float, float] | None = None,
    turn: bool = True,
    max_gap: float = MAX_PELVIS_GAP_CM,
    max_penetration: float = MAX_PENETRATION_CM,
) -> SitResult:
    """Seat *figure* on *prop* and check the fit.

    The figure should already be in a sitting pose: this turns and moves it,
    it does not bend its legs. Steps:

    1. Read the prop's vertices (with its child nodes) and find the seat
       surface (:func:`find_seat_surface`).
    2. Plan offline (:func:`plan_sit`): try facing away from the backrest,
       then the prop's other axes, and keep the first facing whose
       predicted fit passes (a chair pose on a bed faces off its side, not
       down its length).
    3. Turn the figure and stage it with :func:`~dazpy.build_sit_recipe`.
    4. Measure the result with :func:`fit_check`.

    Args:
        scene: A :class:`~dazpy.DazScene`.
        figure: Figure label.
        prop: Label or name of the chair, sofa, bed or other support.
        footprint: Restrict the seat search to ``(min_x, min_z, max_x, max_z)``.
        turn: Let the figure turn (Y rotation). ``False`` keeps its facing.
        max_gap: fit_check gap limit, in cm.
        max_penetration: fit_check penetration limit, in cm.

    Raises:
        ValueError: The prop has no surface wide enough to sit on, or the
            figure has no skin under its pelvis to sit with.
    """
    from ._interaction_recipes import build_sit_recipe

    surface = find_seat_surface(prop_vertices(scene, prop), footprint=footprint)
    if surface is None:
        raise ValueError(f"no seat surface found on {prop!r}: no flat band wide enough to sit on")
    pelvis_bone = _recipe_pelvis_bone(scene, figure)
    skeleton = scene.find_skeleton_by_label(figure)
    rx, figure_yaw, rz = skeleton.local_euler or (0.0, 0.0, 0.0)
    prop_yaw = (scene.resolve_node(prop).local_euler or (0.0, 0.0, 0.0))[1]
    verts, pelvis = figure_vertices(scene, figure, pelvis_bone)
    plans = plan_sit(surface, verts, pelvis, figure_yaw=figure_yaw, prop_yaw=prop_yaw, turn=turn,
                     max_gap=max_gap, max_penetration=max_penetration)
    if not plans:
        raise ValueError(f"cannot seat {figure!r} on {prop!r}: no skin under the {pelvis_bone!r} bone, "
                         "or the pelvis cannot be placed over the seat")
    plan = plans[0]
    if surface.back_direction is not None:
        surface = replace(surface, back_direction=snap_direction(surface.back_direction, prop_yaw))
    if _angle_between(plan.yaw_degrees, figure_yaw) > 1e-6:
        skeleton.set_rotation(rx, plan.yaw_degrees, rz)
    interaction = scene.apply_interaction_recipe(build_sit_recipe(figure, seat_point=plan.seat_point))
    verts, pelvis = figure_vertices(scene, figure, pelvis_bone)
    fit = fit_check(verts, pelvis, surface, max_gap=max_gap, max_penetration=max_penetration)
    return SitResult(figure=figure, prop=prop, surface=surface, plan=plan, fit=fit, plans=plans,
                     interaction=interaction)


__all__ = [
    "FitCheck",
    "SeatSurface",
    "SitPlan",
    "SitResult",
    "figure_vertices",
    "find_seat_surface",
    "fit_check",
    "pelvis_clearance",
    "plan_sit",
    "prop_vertices",
    "rear_reach",
    "rest_height",
    "sit_on",
    "overhang_reach",
    "snap_direction",
]
