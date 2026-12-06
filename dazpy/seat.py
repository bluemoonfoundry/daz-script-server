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
figure vertex sinks into it. :func:`merge_worn_fit` adds what the figure
wears (a coat or gown can sink further than the skin).

:func:`plan_sit` works out, offline, which way a figure in a sitting pose
should face and where its pelvis goes. :func:`sit_on` does it all against a
live scene: reads the prop, plans, stages the figure with
:func:`~dazpy.build_sit_recipe` and checks the fit.
"""

from __future__ import annotations

import contextlib
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .math3 import Quat, Vec3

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
#: Of the bands with a backrest beside them, the seat is the highest at least this share as wide as the widest.
BACKED_AREA_SHARE = 0.8
#: Tall cells one cell past one side of a seat are an arm rest's mirror image, not a backrest, when the
#: opposite side has none there but at least this share as many one cell further out.
MIRROR_RUN_SHARE = 0.5
#: A surface is everything within this many cm of the chosen band.
SURFACE_SLAB_CM = 8.0

#: fit_check limits, in cm.
MAX_PELVIS_GAP_CM = 2.0
MAX_PENETRATION_CM = 1.0
#: Figure vertices this far below the surface are under the seat (tucked lower legs), not in it.
PENETRATION_DEPTH_CM = 12.0
#: fit_check fails when more figure vertices than this are inside the rest of the prop (an arm rest, the backrest).
MAX_OBSTACLE_VERTICES = 10
#: Radius around the pelvis bone, in the floor plane, that counts as the buttocks.
PELVIS_RADIUS_CM = 12.0
#: With a facing given, skin further than this in front of the pelvis bone is thigh, not buttocks, in cm:
#: in a perched pose the thighs slope down and their underside is the lowest skin near the pelvis.
BUTTOCK_FORWARD_CM = 2.0
#: Seated, the buttocks are 10-20 cm under the pelvis bone; skin further down under it is the feet of a standing figure.
MAX_SEATED_CLEARANCE_CM = 35.0
#: Penetration depth never goes below this, however thin the measured seat, in cm.
MIN_PENETRATION_DEPTH_CM = 3.0

#: Thickness: a seat's underside lies at least this far below its top (quilting, a domed top), in cm.
THICKNESS_MIN_GAP_CM = 1.5
#: An underside deeper than this is the frame or floor under an open shell, not the seat's own, in cm.
MAX_THICKNESS_CM = 40.0

#: Width one person takes, in cm: a seamless bench or bed side holds ``floor(width / this)`` seats.
SEAT_WIDTH_CM = 55.0
#: Least width of a seat (one cushion), in cm.
MIN_SEAT_WIDTH_CM = 35.0
#: A seam between cushions dips at least this far below the cushions on both sides, in cm.
SEAM_DIP_CM = 1.5
#: Percentile of a column's heights used for the seam profile (a domed cushion's crown, not its rim).
SEAM_PERCENTILE = 0.75
#: An end column of the seat row with fewer cells than this share of a typical column is a rim, not seat.
SPARSE_COLUMN_SHARE = 0.5
#: Furthest a figure facing away from the backrest sits forward of it, so its knees clear a deep seat's front edge, in cm.
MAX_SIT_FORWARD_CM = 25.0
#: Half a hip width: a ``near`` point is kept this far inside its seat's edges, in cm.
HIP_HALF_WIDTH_CM = 18.0


@dataclass(frozen=True)
class Seat:
    """One seat spot on a :class:`SeatSurface`, for a figure facing a given way.

    Seats run across the figure's facing (along a sofa for a figure facing out
    of it, along a bed's length for one sitting on its side), split at cushion
    seams and gaps, and a wide seamless stretch split by :data:`SEAT_WIDTH_CM`.

    Attributes:
        index: Position from the seated figure's left (0) to its right.
        center: Floor point ``(x, z)`` of the seat's middle, on the line
            through the surface's centre.
        offset: :attr:`center` as a distance toward the figure's left from the
            surface's centre, in cm.
        span: ``(low, high)`` offsets of the seat's edges, in cm.
    """

    index: int
    center: tuple[float, float]
    offset: float
    span: tuple[float, float]

    @property
    def width(self) -> float:
        return self.span[1] - self.span[0]

    def to_dict(self) -> dict:
        return {"index": self.index, "center": list(self.center), "offset": self.offset,
                "span": list(self.span), "width": self.width}


@dataclass(frozen=True)
class SeatSurface:
    """A support surface found in a prop's vertices.

    Attributes:
        height: Surface height (y) at :attr:`center`, in world cm.
        center: Middle of the surface's floor area, with ``y = height``, in world cm.
        heights: Height map: top vertex height per floor-plan cell
            (``(floor(x / cell), floor(z / cell))``) in the prop's frame:
            world ``(x, z)`` turned by ``-yaw`` about Y (see :meth:`to_frame`).
        cell: Cell size of :attr:`heights`, in cm.
        area: Floor area the surface covers, in cm2.
        band: The histogram band ``(low, high)`` that picked the surface.
        prop_bottom: Lowest prop vertex height.
        prop_top: Highest prop vertex height (the backrest on most chairs).
        back_direction: Unit ``(x, z)`` direction from :attr:`center` toward
            whatever rises above the surface (the backrest), or ``None`` when
            nothing does (a stool, a bed without a headboard). A figure sitting
            down faces the other way.
        thickness: Median depth from the top to the underside over interior
            cells, in cm (a mattress, a cushion over its seat pan), or ``None``
            when the surface is a single sheet with nothing under it.
        yaw: The prop's world yaw, in degrees, that the :attr:`heights` grid
            is aligned with. Every method takes and returns world coordinates.
        obstacles: The rest of the prop that rises above the surface (arm
            rests, the backrest): ``(lowest, top)`` vertex height per cell,
            gridded like :attr:`heights`, for cells not on the surface. See
            :meth:`obstacle_span`.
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
    thickness: float | None = None
    yaw: float = 0.0
    obstacles: dict[Cell, tuple[float, float]] = field(default_factory=dict, repr=False)

    def to_frame(self, x: float, z: float) -> tuple[float, float]:
        """World floor point ``(x, z)`` in the prop's frame, the one :attr:`heights` is gridded in."""
        return _to_frame(x, z, self.yaw)

    def from_frame(self, x: float, z: float) -> tuple[float, float]:
        """A floor point or direction in the prop's frame, back in world ``(x, z)``."""
        return _to_frame(x, z, -self.yaw)

    @property
    def penetration_depth(self) -> float:
        """How deep under the top a figure vertex counts as inside the seat, in cm.

        The measured :attr:`thickness` (so a shin slanting back into a thick
        mattress side counts, and calves tucked under a thin chair seat do
        not), else :data:`PENETRATION_DEPTH_CM`; never under
        :data:`MIN_PENETRATION_DEPTH_CM`.
        """
        if self.thickness is None:
            return PENETRATION_DEPTH_CM
        return max(MIN_PENETRATION_DEPTH_CM, self.thickness)

    def height_at(self, x: float, z: float) -> float | None:
        """Surface height above floor point ``(x, z)``, or ``None`` off the surface."""
        return self.heights.get(_cell_of(*self.to_frame(x, z), self.cell))

    def obstacle_span(self, x: float, z: float) -> tuple[float, float] | None:
        """``(lowest, top)`` of the prop part (arm rest, backrest) above floor point ``(x, z)``, or ``None``.

        The part is taken as solid between its lowest and top vertex in that
        cell: a boxy arm rest's sides are vertical, so its vertices sit at the
        top and the floor with nothing between, while an open arm rail spans
        only the rail. Cells next to the surface do not count, so skin against
        the front of a backrest or the inside of an arm is not inside it.
        """
        i, k = _cell_of(*self.to_frame(x, z), self.cell)
        span = self.obstacles.get((i, k))
        if span is None:
            return None
        if any((i + di, k + dk) in self.heights for di in (-1, 0, 1) for dk in (-1, 0, 1)):
            return None
        return span

    def is_interior(self, x: float, z: float) -> bool:
        """Whether ``(x, z)`` is over the surface and so are its four neighbouring cells.

        An edge cell's height is the top of the rim, while its floor area also
        holds whatever hangs just past the edge (calves below the front of a
        chair), so penetration is measured over interior cells only.
        """
        return _interior(self.heights, _cell_of(*self.to_frame(x, z), self.cell))

    def rear_edge(
        self,
        direction: tuple[float, float] | None = None,
        lateral: float = 15.0,
        origin: tuple[float, float] | None = None,
    ) -> float | None:
        """How far the surface reaches from *origin* toward *direction*, in cm.

        Measured along the line through *origin* (default :attr:`center`):
        only cells within *lateral* cm of it sideways count, so a strip of
        mattress beside the pillows does not set the rear edge. *direction*
        defaults to :attr:`back_direction`.

        The strip is walked outward one cell-deep row at a time. A row counts
        when it holds at least half the median row's cells; one thin or empty
        row is stepped over only when a full one follows (meshes leave
        vertex-free columns inside a seat). So scraps behind the seat (the low
        gap between two back cushions) do not extend the reach.
        """
        direction = direction or self.back_direction
        if direction is None:
            return None
        dx, dz = self.to_frame(*direction)
        cx, cz = self.to_frame(*(origin if origin is not None else (self.center[0], self.center[2])))
        rows: dict[int, list[float]] = {}
        for i, k in self.heights:
            ox, oz = (i + 0.5) * self.cell - cx, (k + 0.5) * self.cell - cz
            if abs(ox * dz - oz * dx) <= lateral:
                along = ox * dx + oz * dz
                rows.setdefault(math.floor(along / self.cell + 0.5), []).append(along)
        if not rows:
            return None
        full = 0.5 * _percentile([len(r) for r in rows.values()], 0.5)

        def dense(row: int) -> bool:
            return len(rows.get(row, ())) >= full

        last = 0
        while True:
            if dense(last + 1):
                last += 1
            elif dense(last + 2):
                last += 2
            else:
                break
        reached = [a for row, alongs in rows.items() if row <= last for a in alongs]
        if not reached:
            return None
        return max(reached) + self.cell / 2 * (abs(dx) + abs(dz))

    def seats(
        self,
        forward: tuple[float, float],
        *,
        seat_width: float = SEAT_WIDTH_CM,
        min_width: float = MIN_SEAT_WIDTH_CM,
        seam_dip: float = SEAM_DIP_CM,
    ) -> list[Seat]:
        """The seat spots for a figure facing *forward* ``(x, z)``, from its left to its right.

        The height map is profiled across the facing, one column per cell; a
        column missing (a gap between cushions) or dipping *seam_dip* cm below
        the cushions on both sides (a seam) splits it, as long as every piece
        stays *min_width* wide. Each piece then holds
        ``max(1, floor(width / seat_width))`` seats. A chair has one seat, a
        three-cushion sofa three, a 190 cm bed sat on from its side three.
        """
        fx, fz = self.to_frame(*forward)
        lx, lz = fz, -fx  # the seated figure's left (Genesis faces +Z, its left is +X)
        cx, cz = self.to_frame(self.center[0], self.center[2])
        cell = self.cell
        columns: dict[int, list[float]] = {}
        for (i, k), h in self.heights.items():
            u = ((i + 0.5) * cell - cx) * lx + ((k + 0.5) * cell - cz) * lz
            columns.setdefault(math.floor(u / cell), []).append(h)
        profile = {j: _percentile(hs, SEAM_PERCENTILE) for j, hs in columns.items()}
        # Columns with few cells at the ends of a run are a rim or the lip of
        # an arm rest, not seat.
        typical = _percentile([len(hs) for hs in columns.values()], 0.5)
        sparse = {j for j, hs in columns.items() if len(hs) < SPARSE_COLUMN_SHARE * typical}

        pieces: list[list[int]] = []
        for run in _runs(sorted(profile)):
            while len(run) > 1 and run[0] in sparse:
                run = run[1:]
            while len(run) > 1 and run[-1] in sparse:
                run = run[:-1]
            pieces.extend(_split_at_seams(run, profile, cell, min_width, seat_width, seam_dip))
        wide = [p for p in pieces if len(p) * cell >= min_width]
        if not wide:
            wide = [max(pieces, key=len)]

        spots: list[tuple[float, float, float]] = []
        for piece in wide:
            lo, hi = piece[0] * cell, (piece[-1] + 1) * cell
            n = max(1, math.floor((hi - lo) / seat_width))
            step = (hi - lo) / n
            spots.extend((lo + (s + 0.5) * step, lo + s * step, lo + (s + 1) * step) for s in range(n))
        spots.sort(key=lambda spot: -spot[0])
        return [Seat(index=n, center=self.from_frame(cx + lx * u, cz + lz * u), offset=u, span=(lo, hi))
                for n, (u, lo, hi) in enumerate(spots)]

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
        height = _height_near(self.heights, *self.to_frame(x, z), self.cell)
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
            "thickness": self.thickness,
            "yaw": self.yaw,
            "obstacle_cells": len(self.obstacles),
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
            :meth:`SeatSurface.is_interior`), and vertices deeper than
            :attr:`SeatSurface.penetration_depth` are under the seat.
        penetrating_vertices: How many vertices sink in more than the limit.
        obstacle_vertices: How many vertices are inside the rest of the prop
            (legs through an arm rest), see :meth:`SeatSurface.obstacle_span`.
        max_gap: The ``pelvis_gap`` limit used.
        max_penetration: The ``penetration`` limit used.
        max_obstacle_vertices: The ``obstacle_vertices`` limit used.
        floor: Floor height the feet are checked against, or ``None`` when
            not checked. :func:`sit_on` uses the prop's bottom.
        floor_gap: Lowest point of the figure, and in :func:`sit_on` of what
            it wears, minus :attr:`floor`, in cm: negative goes through the
            floor (heels under legs longer than the seat is high), positive
            dangles. ``None`` when the floor is not checked.
        lowest_node: Label of the node that holds the lowest point (the
            figure, or the shoes it wears), when known.
        clothing_checked: Penetration and obstacle counts include what the
            figure wears (:func:`merge_worn_fit`), not the skin only.
        penetrating_node: With :attr:`clothing_checked`, the label of the
            node that sinks deepest (the figure or an item it wears);
            ``None`` when nothing sinks in.
        obstacle_node: With :attr:`clothing_checked`, the label of the node
            with the most vertices inside the rest of the prop; ``None``
            when there are none.

    The floor does not count toward :attr:`passed`, which is about the seat:
    a prop off the ground (a swing) has no floor under it. See
    :attr:`floor_ok`.
    """

    pelvis_gap: float | None
    penetration: float
    penetrating_vertices: int
    max_gap: float = MAX_PELVIS_GAP_CM
    max_penetration: float = MAX_PENETRATION_CM
    obstacle_vertices: int = 0
    max_obstacle_vertices: int = MAX_OBSTACLE_VERTICES
    floor: float | None = None
    floor_gap: float | None = None
    lowest_node: str | None = None
    clothing_checked: bool = False
    penetrating_node: str | None = None
    obstacle_node: str | None = None

    @property
    def gap_ok(self) -> bool:
        return self.pelvis_gap is not None and self.pelvis_gap <= self.max_gap

    @property
    def penetration_ok(self) -> bool:
        return self.penetration < self.max_penetration

    @property
    def obstacle_ok(self) -> bool:
        return self.obstacle_vertices <= self.max_obstacle_vertices

    @property
    def passed(self) -> bool:
        return self.gap_ok and self.penetration_ok and self.obstacle_ok

    @property
    def floor_ok(self) -> bool:
        """Nothing goes :attr:`max_penetration` or more through the floor (true when the floor is not checked)."""
        return self.floor_gap is None or self.floor_gap > -self.max_penetration

    def floor_warning(self) -> str | None:
        """What to do about feet through the floor, or ``None`` when :attr:`floor_ok`."""
        if self.floor_ok:
            return None
        assert self.floor_gap is not None
        who = f" ({self.lowest_node!r})" if self.lowest_node else ""
        return (f"the figure's lowest point{who} is {-self.floor_gap:.1f} cm through the floor at y={self.floor:.1f}: "
                "the legs below the seat are longer than the seat is high (heels, or a low seat). "
                "Open the knees or slide the feet forward in the pose, place the feet with "
                "build_sit_recipe(support_points=...), or sit on a higher seat")

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "pelvis_gap": self.pelvis_gap,
            "penetration": self.penetration,
            "penetrating_vertices": self.penetrating_vertices,
            "obstacle_vertices": self.obstacle_vertices,
            "max_gap": self.max_gap,
            "max_penetration": self.max_penetration,
            "max_obstacle_vertices": self.max_obstacle_vertices,
            "floor": self.floor,
            "floor_gap": self.floor_gap,
            "floor_ok": self.floor_ok,
            "lowest_node": self.lowest_node,
            "clothing_checked": self.clothing_checked,
            "penetrating_node": self.penetrating_node,
            "obstacle_node": self.obstacle_node,
        }


def _cell_of(x: float, z: float, cell: float) -> Cell:
    return (math.floor(x / cell), math.floor(z / cell))


def _to_frame(x: float, z: float, yaw: float) -> tuple[float, float]:
    """Floor point ``(x, z)`` turned by ``-yaw`` degrees about Y: world into the frame of a prop turned *yaw*.

    The inverse of DAZ Studio's Y rotation (see :func:`_turn_and_move`).
    Rounded to 1e-6 cm, so a quarter turn (cos 90 = 6e-17) does not push a
    vertex lying on a cell boundary into the cell beside it.
    """
    if yaw == 0.0:
        return (x, z)
    a = math.radians(yaw)
    c, s = math.cos(a), math.sin(a)
    return (round(x * c - z * s, 6), round(x * s + z * c, 6))


def _interior(heights: dict[Cell, float], c: Cell) -> bool:
    i, k = c
    return all(n in heights for n in ((i, k), (i - 1, k), (i + 1, k), (i, k - 1), (i, k + 1)))


def _percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def _runs(columns: Sequence[int]) -> list[list[int]]:
    """Split sorted column indices into runs of consecutive ones."""
    runs: list[list[int]] = []
    for j in columns:
        if runs and j == runs[-1][-1] + 1:
            runs[-1].append(j)
        else:
            runs.append([j])
    return runs


def _split_at_seams(
    run: list[int], profile: dict[int, float], cell: float, min_width: float, window: float, dip: float,
) -> list[list[int]]:
    """Split a run of columns at seams, deepest first, keeping every piece *min_width* wide.

    A seam column is a local low at least *dip* below the highest column
    within *window* cm on each side. The seam column itself belongs to no seat.
    """
    reach = max(1, math.ceil(window / cell))
    candidates = []
    for n, j in enumerate(run):
        left, right = run[max(0, n - reach):n], run[n + 1:n + 1 + reach]
        if not left or not right:
            continue
        h = profile[j]
        depth = min(max(profile[c] for c in left), max(profile[c] for c in right)) - h
        if depth >= dip and h <= profile[left[-1]] and h <= profile[right[0]]:
            candidates.append((depth, n))
    cuts: list[int] = []
    for _, n in sorted(candidates, reverse=True):
        bounds = sorted(cuts + [n])
        edges = [-1] + bounds + [len(run)]
        if all((b - a - 1) * cell >= min_width for a, b in zip(edges, edges[1:])):
            cuts = bounds
    edges = [-1] + cuts + [len(run)]
    return [run[a + 1:b] for a, b in zip(edges, edges[1:]) if b - a > 1]


def _in_footprint(p: Sequence[float], footprint: tuple[float, float, float, float] | None) -> bool:
    if footprint is None:
        return True
    min_x, min_z, max_x, max_z = footprint
    return min_x <= p[0] <= max_x and min_z <= p[2] <= max_z


def find_seat_surface(
    vertices: Iterable[Sequence[float]],
    *,
    footprint: tuple[float, float, float, float] | None = None,
    yaw: float = 0.0,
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
        yaw: The prop's world yaw, in degrees (a parent group's turn
            included). The floor-plan grid is laid
            out along the prop's own axes: on a grid along the world axes, a
            turned sofa's seat outline takes in a wedge of its diagonal
            backrest at one end and the back direction leans that way.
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
    points = []
    for p in vertices:
        if _in_footprint(p, footprint):
            x, z = _to_frame(float(p[0]), float(p[2]), yaw)
            points.append((x, float(p[1]), z))
    if not points:
        return None
    bottom = min(p[1] for p in points)
    top = max(p[1] for p in points)

    # Floor-plan cells each height band touches near the cell's top; area =
    # cells x cell^2. Only the top of each cell counts: a backrest's front
    # face passes through every band below its top along the whole sofa, and
    # a base frame under the cushions is wider than the seat, but neither is
    # anything to sit on.
    cell_top: dict[Cell, float] = {}
    cell_low: dict[Cell, float] = {}
    for x, y, z in points:
        c = _cell_of(x, z, cell)
        if y > cell_top.get(c, -math.inf):
            cell_top[c] = y
        if y < cell_low.get(c, math.inf):
            cell_low[c] = y
    bands: dict[int, set[Cell]] = {}
    for x, y, z in points:
        c = _cell_of(x, z, cell)
        if y >= cell_top[c] - SURFACE_SLAB_CM:
            bands.setdefault(math.floor((y - bottom) / bin_size), set()).add(c)
    first = math.floor(min_height / bin_size)
    cell_area = cell * cell
    areas = {b: len(cells) * cell_area for b, cells in bands.items() if b >= first}
    if not areas:
        return None
    widest = max(areas.values())
    if widest < min_area:
        return None
    floor_area = max(min_area, area_share * widest)
    candidates = sorted((b for b, a in areas.items() if a >= floor_area), reverse=True)

    def surface_at(chosen: int) -> SeatSurface | None:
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
        # One cell wider, to catch a backrest standing just behind the seat;
        # two, to tell an arm rest's mirror image apart (see _back_direction).
        tall: set[Cell] = set()
        for x, y, z in points:
            if y < slab_low:
                continue
            c = _cell_of(x, z, cell)
            if not (i_lo - 2 <= c[0] <= i_hi + 2 and k_lo - 2 <= c[1] <= k_hi + 2):
                continue
            if y > slab_high + SURFACE_SLAB_CM:
                tall.add(c)
            if not (i_lo - 1 <= c[0] <= i_hi + 1 and k_lo - 1 <= c[1] <= k_hi + 1):
                continue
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
        obstacles = {c: (cell_low[c], t) for c, t in cell_top.items() if t > slab_high and c not in heights}
        # Thickness: in each interior cell, the highest vertex clearly below the top is the underside.
        under: dict[Cell, float] = {}
        for x, y, z in points:
            c = _cell_of(x, z, cell)
            top_here = heights.get(c)
            if top_here is not None and y <= top_here - THICKNESS_MIN_GAP_CM and y > under.get(c, -math.inf):
                under[c] = y
        depths = [heights[c] - y for c, y in under.items()
                  if _interior(heights, c) and heights[c] - y <= MAX_THICKNESS_CM]
        thickness = _percentile(depths, 0.5) if depths else None

        cx = sum((i + 0.5) * cell for i, _ in heights) / len(heights)
        cz = sum((k + 0.5) * cell for _, k in heights) / len(heights)
        height = _height_near(heights, cx, cz, cell)
        back = _back_direction(tall, (i_lo, i_hi, k_lo, k_hi), cx, cz, cell)
        wx, wz = _to_frame(cx, cz, -yaw)

        return SeatSurface(
            height=height,
            center=(wx, height, wz),
            heights=heights,
            cell=cell,
            area=len(heights) * cell_area,
            band=(band_low, band_high),
            prop_bottom=bottom,
            prop_top=top,
            back_direction=None if back is None else _to_frame(*back, -yaw),
            thickness=thickness,
            yaw=yaw,
            obstacles=obstacles,
        )

    # The seat is the widest flat band with something rising beside it (a
    # backrest, a headboard): of those, the highest that is nearly as wide.
    # Not the flat top of a deep sofa back (higher, but nothing rises behind
    # it), nor arm rests or pillows (the back rises beside them, but they are
    # much smaller). With nothing rising beside any band (a stool, a bed
    # without a headboard), the highest candidate.
    found = [(b, f) for b in candidates if (f := surface_at(b)) is not None]
    if not found:
        return None
    backed = [(b, f) for b, f in found if f.back_direction is not None]
    if backed:
        widest_backed = max(areas[b] for b, _ in backed)
        return next(f for b, f in backed if areas[b] >= BACKED_AREA_SHARE * widest_backed)
    return found[0][1]


def _height_near(heights: dict[Cell, float], x: float, z: float, cell: float) -> float:
    """Height of the cell under ``(x, z)``, else of the nearest cell (a ring seat has a hole in the middle)."""
    here = heights.get(_cell_of(x, z, cell))
    if here is not None:
        return here
    nearest = min(heights, key=lambda c: ((c[0] + 0.5) * cell - x) ** 2 + ((c[1] + 0.5) * cell - z) ** 2)
    return heights[nearest]


def _back_direction(
    tall: set[Cell], box: tuple[int, int, int, int], cx: float, cz: float, cell: float,
) -> tuple[float, float] | None:
    """Direction from the seat centre toward the cells that rise well above it (the backrest).

    *tall* holds the floor cells, within the seat's outline *box*
    ``(i_lo, i_hi, k_lo, k_hi)`` grown by two cells, that have a vertex well
    above the surface. Those within one cell are averaged: cells, not
    vertices, since a low-poly backrest's vertices bunch at its corners and
    would pull the direction sideways.

    Arm rests a few cm beside the seat cancel out, except when the cell
    boundaries put one in the first ring of cells past the outline and its
    mirror image in the second: that one-sided arm would pull the direction
    toward it, so a side whose first ring is matched by a comparable run in
    the opposite side's second ring is dropped (dhu.29).
    """
    i_lo, i_hi, k_lo, k_hi = box
    sides = (  # (ring1, ring2) cell tests, in opposite pairs
        (lambda c: c[0] == i_lo - 1 and k_lo <= c[1] <= k_hi, lambda c: c[0] == i_lo - 2 and k_lo <= c[1] <= k_hi),
        (lambda c: c[0] == i_hi + 1 and k_lo <= c[1] <= k_hi, lambda c: c[0] == i_hi + 2 and k_lo <= c[1] <= k_hi),
        (lambda c: c[1] == k_lo - 1 and i_lo <= c[0] <= i_hi, lambda c: c[1] == k_lo - 2 and i_lo <= c[0] <= i_hi),
        (lambda c: c[1] == k_hi + 1 and i_lo <= c[0] <= i_hi, lambda c: c[1] == k_hi + 2 and i_lo <= c[0] <= i_hi),
    )
    rings = [({c for c in tall if r1(c)}, {c for c in tall if r2(c)}) for r1, r2 in sides]
    near = {c for c in tall if i_lo - 1 <= c[0] <= i_hi + 1 and k_lo - 1 <= c[1] <= k_hi + 1}
    for a, b in ((0, 1), (1, 0), (2, 3), (3, 2)):
        ring1, _ = rings[a]
        other1, other2 = rings[b]
        if ring1 and not other1 and len(other2) >= MIRROR_RUN_SHARE * len(ring1):
            near -= ring1
    if not near:
        return None
    dx = sum((i + 0.5) * cell for i, _ in near) / len(near) - cx
    dz = sum((k + 0.5) * cell for _, k in near) / len(near) - cz
    length = math.hypot(dx, dz)
    if length < cell:
        return None  # rises all round (a tub) or straight up the middle
    return (dx / length, dz / length)


def _is_buttock(
    x: float, z: float, px: float, pz: float, r2: float, forward: tuple[float, float] | None,
) -> bool:
    """Whether floor point ``(x, z)`` is under the buttocks of a pelvis at ``(px, pz)``.

    Within the radius (*r2* is its square) and, with a *forward* facing, no
    more than :data:`BUTTOCK_FORWARD_CM` in front of the pelvis.
    """
    dx, dz = x - px, z - pz
    if dx * dx + dz * dz > r2:
        return False
    return forward is None or dx * forward[0] + dz * forward[1] <= BUTTOCK_FORWARD_CM


def body_yaw(left_hip: Sequence[float], right_hip: Sequence[float]) -> float | None:
    """Y rotation, in degrees, that the posed body faces, from its hip joints (the thighs' origins).

    A pose can turn the hips well away from the figure's root node (a
    perched or side-saddle pose turns them 50 degrees), and the seat is sat
    on with the hips: the body faces square to the line from the right hip
    joint to the left. ``None`` when the joints are on top of each other.
    """
    lx, lz = float(left_hip[0]) - float(right_hip[0]), float(left_hip[2]) - float(right_hip[2])
    if math.hypot(lx, lz) < 1e-6:
        return None
    return math.degrees(math.atan2(-lz, lx))  # a figure facing +Z has its left at +X


def pelvis_clearance(
    figure_vertices: Iterable[Sequence[float]],
    pelvis: Sequence[float],
    *,
    radius: float = PELVIS_RADIUS_CM,
    forward: tuple[float, float] | None = None,
) -> float | None:
    """Height of the pelvis bone above the lowest skin within *radius* of it in the floor plane.

    In a sitting pose that skin is the buttocks, so the pelvis goes this far
    above the seat surface. With *forward*, the direction the body faces,
    skin in front of the pelvis (the thighs) does not count (see
    :data:`BUTTOCK_FORWARD_CM`). ``None`` when no vertex lies below the pelvis there.
    """
    px, py, pz = (float(v) for v in pelvis[:3])
    r2 = radius * radius
    lowest = min(
        (float(p[1]) for p in figure_vertices
         if float(p[1]) <= py and _is_buttock(float(p[0]), float(p[2]), px, pz, r2, forward)),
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
    depth: float | None = None,
    floor: float | None = None,
    max_obstacle_vertices: int = MAX_OBSTACLE_VERTICES,
    forward: tuple[float, float] | None = None,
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
            and are not counted. Defaults to the surface's
            :attr:`~SeatSurface.penetration_depth` (its measured thickness).
        floor: Floor height to check the feet against (see
            :attr:`FitCheck.floor_gap`). ``None`` skips the check.
        max_obstacle_vertices: Most vertices allowed inside the rest of the
            prop (arm rests, the backrest): those more than *max_penetration*
            inside its vertical span (see :meth:`SeatSurface.obstacle_span`).
        forward: The direction ``(x, z)`` the body faces: the gap is then
            measured under the buttocks only, not the thighs in front of the
            pelvis (see :func:`pelvis_clearance`).
    """
    if depth is None:
        depth = surface.penetration_depth
    px, pz = float(pelvis[0]), float(pelvis[2])
    r2 = pelvis_radius * pelvis_radius
    gap: float | None = None
    deepest = 0.0
    sinking = 0
    lowest: float | None = None
    inside = 0
    for p in figure_vertices:
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        if lowest is None or y < lowest:
            lowest = y
        surface_y = surface.height_at(x, z)
        if surface_y is None:
            span = surface.obstacle_span(x, z) if surface.obstacles else None
            if span is not None and span[0] + max_penetration < y < span[1] - max_penetration:
                inside += 1
            continue
        below = surface_y - y
        if _is_buttock(x, z, px, pz, r2, forward):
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
        obstacle_vertices=inside,
        max_obstacle_vertices=max_obstacle_vertices,
        floor=floor,
        floor_gap=None if floor is None or lowest is None else lowest - floor,
    )


