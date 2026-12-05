"""Frustum culling for a render: hide nodes the camera cannot see, then restore them.

A prop-heavy scene loads every visible mesh into Iray's memory, including the
ones behind or beside the camera. :func:`cull_offscreen` hides, for one render,
each node whose world bounding box lies entirely outside the camera's view
widened by a margin; :func:`restore_culled` shows them again.

Frustum only. A hidden node also stops casting shadows, bouncing light and
showing in reflections (chrome, glass, water) in the frame, so nothing that can light the frame by itself is hidden: lights,
cameras, nodes with an emissive surface (Iray mesh lights), instance targets
(and their children, which an instance may clone) and instance groups (whose
items lie outside the group node's own box) are always kept. The margin keeps
nodes just past the frame edge, whose shadows and reflections are the most
likely to show. Nodes partly behind the camera are kept, so the test never
hides something a wide box only appears to miss.

An instance's own ``getWSBoundingBox()`` is a zero box at the world origin
(live, Studio 6), so its box is its target's (and, if it copies children,
theirs) carried from the target's transform to the instance's.

The projection is :func:`dazpy._scene_check.frame_extent` (live-verified): the
margin widens the frame in normalised coordinates, so ``margin=0.2`` keeps
anything within 20% of the frame's half-width or half-height of its edge.

Which nodes a cull hid is recorded inside Studio (on the script engine's
global object, keyed by a token), so :func:`restore_culled` with no token can
put back every node a client hid, even one that lost track of its tokens.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from collections.abc import Iterable, Mapping, Sequence

from ._recipe_json import to_jsonable
from ._scene_check import CAMERA_ASPECT_JS, frame_extent
from ._script_builder import ScriptBuilder
from .exceptions import DazError, NodeNotFoundError

if TYPE_CHECKING:
    from ._client import DazClient

DEFAULT_MARGIN = 0.2
MAX_MARGIN = 2.0

# The script engine's global object, on Studio 4 (QtScript, no globalThis) and 6.
_GLOBAL = "var G = (function(){ return this; })();\nif (!G.__dazpyCull) G.__dazpyCull = {};\n"


@dataclass(frozen=True)
class CullResult:
    """What :func:`cull_offscreen` hid.

    ``token``: pass to :func:`restore_culled`. ``camera``: the camera label.
    ``hidden``: labels of the nodes it hid. ``considered``: nodes tested (meshes
    and instances visible in the render). ``kept``: nodes it left visible,
    whether in view or kept by rule (see the module docstring). ``margin``: the
    margin used.
    """

    token: str
    camera: str
    hidden: tuple[str, ...]
    considered: int
    kept: int
    margin: float

    def to_dict(self) -> dict:
        return to_jsonable(self)


def out_of_view(camera: Mapping[str, Any], aspect: float, box: Sequence[float],
                margin: float = DEFAULT_MARGIN) -> bool:
    """True when *box* lies entirely outside *camera*'s frame widened by *margin*.

    *box* is world ``[minx, miny, minz, maxx, maxy, maxz]``; an empty box (min
    above max) counts as in view. A box wholly behind the camera is out; one
    straddling the camera plane is in.
    """
    if any(lo > hi for lo, hi in zip(box[:3], box[3:])):
        return False
    extent, behind = frame_extent(camera, aspect, box)
    if extent is None:
        return True
    if behind:
        return False
    x0, x1, y0, y1 = extent
    lim = 1.0 + margin
    return x1 < -lim or x0 > lim or y1 < -lim or y0 > lim


def plan_cull(camera: Mapping[str, Any], aspect: float, nodes: Iterable[Mapping[str, Any]],
              margin: float = DEFAULT_MARGIN,
              keep: Iterable[str] = ()) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """Split gathered *nodes* (``{id, label, box, keep?}``) into ``(hide, kept)``.

    A node with a ``keep`` reason, or whose label is in *keep*, is kept.
    """
    keep_labels = set(keep)
    hide: list[Mapping[str, Any]] = []
    kept: list[Mapping[str, Any]] = []
    for node in nodes:
        if node.get("keep") or node["label"] in keep_labels:
            kept.append(node)
        elif out_of_view(camera, aspect, node["box"], margin):
            hide.append(node)
        else:
            kept.append(node)
    return hide, kept


def gather_script(camera: str | None) -> str:
    """One script returning the camera and every node a cull could hide.

    Result: ``{"camera": {label, pos, rot, fov} | {label, missing: true},
    "aspect", "nodes": [{id, label, box, keep}]}``. ``aspect`` is the
    camera's own Pixel Size when it uses local dimensions, else the render
    settings'. ``keep`` names the
    rule that keeps a node (``"emissive"``, ``"instance_target"``,
    ``"instance_group"``) or is null.
    """
    label = "null" if camera is None else ScriptBuilder.escape_string(camera)
    return ScriptBuilder.iife(CAMERA_ASPECT_JS + f"""
