"""Crowd placement math: focus zones, Poisson-disk scatter and camera-facing yaw.

Everything here is pure Python and runs without DAZ Studio. It plans where
background figures go; putting them in the scene is the caller's job.

* **Focus zones** -- :func:`focus_zones` splits the ground by the camera's
  depth of field (:func:`~dazpy.shot_library.depth_of_field_limits`, the
  same 0.03 mm circle of confusion the shot library uses) into a *sharp*
  zone, where only real figures will hold up, and a *blurred* band, where
  flat billboard cards or impostors pass.
* **Scatter** -- :func:`scatter` is a seeded 2D Poisson-disk sampler
  (Bridson) over a :class:`Region` (box or polygon on the ground) with a
  minimum spacing, an optional count or density, and :class:`KeepOut`
  circles around hero figures and furniture.
* **Facing** -- :func:`facing_yaw` turns a figure or card toward the camera
  around Y; :func:`clamped_yaw` limits that turn to +/- *max_deg* around
  the card's own base heading so a crowd does not stare into the lens.

Ground points are ``(x, z)`` pairs. Units are DAZ native: centimetres, Y-up,
degrees. Yaw 0 faces +Z (where Genesis figures face) and 90 faces +X, the
same convention as ``YRotate``.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from collections.abc import Iterable, Sequence
from typing import Literal

from .math3 import BoundingBox, Vec3
from .shot_library import CIRCLE_OF_CONFUSION_MM, depth_of_field_limits

__all__ = [
    "Point2",
    "Region",
    "KeepOut",
    "FocusZones",
    "focus_zones",
    "scatter",
    "facing_yaw",
    "clamped_yaw",
    "wrap_degrees",
    "DEFAULT_FIGURE_HEIGHT_CM",
    "DEFAULT_CLAMP_DEG",
]

#: A point on the ground: ``(x, z)`` in centimetres.
Point2 = tuple[float, float]

#: Height of a standing adult figure (cm); a figure counts as blurred only
#: when its whole height lies outside the sharp range.
DEFAULT_FIGURE_HEIGHT_CM = 180.0

#: Default +/- limit for :func:`clamped_yaw` (degrees).
DEFAULT_CLAMP_DEG = 25.0

Zone = Literal["sharp", "blurred"]


def _xz(p: Point2 | Vec3 | Sequence[float]) -> Point2:
    if isinstance(p, Vec3):
        return (p.x, p.z)
    if len(p) != 2:
        raise ValueError(f"expected an (x, z) pair or a Vec3, got {p!r}")
    return (float(p[0]), float(p[1]))


# ---- regions ---------------------------------------------------------------

@dataclass(frozen=True)
class Region:
    """A simple polygon on the ground (``(x, z)`` vertices, either winding).

    Build one with :meth:`box`, :meth:`polygon` or :meth:`from_bounding_box`.
    """

    vertices: tuple[Point2, ...]

    def __post_init__(self) -> None:
        if len(self.vertices) < 3:
            raise ValueError("a region needs at least 3 vertices")
        if self.area <= 0.0:
            raise ValueError("a region must have a non-zero area")

    @classmethod
    def box(cls, min_x: float, min_z: float, max_x: float, max_z: float) -> Region:
        """Axis-aligned rectangle from ``(min_x, min_z)`` to ``(max_x, max_z)``."""
        if max_x <= min_x or max_z <= min_z:
            raise ValueError("box needs max_x > min_x and max_z > min_z")
        return cls(((min_x, min_z), (max_x, min_z), (max_x, max_z), (min_x, max_z)))

    @classmethod
    def polygon(cls, points: Iterable[Point2 | Vec3 | Sequence[float]]) -> Region:
        """Polygon from ``(x, z)`` pairs or :class:`~dazpy.math3.Vec3` (y is ignored)."""
        return cls(tuple(_xz(p) for p in points))

    @classmethod
    def from_bounding_box(cls, bbox: BoundingBox) -> Region:
        """The X/Z footprint of a bounding box, e.g. a ground node's ``bounding_box()``."""
        return cls.box(bbox.min.x, bbox.min.z, bbox.max.x, bbox.max.z)

    @property
    def area(self) -> float:
        """Area in cm² (shoelace formula)."""
        v = self.vertices
        s = 0.0
        for i, (x0, z0) in enumerate(v):
            x1, z1 = v[(i + 1) % len(v)]
            s += x0 * z1 - x1 * z0
        return abs(s) / 2.0

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """``(min_x, min_z, max_x, max_z)``."""
        xs = [p[0] for p in self.vertices]
        zs = [p[1] for p in self.vertices]
        return min(xs), min(zs), max(xs), max(zs)

    def contains(self, point: Point2 | Vec3) -> bool:
        """Whether *point* is inside the polygon (even-odd rule)."""
        x, z = _xz(point)
        inside = False
        v = self.vertices
        j = len(v) - 1
        for i in range(len(v)):
            xi, zi = v[i]
            xj, zj = v[j]
            if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
                inside = not inside
            j = i
        return inside