def merge_worn_fit(skin: FitCheck, figure: str, worn: Iterable[tuple[str, FitCheck]]) -> FitCheck:
    """Fold the fit checks of what a figure wears into its skin's.

    Each worn item is checked like the skin (:func:`fit_check` with the same
    pelvis, surface and limits). The result keeps the skin's pelvis gap and
    floor (clothing between buttocks and seat is not a gap, and the floor is
    checked separately), takes the deepest penetration, sums the penetrating
    and obstacle vertices, and names the worst node for each (see
    :attr:`FitCheck.penetrating_node`).

    Args:
        skin: The figure's own fit check.
        figure: The figure's label, named when its skin is the worst.
        worn: ``(label, fit check)`` of each item it wears.
    """
    deepest, deep_node = skin.penetration, figure if skin.penetration > 0 else None
    most, most_node = skin.obstacle_vertices, figure if skin.obstacle_vertices else None
    sinking, inside = skin.penetrating_vertices, skin.obstacle_vertices
    for label, fit in worn:
        sinking += fit.penetrating_vertices
        inside += fit.obstacle_vertices
        if fit.penetration > deepest:
            deepest, deep_node = fit.penetration, label
        if fit.obstacle_vertices > most:
            most, most_node = fit.obstacle_vertices, label
    return replace(skin, penetration=deepest, penetrating_vertices=sinking, obstacle_vertices=inside,
                   clothing_checked=True, penetrating_node=deep_node, obstacle_node=most_node)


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
    forward: tuple[float, float] | None = None,
) -> float | None:
    """Pelvis height at which the buttocks just touch the surface's height map.

    Unlike ``surface.height + clearance`` this follows a domed or sloped
    cushion under each vertex. ``None`` when no vertex within *radius* of the
    pelvis lies over the surface. *forward* leaves out the thighs, as in
    :func:`pelvis_clearance`.
    """
    px, py, pz = (float(v) for v in pelvis[:3])
    r2 = radius * radius
    lift = None
    for p in figure_vertices:
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        if not _is_buttock(x, z, px, pz, r2, forward):
            continue
        h = surface.height_at(x, z)
        if h is not None and (lift is None or h - y > lift):
            lift = h - y
    return None if lift is None else py + lift