var ro = App.getRenderMgr().getRenderOptions();
var wanted = {label}, cam = null;
if (wanted === null) {{
    var vm = MainWindow.getViewportMgr(), av = vm ? vm.getActiveViewport() : null;
    cam = av ? av.get3DViewport().getCamera() : null;
}} else {{
    var f = Scene.findNodeByLabel(wanted);
    if (f && f.inherits("DzCamera")) cam = f;
}}
if (!cam) return {{camera: {{label: wanted === null ? "(active viewport camera)" : wanted, missing: true}}}};
var p = cam.getWSPos(), q = cam.getWSRot();
var camera = {{label: cam.getLabel(), pos: [p.x, p.y, p.z], rot: [q.x, q.y, q.z, q.w],
              fov: cam.getFieldOfView()}};
var targets = {{}};
var markTarget = function(t) {{
    if (!t) return;
    targets[t.elementID] = true;
    var kids = t.getNodeChildren(true);
    for (var k = 0; k < kids.length; k++) targets[kids[k].elementID] = true;
}};
var all = Scene.getNodeList(), cand = [];
for (var i = 0; i < all.length; i++) {{
    var n = all[i];
    if (n.inherits("DzCamera") || n.inherits("DzLight")) continue;
    var inst = n.inherits("DzInstanceNode");
    if (inst) markTarget(n.getTarget());
    if (!inst && !n.getObject()) continue;
    if (!n.isVisible() || !n.isVisibleInRender()) continue;
    cand.push(n);
}}
var lit = function(mat, color, strength) {{
    var prop = mat.findProperty(color);
    if (!prop) return false;  // Uber: DzFloatColorProperty; legacy: DzColorProperty
    var c = prop.getFloatColorValue ? prop.getFloatColorValue()
          : (prop.getColorValue ? prop.getColorValue() : null);
    if (!c || !(c.red > 0 || c.green > 0 || c.blue > 0)) return false;
    var s = strength ? mat.findProperty(strength) : null;
    return !s || s.getValue() > 0;
}};
var emissive = function(n) {{
    var obj = n.getObject(), shape = obj ? obj.getCurrentShape() : null;
    if (!shape) return false;
    for (var m = 0; m < shape.getNumMaterials(); m++) {{
        var mat = shape.getMaterial(m);
        // Iray Uber: Emission Color; DzDefaultMaterial: Iray emits its Ambient Color.
        if (lit(mat, "Emission Color", null) || lit(mat, "Ambient Color", "Ambient Strength")) return true;
    }}
    return false;
}};
var boxCorners = function(b) {{
    var out = [];
    for (var cx = 0; cx < 2; cx++) for (var cy = 0; cy < 2; cy++) for (var cz = 0; cz < 2; cz++)
        out.push(new DzVec3(cx ? b.max.x : b.min.x, cy ? b.max.y : b.min.y, cz ? b.max.z : b.min.z));
    return out;
}};
// World-space corners of what n renders. An instance's own getWSBoundingBox()
// is a zero box at the origin (live, Studio 6), so map its target's corners
// (and, when it copies children, theirs) from the target to the instance.
var corners = function(n, depth) {{
    if (!n.inherits("DzInstanceNode")) return boxCorners(n.getWSBoundingBox());
    var t = n.getTarget();
    if (!t || depth > 4) return null;
    var src = corners(t, depth + 1);
    if (!src) return null;
    if (n.getCopyModeControl().getValue() !== 0) {{
        var kids = t.getNodeChildren(true);
        for (var k = 0; k < kids.length; k++) {{
            if (!kids[k].getObject() && !kids[k].inherits("DzInstanceNode")) continue;
            var kc = corners(kids[k], depth + 1);
            if (kc) src = src.concat(kc);
        }}
    }}
    var inv = t.getWSTransform().inverse(), m = n.getWSTransform(), out = [];
    for (var s = 0; s < src.length; s++) out.push(m.multVec(inv.multVec(src[s])));
    return out;
}};
var aabb = function(cs) {{
    if (!cs || !cs.length) return [1, 1, 1, -1, -1, -1];  // unknown: an empty box is kept
    var b = [cs[0].x, cs[0].y, cs[0].z, cs[0].x, cs[0].y, cs[0].z];
    for (var a = 1; a < cs.length; a++) {{
        b[0] = Math.min(b[0], cs[a].x); b[1] = Math.min(b[1], cs[a].y); b[2] = Math.min(b[2], cs[a].z);
        b[3] = Math.max(b[3], cs[a].x); b[4] = Math.max(b[4], cs[a].y); b[5] = Math.max(b[5], cs[a].z);
    }}
    return b;
}};
var nodes = [];
for (var j = 0; j < cand.length; j++) {{
    var c = cand[j], keep = null;
    if (c.inherits("DzInstanceGroupNode")) keep = "instance_group";
    else if (targets[c.elementID]) keep = "instance_target";
    else if (emissive(c)) keep = "emissive";
    nodes.push({{id: c.elementID, label: c.getLabel(), keep: keep,
                box: keep === "instance_group" ? [1, 1, 1, -1, -1, -1] : aabb(corners(c, 0))}});
}}
return {{camera: camera, aspect: _camAspect(cam, ro.aspect), nodes: nodes}};
""")


def hide_script(token: str, ids: Sequence[int]) -> str:
    """Hide the nodes *ids* from the render and record them under *token*.

    Returns the labels of the nodes it hid (a node already hidden, or gone, is
    skipped and not recorded).
    """
    return ScriptBuilder.iife(_GLOBAL + f"""