@dataclass(frozen=True)
class KeepOut:
    """No scattered point lands closer than *radius* (cm) to *center* ``(x, z)``."""

    center: Point2
    radius: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "center", _xz(self.center))
        if self.radius < 0:
            raise ValueError("keep-out radius must be >= 0")

    def blocks(self, point: Point2) -> bool:
        return math.dist(self.center, point) < self.radius


# ---- focus zones -----------------------------------------------------------

@dataclass(frozen=True)
class FocusZones:
    """The camera's sharp range projected onto the ground.

    *near* and *far* are depths (cm) along the camera's view axis; *far* is
    ``None`` when the lens is focused at or past the hyperfocal distance, so
    nothing beyond the near limit blurs. Build one with :func:`focus_zones`.
    """

    camera: Vec3
    forward: Vec3
    near: float
    far: float | None
    figure_height: float = DEFAULT_FIGURE_HEIGHT_CM
    ground_y: float = 0.0

    def depth(self, point: Point2 | Vec3, height: float = 0.0) -> float:
        """Depth (cm) of the ground point *point*, raised by *height*, along the view axis."""
        x, z = _xz(point)
        return (Vec3(x, self.ground_y + height, z) - self.camera).dot(self.forward)

    def depth_span(self, point: Point2 | Vec3) -> tuple[float, float]:
        """``(min, max)`` depth of a figure standing at *point* (feet to top of head)."""
        a = self.depth(point, 0.0)
        b = self.depth(point, self.figure_height)
        return (a, b) if a <= b else (b, a)

    def classify(self, point: Point2 | Vec3) -> Zone:
        """``"blurred"`` when the whole figure at *point* is outside the sharp range, else ``"sharp"``.

        Points behind the camera count as blurred: they are off screen.
        """
        lo, hi = self.depth_span(point)
        if hi < self.near:
            return "blurred"
        if self.far is not None and lo > self.far:
            return "blurred"
        return "sharp"

    def is_sharp(self, point: Point2 | Vec3) -> bool:
        return self.classify(point) == "sharp"

    def split(self, points: Iterable[Point2 | Vec3]) -> tuple[list[Point2], list[Point2]]:
        """``(sharp, blurred)`` lists of ``(x, z)`` points, input order kept."""
        sharp: list[Point2] = []
        blurred: list[Point2] = []
        for p in points:
            q = _xz(p)
            (sharp if self.is_sharp(q) else blurred).append(q)
        return sharp, blurred


def focus_zones(camera_position: Vec3, aim: Vec3, *, focal_length: float, f_stop: float,
                focal_distance: float, coc_mm: float = CIRCLE_OF_CONFUSION_MM,
                margin_cm: float = 0.0, figure_height_cm: float = DEFAULT_FIGURE_HEIGHT_CM,
                ground_y: float = 0.0) -> FocusZones:
    """Split the ground into sharp and blurred zones for a camera.

    Args:
        camera_position: Camera position (cm).
        aim: Any point on the camera's view axis, such as its focus point
            (:func:`~dazpy.shot_library.aim_from_rotation` gives one from a
            rotation).
        focal_length: Lens focal length (mm).
        f_stop: Aperture.
        focal_distance: Focus distance (cm).
        coc_mm: Circle of confusion (mm); defaults to the shot library's 0.03.
        margin_cm: Widens the sharp range by this much on each side, so
            cards stay a safe distance from where blur starts.
        figure_height_cm: Height a standing figure spans; it is blurred only
            if all of it lies outside the sharp range.
        ground_y: Height of the ground plane (cm).

    Raises:
        ValueError: if the lens values are not positive, *margin_cm* is
            negative, or *aim* coincides with *camera_position*.
    """
    if margin_cm < 0:
        raise ValueError("margin_cm must be >= 0")
    axis = aim - camera_position
    if axis.length() < 1e-9:
        raise ValueError("aim must differ from camera_position")
    near, far = depth_of_field_limits(focal_length, f_stop, focal_distance, coc_mm=coc_mm)
    return FocusZones(
        camera=camera_position,
        forward=axis.normalize(),
        near=max(0.0, near - margin_cm),
        far=None if far is None else far + margin_cm,
        figure_height=figure_height_cm,
        ground_y=ground_y,
    )


# ---- Poisson-disk scatter --------------------------------------------------