def settle_lift(
    figure_vertices: Iterable[Sequence[float]],
    surface: SeatSurface,
    *,
    max_penetration: float = MAX_PENETRATION_CM,
    max_lift: float = MAX_PELVIS_GAP_CM,
    depth: float | None = None,
) -> float:
    """How far to lift a figure resting on *surface* so no skin sinks too far into it, in cm.

    :func:`rest_height` sets the buttocks on the surface, but the thighs just
    in front of them can sit lower (their underside, or a cushion that crowns
    in front of the buttocks): they sink in. The lift brings the deepest skin
    to half of *max_penetration*, else to just under it, counting skin as
    :func:`fit_check` does (over the surface's interior, at most *depth* cm
    down). It never exceeds *max_lift*, the gap the buttocks may float; 0
    when nothing sinks in or no lift within it clears the skin.
    """
    if depth is None:
        depth = surface.penetration_depth
    sunk: list[float] = []
    for p in figure_vertices:
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        h = surface.height_at(x, z)
        if h is not None and 0.0 < h - y <= depth + max_lift and surface.is_interior(x, z):
            sunk.append(h - y)

    def clears(lift: float, target: float) -> bool:
        return all(b - lift <= target or b - lift > depth for b in sunk)

    for target in (max_penetration / 2, max_penetration * 0.99):
        if clears(0.0, target):
            return 0.0
        for lift in sorted(b - target for b in sunk if 0.0 < b - target <= max_lift):
            if clears(lift, target):
                return lift
    return 0.0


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