var ids = {ScriptBuilder.to_js(list(ids))}, done = [], labels = [];
for (var i = 0; i < ids.length; i++) {{
    var n = Scene.findNodeByElementID(ids[i]);
    if (!n || !n.isVisibleInRender()) continue;
    n.setVisibleInRender(false);
    done.push(ids[i]);
    labels.push(n.getLabel());
}}
if (done.length) G.__dazpyCull[{ScriptBuilder.escape_string(token)}] = done;
return labels;
""")


def restore_script(token: str | None, keep_tokens: Sequence[str] = ()) -> str:
    """Show again the nodes recorded under *token* (``None``: every token
    except *keep_tokens*) and forget them. Returns the labels restored."""
    tok = "null" if token is None else ScriptBuilder.escape_string(token)
    return ScriptBuilder.iife(_GLOBAL + f"""
var only = {tok}, skip = {ScriptBuilder.to_js(list(keep_tokens))}, labels = [];
for (var t in G.__dazpyCull) {{
    if (only !== null ? t !== only : skip.indexOf(t) >= 0) continue;
    var ids = G.__dazpyCull[t];
    for (var i = 0; i < ids.length; i++) {{
        var n = Scene.findNodeByElementID(ids[i]);
        if (!n) continue;
        n.setVisibleInRender(true);
        labels.push(n.getLabel());
    }}
    delete G.__dazpyCull[t];
}}
return labels;
""")


def cull_offscreen(client: DazClient, camera: str | None = None, *,
                   margin: float = DEFAULT_MARGIN, resolution: tuple[int, int] | None = None,
                   keep: Iterable[str] = ()) -> CullResult:
    """See :meth:`dazpy.DazScene.cull_offscreen`."""
    if not 0.0 <= margin <= MAX_MARGIN:
        raise ValueError(f"margin must be 0-{MAX_MARGIN:g}; got {margin!r}")
    data = client.execute(gather_script(camera)).value
    if not isinstance(data, dict) or "camera" not in data:
        raise DazError(f"cull: Studio returned no data ({data!r})")
    cam = data["camera"]
    if cam.get("missing"):
        raise NodeNotFoundError(f"Camera not found: {cam['label']!r}")
    aspect = resolution[0] / resolution[1] if resolution else data["aspect"]
    nodes = data.get("nodes") or []
    hide, _ = plan_cull(cam, aspect, nodes, margin, keep)
    token = uuid.uuid4().hex[:12]
    hidden: list[str] = []
    if hide:
        hidden = list(client.execute(hide_script(token, [n["id"] for n in hide])).value or [])
    return CullResult(token=token, camera=cam["label"], hidden=tuple(hidden),
                      considered=len(nodes), kept=len(nodes) - len(hidden), margin=margin)


def restore_culled(client: DazClient, token: str | None = None,
                   keep_tokens: Sequence[str] = ()) -> list[str]:
    """See :meth:`dazpy.DazScene.restore_culled`."""
    return list(client.execute(restore_script(token, keep_tokens)).value or [])