def scatter(region: Region, *, min_spacing: float, seed: int = 0, count: int | None = None,
            density: float | None = None, keep_out: Iterable[KeepOut] = (),
            attempts: int = 30) -> list[Point2]:
    """Seeded Poisson-disk sample of ground points inside *region*.

    Every two points are at least *min_spacing* apart, and no point is
    inside a :class:`KeepOut` circle. The same arguments always return the
    same points.

    Args:
        region: Where to scatter.
        min_spacing: Minimum distance between points (cm), e.g. 60 for
            shoulder-to-shoulder standing figures.
        seed: Random seed.
        count: Return at most this many points.
        density: Or: figures per square metre; asks for ``density × area``
            points. Give *count* or *density*, not both. Without either the
            region is filled as densely as the spacing allows.
        keep_out: Circles around hero figures and furniture.
        attempts: Candidates tried around each point before it is retired
            (Bridson's *k*); higher packs tighter and runs slower.

    Returns:
        ``(x, z)`` points. Fewer than asked for when the spacing and
        keep-outs leave no more room.
    """
    if min_spacing <= 0:
        raise ValueError("min_spacing must be > 0")
    if count is not None and density is not None:
        raise ValueError("give count or density, not both")
    if count is not None and count < 0:
        raise ValueError("count must be >= 0")
    if density is not None:
        if density < 0:
            raise ValueError("density must be >= 0")
        count = int(round(density * region.area / 10_000.0))
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    if count == 0:
        return []

    blockers = tuple(keep_out)
    rng = random.Random(seed)
    min_x, min_z, max_x, max_z = region.bounds
    cell = min_spacing / math.sqrt(2.0)
    cols = max(1, int(math.ceil((max_x - min_x) / cell)))
    rows = max(1, int(math.ceil((max_z - min_z) / cell)))
    grid: dict[tuple[int, int], Point2] = {}
    points: list[Point2] = []
    active: list[Point2] = []
    r2 = min_spacing * min_spacing

    def cell_of(p: Point2) -> tuple[int, int]:
        return (min(cols - 1, int((p[0] - min_x) / cell)), min(rows - 1, int((p[1] - min_z) / cell)))

    def fits(p: Point2) -> bool:
        if not (min_x <= p[0] <= max_x and min_z <= p[1] <= max_z) or not region.contains(p):
            return False
        if any(k.blocks(p) for k in blockers):
            return False
        cx, cz = cell_of(p)
        for i in range(cx - 2, cx + 3):
            for j in range(cz - 2, cz + 3):
                q = grid.get((i, j))
                if q is not None and (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 < r2:
                    return False
        return True

    def add(p: Point2) -> None:
        grid[cell_of(p)] = p
        points.append(p)
        active.append(p)

    # Random darts start (and restart) the growth, so parts of the region
    # cut off from the first point by keep-outs still get filled.
    darts = attempts * 10
    while True:
        seeded = False
        for _ in range(darts):
            p = (rng.uniform(min_x, max_x), rng.uniform(min_z, max_z))
            if fits(p):
                add(p)
                seeded = True
                break
        if not seeded:
            break
        while active:
            idx = rng.randrange(len(active))
            base = active[idx]
            for _ in range(attempts):
                ang = rng.uniform(0.0, 2.0 * math.pi)
                rad = min_spacing * math.sqrt(rng.uniform(1.0, 4.0))  # uniform over the annulus
                p = (base[0] + rad * math.cos(ang), base[1] + rad * math.sin(ang))
                if fits(p):
                    add(p)
                    break
            else:
                active[idx] = active[-1]
                active.pop()

    if count is not None and count < len(points):
        # Growth order clusters around the start; a shuffle spreads the subset.
        rng.shuffle(points)
        points = points[:count]
    return points


# ---- facing ----------------------------------------------------------------

def wrap_degrees(angle: float) -> float:
    """*angle* wrapped into ``[-180, 180)``."""
    a = math.fmod(angle + 180.0, 360.0)
    return (a + 360.0 if a < 0 else a) - 180.0


def facing_yaw(position: Point2 | Vec3, target: Point2 | Vec3) -> float:
    """Yaw (degrees, ``YRotate``) that turns a figure at *position* to face *target*.

    ``atan2(dx, dz)``: 0 faces +Z, 90 faces +X. A target directly above or
    on the position gives 0.
    """
    px, pz = _xz(position)
    tx, tz = _xz(target)
    dx, dz = tx - px, tz - pz
    if dx == 0.0 and dz == 0.0:
        return 0.0
    return math.degrees(math.atan2(dx, dz))


def clamped_yaw(position: Point2 | Vec3, target: Point2 | Vec3, base_heading: float, *,
                max_deg: float | None = DEFAULT_CLAMP_DEG) -> float:
    """Turn toward *target*, but at most *max_deg* away from *base_heading* (degrees).

    The result is ``base_heading + clamp(turn, -max_deg, max_deg)``, where
    *turn* is the shortest signed turn from the base heading to
    :func:`facing_yaw`; it is wrapped into ``[-180, 180)``. ``max_deg=None``
    turns all the way.
    """
    if max_deg is not None and max_deg < 0:
        raise ValueError("max_deg must be >= 0")
    turn = wrap_degrees(facing_yaw(position, target) - base_heading)
    if max_deg is not None:
        turn = max(-max_deg, min(max_deg, turn))
    return wrap_degrees(base_heading + turn)