def _world_yaw(node: Any) -> float:
    """A node's world yaw, in degrees: the Y rotation that turns +Z to where
    the node's +Z points, seen from above.

    Reads the world rotation, so a parent group's turn counts and X/Z
    rotations do not leak into the yaw the way the local Y control would.
    Falls back to the node's +X when +Z points straight up or down, and to
    the local Y rotation when the world rotation cannot be read.
    """
    q = getattr(node, "rotation", None)
    if isinstance(q, dict) and all(k in q for k in "xyzw"):
        rot = Quat.from_dz(q)  # a DzQuat is the conjugate (live-checked: parent 30 + child 10 reads 40)
        for axis, yaw_of in ((Vec3(0.0, 0.0, 1.0), lambda v: (v.x, v.z)),    # +Z
                             (Vec3(1.0, 0.0, 0.0), lambda v: (-v.z, v.x))):  # +X, +Z vertical
            sx, cz = yaw_of(rot.rotate(axis))
            if math.hypot(sx, cz) > 1e-6:
                return math.degrees(math.atan2(sx, cz))
    return float((getattr(node, "local_euler", None) or (0.0, 0.0, 0.0))[1])


def _angle_between(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


@dataclass(frozen=True)
class SitPlan:
    """One way to sit on a surface, worked out from the figure's current vertices.

    Attributes:
        yaw_degrees: The direction the body faces, as a Y rotation (see
            :func:`body_yaw`; :attr:`SitResult.root_yaw` is the rotation set
            on the figure to get there).
        forward: The direction the body faces, ``(x, z)``.
        against_back: Whether the figure faces away from the backrest. It
            sits back against it, or forward of it when its knees would not
            reach the front edge (a deep sofa).
        seat_point: Where the pelvis bone goes.
        fit: :func:`fit_check` of the figure moved there.
        seat_index: Which of :meth:`SeatSurface.seats` for this facing it
            sits on, counted from the figure's left.
        seat_count: How many seats that facing has.
    """

    yaw_degrees: float
    forward: tuple[float, float]
    against_back: bool
    seat_point: Point
    fit: FitCheck
    seat_index: int = 0
    seat_count: int = 1

    def to_dict(self) -> dict:
        return {
            "yaw_degrees": self.yaw_degrees,
            "forward": list(self.forward),
            "against_back": self.against_back,
            "seat_point": list(self.seat_point),
            "seat": {"index": self.seat_index, "count": self.seat_count},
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
    seat: int | None = None,
    near: tuple[float, float] | None = None,
    max_gap: float = MAX_PELVIS_GAP_CM,
    max_penetration: float = MAX_PENETRATION_CM,
) -> list[SitPlan]:
    """Try the ways a figure in a sitting pose can sit on *surface*; best first.

    Facings tried, in order: away from the backrest (snapped to the prop's
    axes), then the prop's other axes nearest the figure's current facing
    first; never facing the backrest. With *turn* false only the current
    facing is tried. For each, a seat is picked (:meth:`SeatSurface.seats`:
    by *seat*, by *near*, else the one nearest the middle, so a two-seat sofa
    seats on a cushion rather than the seam), the figure's vertices are
    turned, the pelvis placed on the line through that seat (back against the
    backrest, or knees at the front edge when there is none behind, see
    :func:`overhang_reach`), lowered until the buttocks touch the height map,
    lifted again as far as :func:`settle_lift` needs to keep the thighs out
    of the seat, and checked with :func:`fit_check`.

    Args:
        surface: The seat.
        figure_vertices: The figure's world-space vertices, in its sitting pose.
        pelvis: Its pelvis bone origin.
        figure_yaw: The direction the body in *figure_vertices* faces, as a Y
            rotation in degrees: its hips' facing (:func:`body_yaw`), which a
            pose can turn away from the root node's rotation. The plans'
            :attr:`SitPlan.yaw_degrees` are facings of the body too.
        prop_yaw: The prop's world yaw, in degrees.
        turn: Try other facings than the current one.
        seat: Seat index from the seated figure's left (0) to its right;
            negative counts from the right. Facings with fewer seats are
            skipped.
        near: Floor point ``(x, z)``: sit in the seat nearest it, at the
            point itself when it lies inside that seat with room for the hips
            (:data:`HIP_HALF_WIDTH_CM`). Among passing facings, the one that
            sits nearest the point wins after facing away from a backrest.
        max_gap: fit_check gap limit, in cm.
        max_penetration: fit_check penetration limit, in cm.

    Returns:
        Plans that pass fit_check in the order above, then the rest by least
        penetration. Empty when the pelvis cannot be placed over the surface.

    Raises:
        ValueError: *seat* is out of range for every facing tried, both
            *seat* and *near* are given, or the figure is not sitting (skin
            more than :data:`MAX_SEATED_CLEARANCE_CM` under the pelvis: the
            feet of a standing figure).
    """
    if seat is not None and near is not None:
        raise ValueError("pass seat or near, not both")
    fy = math.radians(figure_yaw)
    clearance = pelvis_clearance(figure_vertices, pelvis, forward=(math.sin(fy), math.cos(fy)))
    if clearance is None:
        return []
    if clearance > MAX_SEATED_CLEARANCE_CM:
        raise ValueError(
            f"the figure is not in a sitting pose: the lowest skin under its pelvis is {clearance:.0f} cm "
            f"down (seated it is 10-20 cm, the buttocks); load a sitting pose first")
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

    depth = surface.penetration_depth
    plans: list[SitPlan] = []
    seat_counts: list[int] = []
    for yaw in yaws:
        rad = math.radians(yaw)
        forward = (math.sin(rad), math.cos(rad))
        spots = surface.seats(forward)
        seat_counts.append(len(spots))
        picked = _pick_seat(surface, spots, forward, seat, near)
        if picked is None:
            continue
        spot, (cx, cz) = picked
        turned = _turn_and_move(figure_vertices, pelvis, yaw - figure_yaw, (float(pelvis[0]), float(pelvis[1]), float(pelvis[2])))
        against_back = back is not None and _angle_between(yaw, _yaw_of((-back[0], -back[1]))) < 1.0
        if against_back:
            assert back is not None
            edge = surface.rear_edge(back, origin=(cx, cz))
            t = max(0.0, (edge or 0.0) - rear_reach(turned, pelvis, back, below=clearance))
            # On a seat deeper than the thighs, sit forward until whatever hangs
            # below the buttocks clears the front edge, up to MAX_SIT_FORWARD_CM
            # (further is the foot of a bed: sitting off its side does better).
            front_dir = (-back[0], -back[1])
            front = surface.rear_edge(front_dir, origin=(cx, cz))
            reach = overhang_reach(turned, pelvis, front_dir, clearance, depth=depth)
            if front is not None and reach is not None:
                t = max(min(t, reach - front), t - MAX_SIT_FORWARD_CM)
            direction = back
        else:
            edge = surface.rear_edge(forward, origin=(cx, cz))
            reach = overhang_reach(turned, pelvis, forward, clearance, depth=depth)
            t = max(0.0, (edge or 0.0) - (reach if reach is not None else 0.0))
            direction = forward
        x, z = cx + direction[0] * t, cz + direction[1] * t
        placed = _turn_and_move(turned, pelvis, 0.0, (x, float(pelvis[1]), z))
        y = rest_height(placed, (x, float(pelvis[1]), z), surface, forward=forward)
        if y is None:
            continue
        y += settle_lift([(px, py + y - float(pelvis[1]), pz) for px, py, pz in placed], surface,
                         max_penetration=max_penetration, max_lift=max_gap, depth=depth)
        lifted =[(px, py + y - float(pelvis[1]), pz) for px, py, pz in placed]
        fit = fit_check(lifted, (x, y, z), surface, max_gap=max_gap, max_penetration=max_penetration,
                        forward=forward)
        plans.append(SitPlan(yaw_degrees=yaw, forward=forward, against_back=against_back,
                             seat_point=(x, y, z), fit=fit, seat_index=spot.index, seat_count=len(spots)))
    if seat is not None and all(not -n <= seat < n for n in seat_counts):
        raise ValueError(f"seat {seat} is out of range: the facings tried have "
                         f"{', '.join(str(n) for n in sorted(set(seat_counts), reverse=True))} seat(s)")
    passing = [p for p in plans if p.fit.passed]
    if near is not None:
        passing.sort(key=lambda p: (not p.against_back,
                                    math.hypot(p.seat_point[0] - near[0], p.seat_point[2] - near[1])))
    # Legs through an arm rest are worse than a thigh a few cm into a cushion.
    failing = sorted((p for p in plans if not p.fit.passed),
                     key=lambda p: (not p.fit.obstacle_ok, p.fit.penetration, abs(p.fit.pelvis_gap or 99.0)))
    return passing + failing


def _pick_seat(
    surface: SeatSurface,
    spots: list[Seat],
    forward: tuple[float, float],
    seat: int | None,
    near: tuple[float, float] | None,
) -> tuple[Seat, tuple[float, float]] | None:
    """The seat to use and the floor point its sitting line runs through; ``None`` when *seat* is out of range."""
    if not spots:
        return None
    lx, lz = forward[1], -forward[0]
    cx, _, cz = surface.center
    if seat is not None:
        if not -len(spots) <= seat < len(spots):
            return None
        spot = spots[seat]
        return spot, spot.center
    if near is None:
        spot = min(spots, key=lambda s: abs(s.offset))
        return spot, spot.center
    u = (near[0] - cx) * lx + (near[1] - cz) * lz
    spot = min(spots, key=lambda s: (max(s.span[0] - u, u - s.span[1], 0.0), abs(u - s.offset)))
    margin = min(HIP_HALF_WIDTH_CM, spot.width / 2)
    u = min(max(u, spot.span[0] + margin), spot.span[1] - margin)
    return spot, (cx + lx * u, cz + lz * u)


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
    root_yaw: float | None = None
    drape: DrapeResult | None = None

    @property
    def passed(self) -> bool:
        return self.fit.passed

    @property
    def warnings(self) -> list[str]:
        """Problems :attr:`passed` does not cover: feet through the floor, a drape with nothing to simulate."""
        drape = self.drape.warning() if self.drape is not None else None
        return [w for w in (self.fit.floor_warning(), drape) if w]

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
            "root_yaw": self.root_yaw,
            "against_back": self.plan.against_back,
            "seat": {"index": self.plan.seat_index, "count": self.plan.seat_count},
            "fit_check": self.fit.to_dict(),
            "plans": [plan.to_dict() for plan in self.plans],
            "interaction": self.interaction.to_dict() if self.interaction is not None else None,
            "drape": self.drape.to_dict() if self.drape is not None else None,
            "warnings": self.warnings,
        }


