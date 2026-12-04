"""Billboard cards and Iray impostor baking for background crowds (dhu.9).

A *billboard* is a one-face quad (feet at its origin, facing +Z) with an Iray
Uber material whose Base Color and Cutout Opacity read the same RGBA image, so
the card shows a cut-out picture. An *impostor bake* renders a posed figure
with Iray on a transparent background from 1, 4 or 8 angles; each tile can
then be bound to a billboard and the source figure removed.

Bakes go through Iray (:func:`dazpy.render`), not
:meth:`DazViewport.capture_sprite`: an OpenGL capture with an rembg cutout
looks wrong next to Iray-rendered heroes.

Units are DAZ native (cm, Y-up, degrees). Tile angle 0 is the figure seen
from its front (+Z), 90 from its +X side, the same azimuth convention as
:mod:`dazpy.crowd`.

Built on these live-confirmed facts (Studio 4.24): ``new DzUberIrayMaterial()``
plus ``DzShape.addMaterial`` makes a genuine Iray Uber surface with no dialog;
``new DzFacetMesh`` + ``DzUVSet`` + ``DzFacetShape.setFacetMesh`` builds a
mesh node from script; Iray PNG output keeps alpha where the dome is not
drawn. ``Scene.addNode`` from a script leaves no undo item, so remove cards
explicitly (keep a crowd under one group node).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._node import DazNode, NodeIdentifier
from ._render_api import render
from ._script_builder import ScriptBuilder
from .exceptions import DazError
from .math3 import BoundingBox, Vec3

if TYPE_CHECKING:
    from ._client import DazClient

__all__ = [
    "VALID_ANGLE_COUNTS",
    "BAKE_FOCAL_LENGTH_MM",
    "ImpostorFrame",
    "ImpostorBake",
    "impostor_frame",
    "tile_angles",
    "tile_filename",
    "pick_tile",
    "create_billboard",
    "bake_impostor",
]

#: Angle counts a bake accepts.
VALID_ANGLE_COUNTS = (1, 4, 8)

#: Long lens for bakes: near-orthographic, so a card reads the same at any
#: distance. Studio's Frame Width spans the frame height (see
#: :func:`dazpy.shots.framing_distance`).
BAKE_FOCAL_LENGTH_MM = 200.0

_BAKE_CAMERA = "Impostor Bake Camera"


# ── pure planning ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ImpostorFrame:
    """The card every tile of one bake shares.

    Attributes:
        width_cm: Card width (the widest the figure gets over the baked angles).
        height_cm: Card height; the feet sit on the bottom edge.
        aim: Point the bake camera looks at (card centre, at the figure).
    """

    width_cm: float
    height_cm: float
    aim: Vec3

    @property
    def aspect(self) -> float:
        """Width / height."""
        return self.width_cm / self.height_cm

    def camera_position(self, angle_deg: float, focal_length_mm: float,
                        frame_width_mm: float) -> Vec3:
        """Bake camera position for tile *angle_deg*, level with :attr:`aim`."""
        distance = self.height_cm * focal_length_mm / frame_width_mm
        rad = math.radians(angle_deg)
        return Vec3(self.aim.x + distance * math.sin(rad), self.aim.y,
                    self.aim.z + distance * math.cos(rad))

    def pixel_size(self, height_px: int) -> tuple[int, int]:
        """Image ``(width, height)`` in pixels for a tile *height_px* tall."""
        return max(1, round(height_px * self.aspect)), int(height_px)


def impostor_frame(box: BoundingBox, angles: int = 1, margin: float = 0.05) -> ImpostorFrame:
    """Card size and aim point for baking the contents of *box*.

    One angle frames the front width (X extent); 4 or 8 angles frame the
    footprint diagonal so every tile fits the same card. *margin* is added
    to the width and to the top; the feet stay on the bottom edge.
    """
    if angles not in VALID_ANGLE_COUNTS:
        raise ValueError(f"angles must be one of {VALID_ANGLE_COUNTS}; got {angles}")
    size_x = box.max.x - box.min.x
    size_z = box.max.z - box.min.z
    height = (box.max.y - box.min.y) * (1.0 + margin)
    width = (size_x if angles == 1 else math.hypot(size_x, size_z)) * (1.0 + margin)
    if height <= 0 or width <= 0:
        raise ValueError("the bounding box is empty")
    aim = Vec3((box.min.x + box.max.x) / 2.0, box.min.y + height / 2.0,
               (box.min.z + box.max.z) / 2.0)
    return ImpostorFrame(width, height, aim)


def tile_angles(count: int) -> list[float]:
    """Evenly spaced tile angles starting at the front: 4 -> [0, 90, 180, 270]."""
    if count not in VALID_ANGLE_COUNTS:
        raise ValueError(f"angles must be one of {VALID_ANGLE_COUNTS}; got {count}")
    return [i * 360.0 / count for i in range(count)]


def tile_filename(prefix: str, angle_deg: float) -> str:
    """``<prefix>_<angle:03d>.png``, e.g. ``walker_090.png``."""
    return f"{prefix}_{int(round(angle_deg)) % 360:03d}.png"


def pick_tile(angles: Iterable[float], view_azimuth_deg: float) -> float:
    """The baked angle nearest *view_azimuth_deg* (where the camera sees the
    represented figure from, relative to the figure's front), wrapping at 360."""
    def gap(a: float) -> float:
        d = (a - view_azimuth_deg) % 360.0
        return min(d, 360.0 - d)
    choices = list(angles)
    if not choices:
        raise ValueError("no tile angles")
    return min(choices, key=gap)


# ── scene operations ──────────────────────────────────────────────────────────

_BILLBOARD_JS = """
var a = getArguments()[0];
var w = a.width, h = a.height;
var mesh = new DzFacetMesh();
mesh.beginEdit();
mesh.addVertex(-w / 2, 0, 0); mesh.addVertex(w / 2, 0, 0);
mesh.addVertex(w / 2, h, 0); mesh.addVertex(-w / 2, h, 0);
var uv = new DzUVSet();
uv.setLabel("Default UVs");
uv.appendPnt2Vec(new DzVec3(0, 0, 0)); uv.appendPnt2Vec(new DzVec3(1, 0, 0));
uv.appendPnt2Vec(new DzVec3(1, 1, 0)); uv.appendPnt2Vec(new DzVec3(0, 1, 0));
mesh.addUVSet(uv); mesh.applyUVSet(uv);
mesh.createMaterialGroup("Card"); mesh.activateMaterial("Card");
mesh.addFacet([0, 1, 2, 3], [0, 1, 2, 3]);
mesh.finishEdit();
var shape = new DzFacetShape();
shape.setFacetMesh(mesh);
var mat = new DzUberIrayMaterial();
mat.setName("Card"); mat.setLabel("Card");
shape.addMaterial(mat);
// findProperty() matches names, and Base Color's name is "Diffuse Color":
// look properties up by their UI label.
var byLabel = {};
for (var pi = 0; pi < mat.getNumProperties(); pi++) byLabel[mat.getProperty(pi).getLabel()] = mat.getProperty(pi);
var set = function(label, fn) { var p = byLabel[label]; if (p) fn(p); return !!p; };
var mapped = [];
if (a.image) {
    if (set("Base Color", function(p) { p.setColorValue(new QColor(255, 255, 255)); p.setMap(a.image); }))
        mapped.push("Base Color");
    if (a.cutout && set("Cutout Opacity", function(p) { p.setValue(1.0); p.setMap(a.image); }))
        mapped.push("Cutout Opacity");
}
// A flat card should not catch highlights the picture already has.
set("Glossy Layered Weight", function(p) { p.setValue(0.0); });
set("Glossy Weight", function(p) { p.setValue(0.0); });
var obj = new DzObject();
obj.addShape(shape);
var node = new DzNode();
node.setName(a.name); node.setLabel(a.label);
node.setObject(obj);
Scene.addNode(node);
if (a.parent) {
    var parent = Scene.findNodeByLabel(a.parent) || Scene.findNode(a.parent);
    if (!parent) { Scene.removeNode(node); throw "Parent node not found: " + a.parent; }
    parent.addNodeChild(node, false);
}
return {element_id: node.elementID, label: node.getLabel(), material: mat.className(),
        mapped: mapped};
"""


def create_billboard(client: DazClient, image_path: str | None, width_cm: float,
                     height_cm: float, *, label: str = "Billboard",
                     parent: str | None = None, cutout: bool = True) -> DazNode:
    """Add a billboard card: a *width_cm* x *height_cm* quad facing +Z with
    its bottom edge centred on the node origin.

    Its Iray Uber material reads *image_path* (a path on the DAZ Studio host,
    usually an RGBA PNG from :func:`bake_impostor`) as Base Color and, when
    *cutout*, as Cutout Opacity so transparent pixels disappear. Pass
    ``image_path=None`` for a blank card. *parent* (label or name) puts the
    card under an existing node, e.g. a crowd group, without moving it.

    Returns:
        The new node, bound by element ID (labels need not be unique).
    """
    if width_cm <= 0 or height_cm <= 0:
        raise ValueError("width_cm and height_cm must be positive")
    args = {"width": float(width_cm), "height": float(height_cm),
            "image": image_path.replace("\\", "/") if image_path else None,
            "cutout": bool(cutout), "label": label,
            "name": "".join(ch if ch.isalnum() else "_" for ch in label) or "Billboard",
            "parent": parent}
    info = client.execute(ScriptBuilder.iife(_BILLBOARD_JS), args).value
    if not info or info.get("material") != "DzUberIrayMaterial":
        raise DazError(f"Billboard was not created as an Iray Uber card: {info!r}")
    return DazNode(client, NodeIdentifier(str(int(info["element_id"])), kind="element_id"))


_GEOMETRY_BOX_JS = """
var _ref = getArguments()[0].node;
var root = Scene.findNodeByLabel(_ref) || Scene.findNode(_ref);
if (!root) return null;
var box = null;
function visit(n) {
    if (n.getObject && n.getObject() && n.isVisible()) {
        var b = n.getWSBoundingBox();
        if (b && b.maxX >= b.minX) {
            if (!box) box = {minX: b.minX, minY: b.minY, minZ: b.minZ,
                             maxX: b.maxX, maxY: b.maxY, maxZ: b.maxZ};
            else {
                box.minX = Math.min(box.minX, b.minX); box.minY = Math.min(box.minY, b.minY);
                box.minZ = Math.min(box.minZ, b.minZ); box.maxX = Math.max(box.maxX, b.maxX);
                box.maxY = Math.max(box.maxY, b.maxY); box.maxZ = Math.max(box.maxZ, b.maxZ);
            }
        }
    }
    for (var i = 0; i < n.getNumNodeChildren(); i++) visit(n.getNodeChild(i));
}
visit(root);
return box ? {label: root.getLabel(), box: box} : {label: root.getLabel(), box: null};
"""

# Removes a node and everything under it (fitted clothing, hair, props).
# Studio's own Delete action on the selected root: Scene.removeNode() from a
# script costs 40-90 s per figure-level node in 4.24 (a Genesis 9 with its
# fitted items took 3.5 minutes), the action takes 0.1 s for the whole tree
# and shows no dialog (both live, 4.24). The selection is put back after.
# Falls back to removing node by node (bones excepted: a figure takes its
# skeleton with it) if the action is missing.
REMOVE_TREE_JS = """
var _ref = getArguments()[0].node;
var root = Scene.findNodeByLabel(_ref) || Scene.findNode(_ref);
if (!root) return 0;
var before = Scene.getNumNodes();
var act = MainWindow.getActionMgr().findAction("DzDeleteAction");
if (act) {
    var sel = Scene.getSelectedNodeList();
    Scene.selectAllNodes(false);
    root.select(true);
    act.trigger();
    for (var s = 0; s < sel.length; s++) if (sel[s] !== root && Scene.findNodeByElementID(sel[s].elementID)) sel[s].select(true);
    if (!Scene.findNodeByElementID(root.elementID)) return before - Scene.getNumNodes();
}
var order = [];
function visit(n) {
    for (var i = 0; i < n.getNumNodeChildren(); i++) visit(n.getNodeChild(i));
    if (n === root || !n.inherits("DzBone")) order.push(n);
}
visit(root);
for (var j = 0; j < order.length; j++) Scene.removeNode(order[j]);
return before - Scene.getNumNodes();
"""

_BAKE_CAMERA_JS = """
var a = getArguments()[0];
var cam = new DzBasicCamera();
cam.setName(a.name); cam.setLabel(a.name);
Scene.addNode(cam);
cam.getFocalLengthControl().setValue(a.focal);
return {element_id: cam.elementID, label: cam.getLabel(), frame_width: cam.frameWidth};
"""

_PLACE_CAMERA_JS = """
var a = getArguments()[0];
var cam = Scene.findNodeByElementID(a.id);
cam.setWSPos(new DzVec3(a.pos[0], a.pos[1], a.pos[2]));
// Level camera: yaw only. aimAt() from a level +/-X position gimbal-locks
// (X 89.99, Y 90, Z -89.99) and points the camera away (confirmed live 4.24).
cam.getXRotControl().setValue(0);
cam.getZRotControl().setValue(0);
cam.getYRotControl().setValue(a.yaw);
return true;
"""


@dataclass
class ImpostorBake:
    """Result of :func:`bake_impostor`.

    Attributes:
        source: Label of the baked node.
        tiles: Tile image path (on the DAZ Studio host) by angle in degrees.
        frame: The card all tiles share (size in cm, aim point).
        source_removed: Whether the source node (and its children) was removed.
        cards: Billboards created for the tiles (``make_cards=True``), by angle.
    """

    source: str
    tiles: dict[float, str]
    frame: ImpostorFrame
    source_removed: bool = False
    cards: dict[float, DazNode] = field(default_factory=dict)

    @property
    def angles(self) -> list[float]:
        """Baked angles, ascending."""
        return sorted(self.tiles)


def bake_impostor(client: DazClient, node: str, output_dir: str, *, angles: int = 1,
                  height_px: int = 512, prefix: str | None = None,
                  iray_samples: int = 0, margin: float = 0.05,
                  remove_source: bool = False, make_cards: bool = False,
                  timeout: float = 600.0) -> ImpostorBake:
    """Render *node* (and everything under it) with Iray on a transparent
    background from *angles* (1, 4 or 8) directions, one PNG per angle.

    A temporary long-lens camera frames the figure level with its middle, feet
    on the bottom edge, so every tile maps 1:1 onto a card of
    ``frame.width_cm`` x ``frame.height_cm`` (see :func:`create_billboard`).
    The dome is hidden for the bake (its lighting stays) and restored after;
    the camera is removed and the viewport camera put back, even on failure.

    Args:
        client: Connected client.
        node: Label or name of the figure or prop to bake.
        output_dir: Folder on the DAZ Studio host for the tiles.
        angles: 1 (front), 4 or 8 evenly spaced views; see :func:`tile_angles`.
        height_px: Tile height in pixels; width follows the card's aspect.
        prefix: Tile filename prefix (default: the node label, sanitised).
        iray_samples: Iray max samples (0 = current Render Settings).
        margin: Extra width and headroom, as a fraction.
        remove_source: Remove the node and its children after a successful bake.
        make_cards: Also create one billboard per tile, at the source's feet.
        timeout: Seconds to wait for each tile render.

    Raises:
        DazError: If the node is missing, has no visible geometry, or a render fails.
    """
    found = client.execute(ScriptBuilder.iife(_GEOMETRY_BOX_JS), {"node": node}).value
    if not found:
        raise DazError(f"Node not found: {node!r}")
    if not found.get("box"):
        raise DazError(f"{node!r} has no visible geometry to bake")
    b = found["box"]
    box = BoundingBox(Vec3(b["minX"], b["minY"], b["minZ"]), Vec3(b["maxX"], b["maxY"], b["maxZ"]))
    frame = impostor_frame(box, angles, margin)
    label = found["label"]
    stem = prefix or ("".join(ch if ch.isalnum() else "_" for ch in label).strip("_") or "impostor")
    width_px, tile_h = frame.pixel_size(height_px)

    from ._render import DazRenderSettings  # deferred: _render imports widely
    from ._scene import DazScene

    scene = DazScene(client)
    rs = DazRenderSettings(client)
    previous_view = scene.viewport_camera()
    holder = rs._environment_holder()  # pylint: disable=protected-access
    draw_dome = client.execute(ScriptBuilder.iife(
        f"var h = {holder}; if (!h) return null; var p = h.findProperty('Draw Dome');"
        " return p ? p.getValue() : null;")).value
    cam = client.execute(ScriptBuilder.iife(_BAKE_CAMERA_JS),
                         {"name": _BAKE_CAMERA, "focal": BAKE_FOCAL_LENGTH_MM}).value
    tiles: dict[float, str] = {}
    try:
        if draw_dome is not None:
            rs._set_environment_property("Draw Dome", False)  # pylint: disable=protected-access
        frame_width = float(cam.get("frame_width") or 36.0)
        for angle in tile_angles(angles):
            pos = frame.camera_position(angle, BAKE_FOCAL_LENGTH_MM, frame_width)
            client.execute(ScriptBuilder.iife(_PLACE_CAMERA_JS), {
                "id": cam["element_id"], "pos": [pos.x, pos.y, pos.z], "yaw": angle})
            path = output_dir.rstrip("/\\").replace("\\", "/") + "/" + tile_filename(stem, angle)
            result = render(client, path, width=width_px, height=tile_h, camera=cam["label"],
                            engine="iray", iray_samples=iray_samples, timeout=timeout)
            if not getattr(result, "success", False):
                raise DazError(f"Impostor tile {angle:g} deg failed to render: {result!r}")
            tiles[angle] = path
    finally:
        if draw_dome is not None:
            rs._set_environment_property("Draw Dome", draw_dome)  # pylint: disable=protected-access
        client.execute(ScriptBuilder.iife(
            "var c = Scene.findNodeByElementID(getArguments()[0].id); return c ? Scene.removeNode(c) : false;"),
            {"id": cam["element_id"]})
        if previous_view is not None:
            try:
                scene.set_viewport_camera(previous_view.label)
            except DazError:
                pass

    bake = ImpostorBake(source=label, tiles=tiles, frame=frame)
    if make_cards:
        for angle, path in tiles.items():
            card = create_billboard(client, path, frame.width_cm, frame.height_cm,
                                    label=f"{stem} card {int(round(angle)):03d}")
            card.set_position(frame.aim.x, box.min.y, frame.aim.z)
            bake.cards[angle] = card
    if remove_source:
        bake.source_removed = bool(client.execute(ScriptBuilder.iife(REMOVE_TREE_JS), {"node": label},
                                                      timeout=timeout).value)
    return bake