#: :func:`sit_on` retries a busy Studio for up to this many seconds (it is busy for a
#: moment after a pose change re-fits clothing), as recipes do.
SIT_BUSY_WAIT_S = 120.0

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


_WORN_LOWEST_JS = """(function(){
    var fig = %(find)s;
    if (!fig) return null;
    var best = null;
    function scan(n, label) {
        var o = n.getObject();
        if (o && o.getCurrentShape()) {
            o.forceCacheUpdate(n, false);
            var g = o.getCachedGeom();
            if (g) {
                for (var i = 0, c = g.getNumVertices(); i < c; i++) {
                    var y = g.getVertex(i).y;
                    if (best === null || y < best.y) best = {y: y, node: label};
                }
            }
        }
        for (var k = 0; k < n.getNumNodeChildren(); k++) {
            var ch = n.getNodeChild(k);
            if (!ch.inherits("DzBone")) scan(ch, label);
        }
    }
    for (var i = 0; i < Scene.getNumNodes(); i++) {
        var n = Scene.getNode(i);
        if (!n || n === fig || n.inherits("DzBone") || typeof n.getFollowTarget !== "function") continue;
        var t = n.getFollowTarget();
        if (t && t.elementID === fig.elementID) scan(n, n.getLabel());
    }
    return best;
})()"""


def worn_lowest_point(scene: Any, figure: str) -> tuple[float, str] | None:
    """Lowest world height of what *figure* wears (clothing, shoes, hair that follow it), and the item's label.

    :func:`figure_vertices` holds the skin only, and heeled shoes reach
    several cm below it. ``None`` when the figure wears nothing with geometry.
    """
    from ._script_builder import ScriptBuilder

    node = scene.resolve_node(figure)
    result = scene._client.execute(_WORN_LOWEST_JS % {"find": ScriptBuilder.find_node_expr(node._identifier)}).value
    if not result:
        return None
    return float(result["y"]), str(result["node"])


_WORN_ITEMS_JS = """(function(){
    var fig = %(find)s;
    if (!fig) return null;
    var items = [];
    for (var i = 0; i < Scene.getNumNodes(); i++) {
        var n = Scene.getNode(i);
        if (!n || n === fig || n.inherits("DzBone") || typeof n.getFollowTarget !== "function") continue;
        if (typeof n.isVisible === "function" && !n.isVisible()) continue;
        var t = n.getFollowTarget();
        if (t && t.elementID === fig.elementID) items.push({id: n.elementID, label: n.getLabel()});
    }
    return items;
})()"""


def worn_vertices(scene: Any, figure: str) -> list[tuple[str, list[Point]]]:
    """World-space vertices of each visible item *figure* wears (clothing, shoes, hair that follow it), by label.

    Items are read by elementID with :func:`prop_vertices` (each with the
    nodes parented under it); items with no geometry are left out.
    """
    from ._script_builder import ScriptBuilder

    node = scene.resolve_node(figure)
    items = scene._client.execute(_WORN_ITEMS_JS % {"find": ScriptBuilder.find_node_expr(node._identifier)}).value
    out: list[tuple[str, list[Point]]] = []
    for item in items or ():
        try:
            out.append((str(item["label"]), prop_vertices(scene, str(item["id"]))))
        except ValueError:  # no geometry (a group, an empty follower)
            continue
    return out


def figure_vertices(scene: Any, figure: str, pelvis_bone: str = "pelvis") -> tuple[list[Point], Point]:
    """World-space figure vertices at the current frame, and the pelvis bone origin."""
    verts, bones = _figure_geometry(scene, figure, [pelvis_bone])
    return verts, bones[pelvis_bone]


def _figure_geometry(scene: Any, figure: str, bones: Sequence[str]) -> tuple[list[Point], dict[str, Point]]:
    """World-space figure vertices at the current frame, and the origins of *bones*."""
    frame = scene.frame
    frame = frame() if callable(frame) else frame
    result = scene._client.export_geometry_frames([int(frame)], node=figure, bones=list(bones))
    return list(result.vertices[0]), {b: tuple(result.bone(b)[0]) for b in bones}  # type: ignore[misc]


def _seat_bones(scene: Any, figure: str) -> tuple[str, tuple[str, str] | None]:
    """The bone the sit recipe's ``pelvis`` anchor puts on the seat point, and the hip joints.

    The pelvis bone is the rig profile's ``pelvis`` anchor, which on Genesis
    figures is the ``hip`` bone, about 2 cm below the ``pelvis`` bone:
    measuring the wrong one floats the figure that much above the seat. The
    hip joints are its ``l_hip``/``r_hip`` anchors (the thighs' origins),
    for :func:`body_yaw`; ``None`` when the profile has none.
    """
    from ._interaction_profile import _lookup_rig_profile, build_rig_profiles_from_snapshot

    snapshot = getattr(scene, "scene_snapshot", None)
    if snapshot is None:
        return "pelvis", None
    profile = _lookup_rig_profile(build_rig_profiles_from_snapshot(snapshot()), figure)
    if profile is None:
        raise ValueError(f"figure {figure!r} not found")
    left, right = profile.anchor_or_bone("l_hip"), profile.anchor_or_bone("r_hip")
    return profile.anchor_or_bone("pelvis") or "pelvis", (left, right) if left and right else None


#: :func:`drape_seated`: the seated figure starts this many cm above where it sits.
DRAPE_LIFT_CM = 25.0

#: :func:`drape_seated`: frames over which the figure is lowered onto the seat.
DRAPE_FRAMES = 30

#: Seconds :func:`drape_seated` waits for the simulation.
DRAPE_TIMEOUT_S = 600.0

# The Simulation Settings drape_seated changes, put back afterwards.
_DRAPE_SETTINGS = ("Frames To Simulate", "Simulation Range", "Start Bones From Memorized Pose")


@dataclass(frozen=True)
class DrapeResult:
    """What :func:`drape_seated` simulated.

    Attributes:
        items: The figure's dForce items that were simulated. Empty when it
            wears none (or only frozen ones): nothing was simulated then.
        held: Other figures' dForce items, frozen during the simulation and
            released afterwards, so they keep their shape.
        skipped: The figure's own frozen dForce items, left as they are.
        frame: The frame that shows the drape, where the timeline is left;
            ``None`` when nothing was simulated.
        lift: Start height above the seat, in cm.
        frames: Frames over which the figure was lowered.
    """

    figure: str
    items: list[str]
    held: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    frame: int | None = None
    lift: float = DRAPE_LIFT_CM
    frames: int = DRAPE_FRAMES

    @property
    def simulated(self) -> bool:
        return bool(self.items)

    def warning(self) -> str | None:
        """Why nothing was draped, or ``None`` when something was."""
        if self.items:
            return None
        frozen = f" ({', '.join(self.skipped)} frozen: unfreeze to drape)" if self.skipped else ""
        return f"drape_dforce: {self.figure!r} wears no unfrozen dForce item{frozen}, so nothing was simulated"

    def to_dict(self) -> dict:
        return {
            "simulated": self.simulated,
            "items": list(self.items),
            "held": list(self.held),
            "skipped": list(self.skipped),
            "frame": self.frame,
            "lift": self.lift,
            "frames": self.frames,
        }


# The figure's dForce items, everyone else's, and the figure's Y translation.
_DRAPE_SCAN_JS = """(function(){
    var fig = %(find)s;
    if (!fig) return null;
    %(is_dforce)s
    function dforceMods(n) {
        var obj = typeof n.getObject === "function" ? n.getObject() : null;
        var shape = obj && obj.getCurrentShape ? obj.getCurrentShape() : null;
        var hosts = [n, obj, shape], out = [];
        for (var h = 0; h < hosts.length; h++) {
            var host = hosts[h];
            if (!host || typeof host.getNumModifiers !== "function") continue;
            for (var i = 0; i < host.getNumModifiers(); i++)
                if (_isDForce(host.getModifier(i))) out.push(host.getModifier(i));
        }
        return out;
    }
    var own = [], others = [];
    for (var i = 0; i < Scene.getNumNodes(); i++) {
        var n = Scene.getNode(i);
        if (!n || n === fig || n.inherits("DzBone")) continue;
        var mods = dforceMods(n);
        if (!mods.length) continue;
        var frozen = true;
        for (var m = 0; m < mods.length; m++) {
            var p = mods[m].findPropertyByLabel("Freeze Simulation");
            if (!p || !p.getValue()) frozen = false;
        }
        var t = typeof n.getFollowTarget === "function" ? n.getFollowTarget() : null;
        var mine = !!t && t.elementID === fig.elementID;
        (mine ? own : others).push({id: n.elementID, label: n.getLabel(), frozen: frozen});
    }
    var y = fig.getYPosControl(), keys = [];
    for (var k = 0; k < y.getNumKeys(); k++) keys.push([y.getKeyTime(k).valueOf(), y.getKeyValue(k)]);
    return {own: own, others: others, y: y.getValue(), y_keys: keys};
})()"""

_DRAPE_FREEZE_JS = """(function(){
    var ids = %(ids)s, n = 0;
    %(is_dforce)s
    for (var i = 0; i < ids.length; i++) {
        var node = Scene.findNodeByElementID(ids[i]);
        if (!node) continue;
        var obj = node.getObject ? node.getObject() : null;
        var shape = obj && obj.getCurrentShape ? obj.getCurrentShape() : null;
        var hosts = [node, obj, shape];
        for (var h = 0; h < hosts.length; h++) {
            var host = hosts[h];
            if (!host || typeof host.getNumModifiers !== "function") continue;
            for (var j = 0; j < host.getNumModifiers(); j++) {
                var mod = host.getModifier(j);
                if (!_isDForce(mod)) continue;
                var p = mod.findPropertyByLabel("Freeze Simulation");
                if (p) { p.setValue(%(on)s); n++; }
            }
        }
    }
    return n;
})()"""

# Key the figure's Y translation: lifted at frame 0, seated at the last frame.
# Studio keeps a static key on every transform (a lone key is no animation):
# replace it, so it cannot bend the curve, and put it back afterwards.
_DRAPE_KEYS_JS = """(function(){
    var fig = %(find)s;
    if (!fig) return false;
    var st = Scene.getTimeStep(), y = fig.getYPosControl();
    y.deleteAllKeys();
    y.setValue(0 * st, %(top)s);
    y.setValue(%(frames)d * st, %(seated)s);
    return true;
})()"""

_DRAPE_UNKEY_JS = """(function(){
    var fig = %(find)s;
    if (!fig) return false;
    var y = fig.getYPosControl(), keys = %(keys)s;
    y.deleteAllKeys();
    for (var i = 0; i < keys.length; i++) y.setValue(keys[i][0], keys[i][1]);
    if (!keys.length) y.setValue(%(seated)s);
    return true;
})()"""


def _is_dforce_js() -> str:
    from ._dforce import DFORCE_FIND_JS

    # Only _isDForce: the rest of DFORCE_FIND_JS needs a _node in scope.
    start = DFORCE_FIND_JS.index("function _isDForce")
    end = DFORCE_FIND_JS.index("function _hosts")
    return DFORCE_FIND_JS[start:end]


def _drape_scan(scene: Any, figure: str) -> dict:
    from ._script_builder import ScriptBuilder

    node = scene.resolve_node(figure)
    find = ScriptBuilder.find_node_expr(node._identifier)
    scan = scene._client.execute(_DRAPE_SCAN_JS % {"find": find, "is_dforce": _is_dforce_js()}).value
    if not scan:
        raise ValueError(f"figure {figure!r} not found")
    scan["find"] = find
    return scan


def _check_drape_args(lift: Any, frames: Any) -> None:
    if not (isinstance(lift, (int, float)) and not isinstance(lift, bool) and math.isfinite(lift) and lift > 0):
        raise ValueError(f"lift must be a positive number of cm, got {lift!r}")
    if not (isinstance(frames, int) and not isinstance(frames, bool) and frames >= 1):
        raise ValueError(f"frames must be an int of at least 1, got {frames!r}")


def _check_drape_figure(scan: dict, figure: str) -> None:
    """Refuse a figure whose Y translation is animated, when it has something to drape.

    One key is no animation: Studio keeps a static key on every transform.
    """
    if not any(not item.get("frozen") for item in scan.get("own") or ()):
        return
    keys = scan.get("y_keys") or []
    if len(keys) > 1:
        raise ValueError(f"drape_dforce animates {figure!r}'s Y translation, which already has "
                         f"{len(keys)} keyframes: remove them first")


def _set_dforce_frozen(scene: Any, ids: Sequence[Any], on: bool) -> None:
    if ids:
        scene._client.execute(_DRAPE_FREEZE_JS % {
            "ids": "[" + ",".join(str(int(i)) for i in ids) + "]",
            "on": "true" if on else "false",
            "is_dforce": _is_dforce_js(),
        })


def drape_seated(
    scene: Any,
    figure: str,
    *,
    lift: float = DRAPE_LIFT_CM,
    frames: int = DRAPE_FRAMES,
    timeout: float = DRAPE_TIMEOUT_S,
) -> DrapeResult:
    """Drape a seated figure's dForce clothing over the seat with an animated lift.

    A dForce skirt on a figure moved onto a sofa stays shaped around the hips
    and goes through the cushion, and simulating only the current frame makes
    it worse: the cloth starts inside the collider and falls through. This
    lowers the figure onto the seat instead, as Studio users do:

    1. Freeze the dForce items of every other figure, so they keep their shape.
    2. Key the figure's Y translation *lift* cm higher at frame 0 and where it
       sits now at frame *frames*.
    3. Simulate frames ``0..frames`` (Frames To Simulate: Animated (Custom))
       with Start Bones From Memorized Pose off, so the pose stays as it is.
    4. Put the figure's own key back (it stays where it sits), put back the
       Simulation Settings and release the frozen items, and leave the
       timeline on frame *frames*, which shows the drape.

    Only that frame shows the draped cloth: earlier frames show it falling.
    Render or freeze the result there. Live (Studio 6.26, Alice on a sofa): a
    skirt 6.8 cm into the cushion came to rest 0.24 cm in, with no vertex
    deeper than 1 cm.

    Args:
        scene: A :class:`~dazpy.DazScene`.
        figure: Label of a figure already seated (:func:`sit_on`).
        lift: Start height above the seat, in cm.
        frames: Frames over which the figure is lowered (at least 1).
        timeout: Seconds to wait for the simulation.

    Returns:
        A :class:`DrapeResult`; ``items`` is empty, and nothing changed, when
        the figure wears no unfrozen dForce item.

    Raises:
        ValueError: *lift* or *frames* is out of range, or the figure's Y
            translation is already animated.
        :class:`~dazpy.exceptions.ScriptRuntimeError`: The simulation failed
            (the keys, settings and frozen items are put back first).
    """
    _check_drape_args(lift, frames)
    from ._script_builder import ScriptBuilder

    scan = _drape_scan(scene, figure)
    items = [item for item in scan.get("own") or () if not item.get("frozen")]
    skipped = [str(item["label"]) for item in scan.get("own") or () if item.get("frozen")]
    if not items:
        return DrapeResult(figure=figure, items=[], skipped=skipped, lift=float(lift), frames=frames)
    _check_drape_figure(scan, figure)
    hold = [item for item in scan.get("others") or () if not item.get("frozen")]
    hold_ids = [item["id"] for item in hold]
    seated = float(scan["y"])
    saved = scene.get_dforce_settings()
    restore = {key: saved[key] for key in _DRAPE_SETTINGS if key in saved}
    find = scan["find"]
    _set_dforce_frozen(scene, hold_ids, True)
    try:
        scene._client.execute(_DRAPE_KEYS_JS % {"find": find, "frames": frames,
                                                "top": ScriptBuilder.js_num(seated + lift),
                                                "seated": ScriptBuilder.js_num(seated)})
        try:
            scene.run_dforce_simulation(memorized_pose=False, frames=(0, frames), timeout=timeout)
        finally:
            keys = ScriptBuilder.to_js([[float(t), float(v)] for t, v in scan.get("y_keys") or []])
            scene._client.execute(_DRAPE_UNKEY_JS % {"find": find, "keys": keys,
                                                     "seated": ScriptBuilder.js_num(seated)})
    finally:
        try:
            if restore:
                scene.set_dforce_settings(restore)
        finally:
            _set_dforce_frozen(scene, hold_ids, False)
    scene.set_frame(frames)
    return DrapeResult(figure=figure, items=[str(item["label"]) for item in items],
                       held=[str(item["label"]) for item in hold], skipped=skipped,
                       frame=frames, lift=float(lift), frames=frames)


def sit_on(
    scene: Any,
    figure: str,
    prop: str,
    *,
    footprint: tuple[float, float, float, float] | None = None,
    turn: bool = True,
    seat: int | None = None,
    near: tuple[float, float] | None = None,
    max_gap: float = MAX_PELVIS_GAP_CM,
    max_penetration: float = MAX_PENETRATION_CM,
    floor: float | None = None,
    include_clothing: bool = False,
    drape_dforce: bool = False,
    drape_lift: float = DRAPE_LIFT_CM,
    drape_frames: int = DRAPE_FRAMES,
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
    4. Measure the result with :func:`fit_check`, and check that the
       figure and what it wears stay above the floor: this moves the
       pelvis, not the legs, so heels under legs longer than the seat is high
       go through it. That is reported in ``fit.floor_gap`` and
       :attr:`SitResult.warnings`, not fixed and not counted in ``passed``.
       With *include_clothing*, what the figure wears is checked against
       the seat too (:func:`merge_worn_fit`). With *drape_dforce*, its
       dForce clothing is first draped over the seat
       (:func:`drape_seated`) and then checked the same way.

    Calls retry a busy Studio for up to :data:`SIT_BUSY_WAIT_S` seconds
    (:meth:`~dazpy.DazClient.waiting_out_busy`).

    Args:
        scene: A :class:`~dazpy.DazScene`.
        figure: Figure label.
        prop: Label or name of the chair, sofa, bed or other support.
        footprint: Restrict the seat search to ``(min_x, min_z, max_x, max_z)``.
        turn: Let the figure turn (Y rotation). ``False`` keeps its facing.
        seat: Seat index on a sofa, bench or bed side, from the seated
            figure's left (0); negative counts from its right. Default: the
            seat nearest the middle (see :meth:`SeatSurface.seats`).
        near: Floor point ``(x, z)`` in world cm to sit nearest.
        max_gap: fit_check gap limit, in cm.
        max_penetration: fit_check penetration limit, in cm.
        floor: Floor height for the feet check. Default: the prop's bottom
            (:attr:`SeatSurface.prop_bottom`), where it stands.
        include_clothing: Also check the visible items the figure wears
            (:func:`worn_vertices`) for penetration into the seat and the
            rest of the prop, so a thick coat, skirt or gown sinking into
            the cushion fails the check; ``fit.penetrating_node`` and
            ``fit.obstacle_node`` name the worst item. The placement is
            still planned on the skin. Off by default: fitted clothes stay
            within the limit, and reading every item costs a call per
            20,000 vertices. Long hair through a backrest counts as an
            obstacle too.
        drape_dforce: After seating, simulate the figure's dForce clothing
            with an animated lift (:func:`drape_seated`) so a skirt or gown
            rests on the seat instead of going through it, then check the
            clothing (implies *include_clothing*). Other figures' dForce
            items are frozen meanwhile; the timeline is left on frame
            *drape_frames*, the one that shows the drape. ``result.drape``
            says what was simulated. Off by default: a simulation takes
            seconds to minutes.
        drape_lift: Start height above the seat for the drape, in cm.
        drape_frames: Frames over which the figure is lowered for the drape.

    Raises:
        ValueError: The prop has no surface wide enough to sit on, the figure
            is not in a sitting pose or has no skin under its pelvis to sit
            with, *seat* is out of range, or (with *drape_dforce*) the
            drape settings are out of range or the figure's Y translation is
            already animated.
        :class:`~dazpy.exceptions.ScriptRuntimeError`: The drape simulation
            failed; the figure is seated, but not draped.
    """
    patient = getattr(scene._client, "waiting_out_busy", None)
    with patient(SIT_BUSY_WAIT_S) if patient is not None else contextlib.nullcontext():
        return _sit_on(scene, figure, prop, footprint=footprint, turn=turn, seat=seat, near=near,
                       max_gap=max_gap, max_penetration=max_penetration, floor=floor,
                       include_clothing=include_clothing, drape_dforce=drape_dforce,
                       drape_lift=drape_lift, drape_frames=drape_frames)


def _sit_on(
    scene: Any,
    figure: str,
    prop: str,
    *,
    footprint: tuple[float, float, float, float] | None,
    turn: bool,
    seat: int | None,
    near: tuple[float, float] | None,
    max_gap: float,
    max_penetration: float,
    floor: float | None = None,
    include_clothing: bool = False,
    drape_dforce: bool = False,
    drape_lift: float = DRAPE_LIFT_CM,
    drape_frames: int = DRAPE_FRAMES,
) -> SitResult:
    from ._interaction_recipes import build_sit_recipe

    if drape_dforce:
        # Refuse before anything moves: the drape keys the figure's Y translation.
        _check_drape_args(drape_lift, drape_frames)
        _check_drape_figure(_drape_scan(scene, figure), figure)
        include_clothing = True
    prop_yaw = _world_yaw(scene.resolve_node(prop))
    surface = find_seat_surface(prop_vertices(scene, prop), footprint=footprint, yaw=prop_yaw)
    if surface is None:
        raise ValueError(f"no seat surface found on {prop!r}: no flat band wide enough to sit on")
    pelvis_bone, hips = _seat_bones(scene, figure)
    skeleton = scene.find_skeleton_by_label(figure)
    rx, root_yaw, rz = skeleton.local_euler or (0.0, 0.0, 0.0)
    verts, bones = _figure_geometry(scene, figure, [pelvis_bone, *(hips or ())])
    pelvis = bones[pelvis_bone]
    # Plan with the body's facing, not the root's: a pose can turn the hips
    # away from the root, and the root is then turned by the difference.
    facing = body_yaw(bones[hips[0]], bones[hips[1]]) if hips else None
    if facing is None:
        facing = root_yaw
    plans = plan_sit(surface, verts, pelvis, figure_yaw=facing, prop_yaw=prop_yaw, turn=turn,
                     seat=seat, near=near, max_gap=max_gap, max_penetration=max_penetration)
    if not plans:
        raise ValueError(f"cannot seat {figure!r} on {prop!r}: no skin under the {pelvis_bone!r} bone, "
                         "or the pelvis cannot be placed over the seat")
    plan = plans[0]
    if surface.back_direction is not None:
        surface = replace(surface, back_direction=snap_direction(surface.back_direction, prop_yaw))
    new_root = root_yaw + (plan.yaw_degrees - facing)
    if _angle_between(new_root, root_yaw) > 1e-6:
        skeleton.set_rotation(rx, new_root, rz)
    interaction = scene.apply_interaction_recipe(build_sit_recipe(figure, seat_point=plan.seat_point))
    drape = drape_seated(scene, figure, lift=drape_lift, frames=drape_frames) if drape_dforce else None
    verts, pelvis = figure_vertices(scene, figure, pelvis_bone)
    if floor is None:
        floor = surface.prop_bottom
    fit = fit_check(verts, pelvis, surface, max_gap=max_gap, max_penetration=max_penetration, floor=floor,
                    forward=plan.forward)
    if include_clothing:
        worn = [(label, fit_check(item, pelvis, surface, max_gap=max_gap, max_penetration=max_penetration,
                                  forward=plan.forward))
                for label, item in worn_vertices(scene, figure)]
        fit = merge_worn_fit(fit, figure, worn)
    floor_gap = fit.floor_gap
    if floor_gap is not None:
        fit = replace(fit, lowest_node=figure)
        lowest = worn_lowest_point(scene, figure)
        if lowest is not None and floor is not None and lowest[0] - floor < floor_gap:
            fit = replace(fit, floor_gap=lowest[0] - floor, lowest_node=lowest[1])
    return SitResult(figure=figure, prop=prop, surface=surface, plan=plan, fit=fit, plans=plans,
                     interaction=interaction, root_yaw=new_root, drape=drape)


__all__ = [
    "DrapeResult",
    "FitCheck",
    "Seat",
    "SeatSurface",
    "SitPlan",
    "SitResult",
    "figure_vertices",
    "body_yaw",
    "drape_seated",
    "find_seat_surface",
    "fit_check",
    "merge_worn_fit",
    "pelvis_clearance",
    "plan_sit",
    "prop_vertices",
    "rear_reach",
    "rest_height",
    "settle_lift",
    "sit_on",
    "overhang_reach",
    "snap_direction",
    "worn_lowest_point",
    "worn_vertices",
]
