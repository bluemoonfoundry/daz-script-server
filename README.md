# DazScript Server

**Version 2.20.0** | DAZ Studio 4.5+ | Daz Studio 6.26 | Windows & macOS

[![Docs](https://img.shields.io/badge/docs-dazpy%20SDK-blue)](https://bluemoonfoundry.github.io/daz-script-server/)
[![HTTP API](https://img.shields.io/badge/docs-HTTP%20API%20reference-blue)](https://bluemoonfoundry.github.io/daz-script-server/api-reference/)

A production-ready DAZ Studio plugin that embeds a secure HTTP server inside DAZ Studio, enabling remote execution of DazScript via HTTP POST requests (or an optional Python and TypeScript libraries that wraps the interface and adds additional features) with JSON responses. Control DAZ Studio programmatically from external tools, automation scripts, and custom applications.

> [!NOTE]
> As of v2.6.0, plugins for DS4 and DS6 on Windows, MacOS Intel, and MacOS Apple Silicon are included as part of the standard release artifacts. Remember that if you want to use a newer version of the plugin you must remove any old DLL or dylib file first!
---

## 🚀 Quick Start

**Already have the plugin installed?**

1. Open DAZ Studio → **Window → Panes → Daz Script Server**
2. Click **Start Server** (default: `127.0.0.1:18811`)
3. Click **Copy** to copy your API token (optional, but recommended for public environments)

**Option A — dazpy Python SDK (recommended):**

```bash
pip install dazpy
```

```python
import time
from dazpy import DazClient, DazScene

client = DazClient()          # auto-loads token from ~/.daz3d/dazscriptserver_token.txt
scene  = DazScene(client)

print(scene.num_nodes(), "nodes in scene")

figure = scene.find_skeleton_by_label("Genesis 9")

bones = figure.bones()
print([b._identifier.value for b in bones if "neck" in b._identifier.value.lower()])

rots=[0,4,10,15,20]

for rot in rots:
    print (f"Set rotation {rot}")
    figure.find_bone("neck1").set_local_rotation(0, rot, 0)
    time.sleep(1)
```

**Option B — raw HTTP (any language):**

```python
import requests

response = requests.post(
    "http://127.0.0.1:18811/execute",
    json={"script": "(function(){ return 'Hello there from Daz Studio!'; })()"}
)
print(response.json())
```

**Need to get the plugin?** Jump to [Getting the Plugin](#getting-the-plugin) below.

---

## Examples

**Complete example collection:** [daz-script-server-examples repository](https://github.com/bluemoonfoundry/daz-script-server-examples)

Production-ready examples ranging from beginner tutorials to advanced pipeline implementations:
- **48 examples** across 9 categories
- Individual READMEs with skill level classification
- Requirements.txt per example
- Comprehensive searchable table

Categories: fundamentals, character, animation, rendering, geometry, export, ml_data, ai_vision, bvh

---

## 📋 Table of Contents

### Getting Started
- [Quick Start](#-quick-start)
- [Why This Exists](#why-this-exists)
- [What's New in v2.20.0](#whats-new-in-v2200)
- [Earlier Releases](#earlier-releases)
- [Requirements](#requirements)
- [Getting the Plugin](#getting-the-plugin)

### dazpy Python SDK
- [Overview](#-dazpy-python-sdk)
- [Installation](#installation)
- [Jupyter Notebook](#jupyter-notebook)
- [Connecting to DAZ Studio](#connecting-to-daz-studio)
- [Scene Graph](#scene-graph)
- [Figures — Skeletons and Bones](#figures--skeletons-and-bones)
- [Morphs](#morphs)
- [Materials](#materials)
- [Cameras and Lights](#cameras-and-lights)
- [Scene I/O and Timeline](#scene-io-and-timeline)
- [Geometry](#geometry)
- [Seating, Crowds and Render Culling](#seating-crowds-and-render-culling)
- [Advanced: Batch, Undo, Async](#advanced-batch-undo-and-async)
- [Error Handling](#error-handling)
- [Testing dazpy](#testing-dazpy)

### Using the Plugin
- [Starting the Server](#starting-the-server)
- [Configuration](#-configuration)
- [API Reference](#-api-reference)
- [Script Registry](#-script-registry)
- [Async Operations](#-async-operations)
- [Geometry Frames Export](#-geometry-frames-export)
- [Scene Events (SSE)](#-scene-events-sse)
- [Client Examples](#-client-examples)

### Security & Best Practices
- [Security Features](#-security-features)
- [Security Best Practices](#-security-best-practices)
- [Troubleshooting](#-troubleshooting)

### Advanced Topics
- [Writing Scripts](#writing-scripts)
- [Performance Tuning](#performance-tuning)
- [Integration Patterns](#integration-patterns)
- [Reverse Proxy Setup](#reverse-proxy-setup-https)

### Reference
- [FAQ](#-frequently-asked-questions)
- [Contributing](#contributing)
- [License](#license--attribution)

### Additional Documentation
- [dazpy SDK Docs](https://bluemoonfoundry.github.io/daz-script-server/) — hosted on GitHub Pages
- [HTTP API Reference](https://bluemoonfoundry.github.io/daz-script-server/api-reference/) — hosted on GitHub Pages
- [OpenAPI Specification](openapi.yaml)
- [Architecture](ARCHITECTURE.md)
- [Migration Guide (v1.x → v2.0)](MIGRATION.md)
- [Changelog](CHANGELOG.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Archived planning docs](docs/archive/)

---

## Why This Exists

DAZ Studio is powerful for 3D content creation, but automation is limited to manually running scripts. This plugin solves that by exposing REST endpoints (HTTP) for remote clients to, among other things, submit inline scripts to execute, which can return log output lines and a return object as JSON. 

**What You Can Do:**
- **Remote Automation** - Control DAZ Studio from Python, web apps, CI/CD pipelines
- **Programmatic Access** - Build custom tools that interact with scenes, assets, and rendering
- **Integration** - Connect to game engines, asset pipelines, batch processing systems
- **API-First Development** - Treat DAZ Studio as a service with HTTP APIs

**Common Use Cases:**
- Batch rendering and asset processing
- Asset management system integration
- Automated scene generation and testing
- Custom web-based controllers
- CI/CD pipelines for 3D content validation

---

## What's New in v2.20.0

### 🗨️ Unstick a blocked Studio

`GET /dialog` reads the Qt dialog Studio is blocked on, and
`POST /dialog/respond` clicks one of its buttons by exact label (pass `title`
to refuse the click if a different dialog has opened). Auto-dismiss rules
(`/dialog/rules`: an exact title plus one button) answer known prompts
unattended, but only while a person ticks the pane's "Auto-dismiss known
dialogs using rules" box; dialogs that can lose work are refused.

```python
from dazpy import DazClient

client = DazClient()
d = client.dialog()                  # {'active': True, 'title': 'Joint Limits', 'buttons': ['Yes', 'No'], ...}
if d["active"]:
    client.respond_to_dialog("No", title=d["title"])
```

A 423 from any request now raises `ModalBlockedError` carrying the dialog's
`title` and `buttons`.

### 🪑 Sit a figure on a chair, sofa or bed

`dazpy.seat.sit_on(scene, figure, prop)` finds the seat surface from the
prop's geometry (not its bounding box), picks a spot on sofas and benches,
turns and places the figure in its posed body's frame, and measures the
result: pelvis gap, penetration into the seat, arm rests and floor.
`include_clothing=True` checks what the figure wears too, and
`drape_dforce=True` drapes dForce clothing over the seat with an animated
lift.

### 👥 Crowds

The `crowd`, `impostor` and `crowd_scene` modules place background crowds:
focus zones from the camera's depth of field, billboard cards and Iray
impostor bakes, and `DzInstanceGroupNode` instancing with
`orient_crowd()` to turn cards toward the camera.

### Also in this release

- **Timings:** script and job results carry `queue_wait_ms` and `exec_ms`,
  so a slow call reads as main-thread contention or script runtime.
- **Render:** `DazScene.cull_offscreen()` hides what the camera can't see for
  one render; `GET /artifacts/{id}` lists the Iray canvas EXRs a render
  wrote; explicit `width`/`height` beat a camera's local dimensions.
- **dForce:** `get_dforce_settings()` / `set_dforce_settings()`, and
  `run_dforce_simulation(memorized_pose=...)` takes effect.
- **Fixes:** Iray canvases no longer crash Studio 6 when the script engine's
  garbage collector frees one (dazpy, daz-ts and the plugin's `/render` pin
  them); `/dialog/respond` no longer hangs when the button opens another
  dialog.

Plugin and dazpy 2.20.0 release with daz-ts 0.4.1. Full list:
[`CHANGELOG.md`](CHANGELOG.md#2200---2026-12-05).

---

## Earlier Releases

Notes for v2.19.0 (inspectable undo; 423 `MODAL_BLOCKED` and `/health` main-thread state), v2.18.0 and earlier are in [`CHANGELOG.md`](CHANGELOG.md).

---

## Requirements

- **DAZ Studio 4.5+** (for running the plugin)
- **DAZ Studio 4.5+ SDK** (for building from source)
- **CMake 3.5+**
- **Compiler:**
  - Windows: Visual Studio 2019 or 2022 (MSVC)
  - macOS: Xcode / clang with libc++

---

## 🐍 dazpy Python SDK

`dazpy` is a Python SDK that drives DAZ Studio through the Script Server.
It exposes the DAZ Studio scene graph as typed Python objects so you can write
automation code without authoring DazScript by hand.

### Installation

Install from PyPI (add `[aio]` for the async client):

```bash
pip install dazpy            # or: pip install "dazpy[aio]"
```

Keep dazpy's major.minor version no newer than the plugin's. Studio 6.25 users
are on plugin v2.9.3 and should run `pip install dazpy==2.9.3`. Each
[GitHub release](https://github.com/bluemoonfoundry/daz-script-server/releases/latest)
also ships the matching `dazpy-*.whl`.

Or install directly from the repo for development:

```bash
pip install -e .
```

**Requirements:** Python 3.10+, `requests` (installed automatically).

---

### Jupyter Notebook

The repo ships an interactive Jupyter notebook (`notebooks/dazpy_intro.ipynb`) that
covers the full dazpy API with runnable examples. Launcher scripts handle installing
Jupyter and opening the notebook in one step.

**Prerequisites:** DAZ Studio must be running with the DazScriptServer plugin active before opening the notebook.

**Launch (macOS / Linux / Git Bash on Windows):**

```bash
./notebook.sh
```

**Launch (Windows PowerShell):**

```powershell
.\notebook.ps1
```

Both scripts install `dazpy` (editable) and `notebook` if they are not already present,
then open Jupyter in the `notebooks/` directory.

**Notebook sections:**

| Section | What it covers |
|---|---|
| 1. Server health | `client.health()` — verify the plugin is reachable |
| 2. Scene overview | `scene.num_nodes()`, `scene.nodes()` — list everything in the scene |
| 3. Find a figure / read a bone | `find_skeleton_by_label()`, `find_bone()`, `bone.local_euler` |
| 4. Raw DazScript | `client.execute()` — run arbitrary DazScript when the SDK doesn't cover it |
| 5. Error handling | Full exception hierarchy with `try/except` examples |
| 6. API browser | `dir(obj)` one-liner to list any object's public API surface |
| 7. Jupyter introspection | `obj?` / `obj??` inline help for any dazpy object |
| 8. Interactive bone rotator | `ipywidgets` sliders driving `bone.set_local_rotation()` in real time |
| 9. Morph / property explorer | List, search, and set morphs with `morph_values()` / `set_morph_values()` |
| 10. Scene tree pretty-printer | `scene.node_tree()` rendered as an indented tree with box-drawing characters |

**Interactive bone rotator** (section 8) requires ipywidgets:

```bash
pip install ipywidgets
```

---

### Connecting to DAZ Studio

```python
from dazpy import DazClient, DazScene

# Default: 127.0.0.1:18811, token auto-loaded from ~/.daz3d/dazscriptserver_token.txt
client = DazClient()

# Explicit connection
client = DazClient(host="127.0.0.1", port=18811, token="your-token", timeout=30.0)

scene = DazScene(client)     # or just DazScene() to use a default client
```

`DazClient` also exposes `status()`, `health()`, and `metrics()` for server introspection.

**Server version check.** `DazClient` (and `AsyncDazClient`) reads the plugin
version from `GET /status` before its first request, and again after a dropped
connection or when the plugin's `X-Server-Instance-Id` changes (Studio
restarted). If the plugin is older than `dazpy.MIN_SERVER_VERSION` (the oldest
plugin this dazpy needs, currently 2.12) it emits a
`dazpy.exceptions.ServerVersionWarning`, once per running plugin: dazpy may call
endpoints an older plugin doesn't have. Upgrade the plugin in that Daz Studio
instance, or use a dazpy release matching the plugin (Studio 6.25 users:
`pip install dazpy==2.9.3`). `client.version_check` holds the latest result as a
`dazpy.VersionCheck` (plugin and dazpy versions, the minimum, the URL checked,
`compatible`, and an upgrade `message`), and
`DazClient(on_version_check=callback)` receives every completed check, so apps
can show it where their users look. The check is best-effort and never blocks a
request; disable it with `DazClient(check_version=False)`. `client.server_version`
(`await client.get_server_version()` on the async client) returns the server's
version string.

---

### Scene Graph

`DazScene` is the primary entry point. All methods execute DazScript on the server and
return typed Python objects.

```python
scene = DazScene()

# Node counts
print(scene.num_nodes())        # total nodes
print(scene.num_skeletons())    # figures only

# Get all nodes (returns DazSkeleton / DazCamera / DazLight / DazNode as appropriate)
for node in scene.nodes():
    print(node.name(), node.label(), node.position())

# Find nodes
node    = scene.find_node("Genesis9")
node    = scene.find_node_by_label("Genesis 9")

# Scene tree (hierarchy as nested dicts)
tree = scene.node_tree()

# Empty group node (e.g. a camera-rig parent)
rig = scene.create_group("CameraRig", position=(0, 150, 300))

# All transforms in one round-trip
transforms = scene.all_node_transforms()

# Selection
selected = scene.selected_nodes()
primary  = scene.primary_selection()
scene.set_primary_selection(node)
scene.select_all(on=False)
```

#### DazNode

Every scene object is a `DazNode`. Common operations:

```python
node = scene.find_node_by_label("Cube")

# Transforms (world-space)
pos = node.position()                   # {"x": 0.0, "y": 0.0, "z": 0.0}
rot = node.rotation()                   # {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
node.set_position(10, 0, 0)
node.set_rotation(0, 45, 0)             # degrees

# Local-space transforms
lpos = node.local_position()
lrot = node.local_rotation()
node.set_local_position(0, 100, 0)
node.set_local_rotation(0, 0, 30)

# Scale
gs   = node.general_scale()            # uniform scale float
axes = node.scale()                     # {"x": 1.0, "y": 1.0, "z": 1.0, "general": 1.0}

# Visibility and scene membership
node.is_visible()
node.is_visible_in_render()
node.set_visible_in_render(False)
node.is_visible_in_viewport()
node.set_visible_in_viewport(True)
node.is_in_scene()
node.is_root()

# Bounding box
bb = node.bounding_box()                # {"min": {"x":…, "y":…, "z":…}, "max": {…}}

# Selection
node.is_selected()
node.select(True)

# Generic property access (fallback for anything not wrapped)
val = node.get_property("Some Property Label")
node.set_property("Some Property Label", 1.0)
```

---

### Figures — Skeletons and Bones

Figures in DAZ Studio are `DzSkeleton` instances. Posing a figure means setting
bone rotations.

```python
# Find a figure
figure = scene.find_skeleton_by_label("Genesis 9")
# or: scene.find_skeleton("Genesis9"), scene.skeletons()

# Bones
all_bones = figure.bones()              # list[DazBone]
forearm   = figure.find_bone("r_forearm")      # Genesis 9; use figure.bones() to list names
forearm   = figure.find_bone_by_label("Right Forearm")
n         = figure.num_bones()

# Follow target (clothing/hair fitted to a figure)
target = figure.follow_target()         # DazSkeleton | None

# DazBone — pose by setting local Euler angles (degrees)
rot = forearm.local_rotation()          # {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
forearm.set_local_rotation(0, 0, 45)    # bend forearm 45° on Z axis

pos   = forearm.local_position()
order = forearm.rotation_order()        # "XYZ", "ZYX", etc.
skel  = forearm.get_skeleton()          # back-reference to the figure

# Example: pose a figure's arm
with scene.undo("Pose arm"):
    figure.find_bone("lShldrBend").set_local_rotation(0, 0, -60)
    figure.find_bone("lForeArm").set_local_rotation(0, 0, -30)
```

`scene.nodes()` automatically returns `DazSkeleton` for figure nodes so you can
iterate and call `bones()` without an extra lookup.

---

### Morphs

Morphs control body shapes, facial expressions, and clothing fits.

```python
figure = scene.find_skeleton_by_label("Genesis 9")

# List all modifiers on a node
for mod in figure.modifiers():
    print(mod.name())

# Morphs only (DzMorph subclass)
for morph in figure.morphs():
    print(morph.name(), morph.value())

# Find and adjust a specific morph
smile = figure.find_modifier("PHMSmileOpen")
print(smile.value())        # 0.0–1.0
smile.set_value(0.8)

# Or via DazMorph properties
morph = figure.find_modifier("BodyMorphHeavy")
morph.value = 0.5           # property-style write
print(morph.min, morph.max)
```

---

### Materials

```python
node = scene.find_node_by_label("Genesis 9 Skin")

# All materials on a node
for mat in node.materials():
    print(mat.name(), mat.diffuse_color())

# Find a specific material
skin = node.find_material("Torso")

# Color and opacity
color = skin.diffuse_color()            # {"r": 255, "g": 220, "b": 200}
skin.set_diffuse_color(255, 210, 190)
print(skin.opacity())                   # 1.0
print(skin.color_map())                 # texture filename or None
print(skin.is_opaque())
print(skin.smoothing_angle())
print(skin.is_smoothing_on())

# Generic property fallback
skin.set_property("Glossy Reflectivity", 0.3)

# Every property in one call; `map` is a texture bound to a color/numeric channel
for p in skin.property_values():
    print(p.label, p.type, p.value, p.map)

# Copy one surface onto another, maps included, as one "Copy Material" undo step
result = node.find_material("Arms").copy_from(skin)
copied, skipped = result
print(result.maps_copied, result.maps_not_cleared)
```

---

### Cameras and Lights

```python
# Cameras
for cam in scene.cameras():
    print(cam.name(), cam.focal_length(), cam.is_view_camera())

cam = scene.cameras()[0]
cam.focal_length()          # mm
cam.frame_width()
cam.focal_distance()
cam.aspect_width()
cam.aspect_height()
cam.pixels_width()
cam.pixels_height()
cam.near_clipping_plane()
cam.far_clipping_plane()
cam.focal_point()           # {"x": …, "y": …, "z": …}
cam.aim_at(0, 150, 0)       # aim camera at world point

# Lights
for light in scene.lights():
    print(light.name(), light.is_on(), light.is_directional())

light = scene.lights()[0]
light.is_on()
light.is_directional()
light.is_area_light()
light.direction()           # {"x": …, "y": …, "z": …} (directional lights only)
light.set_color(1.0, 0.9, 0.8)
```

---

### Scene I/O and Timeline

```python
# Load and save
scene.load("/path/to/scene.duf")          # merge mode (does not clear existing scene)
scene.save("/path/to/output.duf")
scene.save_copy("/path/to/backup.duf")    # write copy; filename/dirty flag unchanged
print(scene.filename())
print(scene.needs_save())

# Timeline
print(scene.frame())
scene.set_frame(24)
print(scene.play_range())            # {"start": 0, "end": 240}
scene.set_play_range(0, 120)
scene.set_anim_range(0, 240)
print(scene.is_playing())
scene.loop_playback(True)
```

---

### Pose Checkpoints vs. Full Scene Backups

dazpy has two ways to get back to an earlier state. They are not
interchangeable:

| | Pose checkpoint — `DazSceneState` | Full scene backup — `scene.save_copy()` |
|---|---|---|
| Lives | In memory (or `to_dict()` JSON) | A `.duf` file on the DAZ Studio host |
| Captures | Every figure's bone rotations, morphs and figure-level numeric properties; each figure's fit-to target; camera and light transforms; light Flux / Shadow Softness / Spread Angle | The whole scene |
| Does **not** capture | Materials and surfaces; HDRI / environment and render settings; nodes added or deleted after capture; props and other non-figure, non-camera, non-light nodes; bone translations; keyframes; any other camera or light property (e.g. focal length, color) | — |
| Restore | `state.apply(scene)`: fast, in place, verified, best effort | Reload the file (`scene.load()` merges; clear the scene first for a clean restore) |
| Use for | Resetting poses/cameras/lights between renders or experiments | Anything destructive, before it happens |

```python
from dazpy import DazClient, DazScene, DazSceneState

scene = DazScene(DazClient())

# Pose checkpoint, plus a full-scene backup written first (optional).
checkpoint = DazSceneState.capture(scene, backup_path="C:/backups/pre_shot.duf")
# ... experiment ...
report = checkpoint.apply(scene)
if not report["complete"]:
    for s in report["skipped"]:          # nodes deleted since capture
        print(f"skipped {s['kind']} {s['name']} ({s['reason']})")
    print("full backup at", report["backup"]["path"])
```

`apply()` returns a verification report:

- `restored`: every node that was restored. Each figure was read back and
  compared against the checkpoint, and retried if it didn't match.
- `skipped`: one `{"kind", "name", "reason"}` entry for each figure, camera
  or light that no longer exists (`reason: "not_found"`). A `follow_target`
  entry means the figure was restored but the figure it was fitted to is
  gone. Missing nodes are never recreated.
- `errors`: human-readable messages for every problem, skips included.
- `complete`: `True` only when nothing was skipped or failed.
- `backup`: the `save_copy()` result from `capture(backup_path=...)`, or
  `None`.

---

### Geometry

`DazGeometry` provides access to the raw mesh data of a node's shape.

```python
node = scene.find_node_by_label("My Prop")
geo  = node.geometry()

print(geo.num_vertices())
print(geo.num_faces())
print(geo.subdivision_level())
print(geo.tris_count(), geo.quads_count())

# Vertices (chunked — returns slice starting at offset)
verts = geo.vertices(start=0, count=1000)
# {"total": 5000, "start": 0, "vertices": [[x,y,z], …]}

# Faces (vertex indices per polygon)
faces = geo.face_vertex_indices(start=0, count=1000)
# {"total": 4800, "start": 0, "facets": [[v0,v1,v2,v3], …]}

# Normals
normals = geo.normals(start=0, count=5000)

# UV sets
print(geo.uv_set_count())
uvs = geo.uv_positions(uv_set=0, start=0, count=5000)

# Groups
print(geo.face_group_names())
print(geo.material_group_names())
```

---

### Seating, Crowds and Render Culling

```python
from dazpy import DazClient, DazScene, crowd, crowd_scene, impostor, seat
from dazpy.math3 import Vec3

client = DazClient()
scene = DazScene(client)

# Seat a figure that is already in a sitting pose: finds the seat surface from
# the prop's geometry, turns and places the figure, then measures the fit.
result = seat.sit_on(scene, "Genesis 9", "Sofa", include_clothing=True)
print(result.fit.passed, result.fit.pelvis_gap, result.fit.penetration)
# drape_dforce=True also drapes dForce clothing over the seat (animated lift).

# Background crowd: bake a figure into a camera-facing card, scatter points in
# the camera's blurred zone, and instance the card there.
bake = impostor.bake_impostor(client, "Extra 1", "C:/renders/impostors", make_cards=True)
card = next(iter(bake.cards.values())).label
zones = crowd.focus_zones(Vec3(0, 160, 1000), Vec3(0, 160, 0),
                          focal_length=85, f_stop=2.8, focal_distance=500)
points = crowd.scatter(crowd.Region.box(-800, -2000, 800, 200), min_spacing=60, seed=7)
_, blurred = zones.split(points)
members = [crowd_scene.CrowdMember(x, z) for x, z in blurred]
crowd_scene.build_instanced_crowd(client, [card], members, label="Crowd", yaw_jitter_deg=10)
crowd_scene.orient_crowd(client, "Crowd", camera_xz=(0, 1000))   # again after moving the camera

# Hide what the camera can't see for one render, then put it back.
cull = scene.cull_offscreen("Camera 1", margin=0.2)
try:
    ...  # render
finally:
    scene.restore_culled(cull.token)

# dForce Simulation Settings pane, by property name or label
scene.set_dforce_settings({"Frames To Simulate": "Animated (Custom)", "Simulation Range": (0, 30)})
print(scene.get_dforce_settings()["Subframes"])
```

The API reference covers `seat`, `crowd`, `crowd_scene` and `impostor` in
full ([docs/api](docs/api/index.rst)).

### Advanced: Batch, Undo, and Async

#### Undo Groups

Wrap multiple changes in a single undo step visible in DAZ Studio's Edit menu:

```python
with scene.undo("Apply pose"):
    figure.find_bone("lShldrBend").set_local_rotation(0, 0, -60)
    figure.find_bone("rShldrBend").set_local_rotation(0, 0,  60)
    figure.find_modifier("PHMSmileOpen").set_value(0.5)
```

Scripted changes made outside an undo group may record no undo step at
all, so group anything you may want to undo. Inside the block, `execute()`
results stay empty until it ends (see `UndoGroup`).

#### Undo and Redo

```python
status = scene.undo_status()       # UndoStatus: can_undo/can_redo, captions, step counts
if status.undo_caption == "Apply pose":
    scene.undo_last()              # ['Apply pose'], the captions stepped over
scene.redo_last(steps=2)           # stops early when the stack runs out
```

#### Batch Execution

`Batch` groups multiple DazScript snippets into a single HTTP round-trip:

```python
from dazpy import Batch

batch = Batch(client)
batch.add("(function(){ return Scene.getNumNodes(); })()")
batch.add("(function(){ return Scene.getNumSkeletons(); })()")
results = batch.execute()           # one HTTP request, list of ExecutionResult
print(results[0].value, results[1].value)

# BatchFuture — fire and collect later
future = batch.submit_async()       # returns BatchFuture
# ... do other work ...
results = future.collect()
```

#### Long-Running Operations

`execute_long` wraps the async submit/poll/collect cycle for operations like renders:

```python
from dazpy import execute_long

result = execute_long(
    client,
    script="App.getRenderMgr().doRender(); return 'done';",
    poll_interval=2.0,
    timeout=300.0,
)
print(result.value)
```

---

### Error Handling

All dazpy exceptions are in `dazpy.exceptions`:

```python
from dazpy import DazClient, DazScene
from dazpy.exceptions import (
    ConnectionError,       # DAZ Studio not reachable
    AuthenticationError,   # bad token or IP blocked
    ScriptSyntaxError,     # DazScript parse error
    ScriptRuntimeError,    # DazScript runtime exception
    TimeoutError,          # HTTP request timed out
    NodeNotFoundError,     # scene.find_node / find_skeleton raised
)

try:
    scene.find_skeleton_by_label("NonExistent")
except NodeNotFoundError as e:
    print(e)

try:
    client.execute("this is not valid { script")
except ScriptSyntaxError as e:
    print(e.request_id)    # correlate with server log
```

`ScriptRuntimeError` and `ScriptSyntaxError` both carry a `request_id` attribute
that matches the 8-character ID in the server's request log.

---

### Testing dazpy

The SDK ships with two test suites:

```bash
# Unit tests — no DAZ Studio needed (mock-based)
python tests.py unit

# Integration tests — skip gracefully if server is down
python tests.py integration
```

Tests requiring a live DAZ Studio session are gated with `@skip_no_daz` and
silently skipped when the `Scene` global is unavailable.

---

## Getting the Plugin

There are two options for getting the plugin. For most users, Option A, downloading a pre-built release, is the easiest route. 

### A. Download a pre-built release

1. Browse to the latest stable release page: https://github.com/bluemoonfoundry/daz-script-server/releases/latest
2. Scroll down to the Assets section. Each release includes:
   - `DazScriptServer.dll` / `DazScriptServer.dylib` — the plugin
   - `dazpy-*.whl` — the Python SDK wheel (`pip install dazpy-*.whl`)
3. Download `DazScriptServer.dll` and copy it to the plugins folder in your DAZ Studio installation:
    - **Windows:** `C:\Program Files\DAZ 3D\DAZStudio4\plugins\`
    - **macOS:** `/Applications/DAZ 3D/DAZStudio4/plugins/`
    - Unsure where DAZ Studio is installed? Right-click its icon → Properties → Open File Location.

### B. Building it yourself from source

1. **Download the DAZ Studio SDK** from the [DAZ Developer portal](https://www.daz3d.com/daz-studio-4-5-sdk)

2. **Configure with CMake:**
   ```bash
   cmake -B build -S . -DDAZ_SDK_DIR="C:/path/to/DAZStudio4.5+ SDK"
   ```

3. **Build:**
   ```bash
   cmake --build build --config Release
   ```

   Output: `build/plugin/Release/DazScriptServer.dll` (Windows) or `build/plugin/DazScriptServer.dylib` (macOS)

#### Daz Studio 6.26 compatibility

| Daz Studio | Plugin to use |
|---|---|
| 6.26 | `dsp_DazScriptServer-ds6.26-windows.dll` or `libdsp_DazScriptServer-ds6.26-macos.dylib` from the latest release |
| 6.25 | `dsp_DazScriptServer-ds6-*` from **v2.9.3** (last 6.25-compatible release); pin the client with `pip install dazpy==2.9.3` |

Each Studio 6 release only loads plugins built against an SDK in its own
supported range, and the 6.25 and 6.26 ranges do not overlap, so new releases
target the current Studio 6 only.

Daz Studio 6.26 checks an SDK version tag in the plugin file before loading it.
Build with the [Daz Studio 6.x SDK](https://www.daz3d.com/daz-studio-6-sdk),
version **6.26.2026.27900 or newer**, within the SDK range supported by your
installed Studio version. Older DS6 release DLLs without this tag must be rebuilt;
renaming them does not resolve the loader rejection.

Install a separate Qt 6.10 development kit matching Studio's bundled Qt version,
including the `qt5compat` module. Set `DAZ_SDK_DIR_V6` to the SDK root and
`QT6_DIR` to the development kit's `lib/cmake/Qt6` directory, then run
`./build.sh build --sdk-version 6`. The Windows output is
`build-sdk6/plugin/Release/dsp_DazScriptServer.dll`; the macOS output is
`build-sdk6/plugin/libdsp_DazScriptServer.dylib` (always x86_64, since the SDK's
`libdzcore.dylib` has no arm64 slice; Studio 6 runs under Rosetta 2 on Apple
Silicon). On macOS, copy it to `DAZStudio6 64-bit/plugins/` and keep the
`libdsp_` prefix. Close Studio before replacing the installed plugin, then
restart Studio to load the rebuilt plugin.

### build.sh convenience script

`build.sh` auto-detects CMake and loads environment variables from `.env`.

**Commands** (first positional argument; defaults to `build`):

| Command | Description |
|---|---|
| `build` | Configure (if needed) and build (default) |
| `install` | Build and copy plugin to DAZ Studio plugins folder |
| `clean` | Delete the build directory and exit |
| `release <tag>` | Build plugin + dazpy wheel, create a GitHub release and attach both |

**Options** (flags, combinable with any command):

| Option | Description |
|---|---|
| `--clean` | Wipe the build directory before building |
| `--reconfigure` | Force CMake configure even if a cache already exists |
| `--debug` | Build Debug config instead of Release |
| `--verbose` | Pass `--verbose` to the CMake build step |
| `--title <title>` | Release title (`release` only; defaults to tag) |
| `--notes <text>` | Release notes text (`release` only) |
| `--update` | Update an existing release instead of creating a new one (`release` only) |
| `--no-wheel` | Skip building the dazpy wheel (`release` only) |
| `--help` | Show usage and exit |

```bash
./build.sh                                             # build
./build.sh build --clean --debug
./build.sh install --clean                             # DAZ Studio must not be running
./build.sh clean
./build.sh release v1.3.0 --title "v1.3.0" --notes "Bug fixes"
./build.sh release v1.3.0 --update                    # replace assets on existing release
./build.sh release v1.3.0 --no-wheel                  # plugin DLL only, skip wheel
```

### Installation

Copy the built plugin to DAZ Studio's plugins folder:

- **Windows:** `C:\Program Files\DAZ 3D\DAZStudio4\plugins\`
- **macOS:** `/Applications/DAZ 3D/DAZStudio4/plugins/`

**Or build and install in one step** (set `DAZ_STUDIO_EXE_DIR` in `.env` first, or `DAZ_STUDIO_EXE_DIR_V6` for `--sdk-version 6`; `install` stops with an error if it is unset):
```bash
./build.sh install

# Clean build + install
./build.sh install --clean
```

> **Note:** `install` requires DAZ Studio to be closed. The script detects if it is running and exits with a clear error rather than failing at link time.

---

## Starting the Server

1. Open DAZ Studio
2. Go to **Window → Panes → Daz Script Server**
3. Configure settings (see [Configuration](#-configuration) below)
4. Click **Start Server**

The server status will show "Running" with active requests counter when started successfully.

---

## ⚙️ Configuration

All settings are persisted via QSettings and restored between DAZ Studio sessions.

### Server Settings

| Setting | Default | Range | Description |
|---------|---------|-------|-------------|
| **Host** | `127.0.0.1` | - | IP address to bind to (`127.0.0.1` for localhost only, `0.0.0.0` for all interfaces) |
| **Port** | `18811` | 1024-65535 | Port number |
| **Queue timeout** | `30` seconds | 5-300 | How long a synchronous request waits for the main thread before `503 STUDIO_BUSY`. Does not limit how long a script runs; the HTTP read timeout is fixed at 30 s |
| **Auto-Start** | Disabled | - | Start server automatically when pane opens |

### 🔐 Authentication

| Setting | Default | Description |
|---------|---------|-------------|
| **Enable Authentication** | ✅ Enabled | Token-based authentication using cryptographically secure tokens (128-bit) |

**Token Security:**
- Auto-generated using OS crypto APIs (Windows: CryptoAPI, macOS/Linux: `/dev/urandom`)
- Stored in `~/.daz3d/dazscriptserver_token.txt`
- File permissions automatically set to `chmod 600` (owner-only) on Unix/macOS
- Copy token from UI using the **Copy** button
- Regenerate with **Regenerate** button if compromised
- ⚠️ **Disable at your own risk** - only on trusted networks

### 🛡️ IP Whitelist

| Setting | Default | Description |
|---------|---------|-------------|
| **Enable IP Whitelist** | ❌ Disabled | Restrict access to specific IP addresses |
| **Allowed IPs** | `127.0.0.1` | Comma-separated list (e.g., `127.0.0.1, 192.168.1.100`) |

- Exact match only (wildcards not supported in v1.2.0)
- Blocked IPs receive HTTP 403 Forbidden
- Checked before authentication on every authenticated route (execute, script
  registry, async requests, render, scene I/O, SSE streams). `/status`,
  `/health` and `/metrics` are public and skip it
- Essential for network-exposed deployments

### 📁 Artifact Folders

| Setting | Default | Description |
|---------|---------|-------------|
| **Only serve artifacts from these folders** | ✅ Enabled | `GET /artifacts` serves a job's declared output only when its real path is inside one of the folders |
| **Folders** | *(empty = defaults)* | `;`-separated list. Defaults: the system temp folder, Documents, Pictures, Desktop and Downloads |

- A job can declare any path as an output, so this is what keeps
  `GET /artifacts` from serving arbitrary files the Studio process can read
- The check runs on the opened file's real path, so symlinks and junctions
  that point out of an allowed folder are refused
- Files under `~/.daz3d` (the API token's folder) are never served, even with
  the restriction off
- A refused file answers HTTP 403 `ARTIFACT_OUTSIDE_ROOTS` and lists as
  `available: false`; `/capabilities` reports `security.artifact_roots`
- Render somewhere else (e.g. `D:/renders`)? Add that folder. The folder list
  applies at server start; the checkbox applies immediately

### ⏱️ Rate Limiting

| Setting | Default | Range | Description |
|---------|---------|-------|-------------|
| **Enable Rate Limiting** | ❌ Disabled | - | Per-IP rate limiting to prevent abuse |
| **Max Requests** | `60` | 10-1000 | Maximum requests per time window |
| **Time Window** | `60` seconds | 10-300 | Time window in seconds |

- Uses sliding window algorithm for accuracy
- Separate tracking per IP address
- Exceeded IPs receive HTTP 429 Too Many Requests
- Logs violations with timestamp and client IP
- Applies to every POST/DELETE route. Polling and streaming GETs
  (`/requests/*`, `GET /scripts`, `/render/{id}/progress`, `/scene/events`)
  aren't rate limited, so a client watching a job isn't throttled

### 🎛️ Advanced Limits

| Setting | Default | Range | Description |
|---------|---------|-------|-------------|
| **Max Concurrent Requests** | `10` | 5-50 | Maximum simultaneous requests |
| **Max Request Body Size** | `5` MB | 1-50 | Maximum request body size, enforced on every route while the body is read (HTTP 413, `BODY_TOO_LARGE`) |
| **Max Script Text Length** | `1024` KB (1 MB) | 100-10240 | Maximum inline script size |

**Protection:**
- Prevents resource exhaustion
- Returns appropriate HTTP errors (413, 429)
- Use `scriptFile` for larger scripts

### 📊 Monitoring

- **Active Request Counter** - Real-time display: "Active Requests: 2 / 10"
- **Request Log** - Detailed log with:
  - Timestamps (HH:mm:ss)
  - Client IP addresses
  - Status codes (OK, ERR, WARN, AUTH FAILED, BLOCKED, RATE LIMIT)
  - Duration (milliseconds)
  - Request IDs (8-character UUID)
  - Script identifiers
- **Log Management** - Maximum 1000 lines, auto-remove old entries, "Clear Log" button

**Important:** Configuration changes (except auto-start) require stopping and restarting the server to take effect.

---

## 📡 API Reference

### Base URL
```
http://127.0.0.1:18811
```

### Authentication

All endpoints except `/status`, `/health`, and `/metrics` require authentication when enabled:

**Header Options:**
- `X-API-Token: YOUR_TOKEN_HERE`
- `Authorization: Bearer YOUR_TOKEN_HERE`

### HTTP Status Codes

| Code | Meaning |
|------|---------|
| `200` | Success (check `success` field in response) |
| `400` | Bad Request (malformed JSON, invalid parameters) |
| `401` | Unauthorized (missing or invalid token) |
| `403` | Forbidden (IP not whitelisted) |
| `404` | Not Found (unknown script, request, route or artifact) |
| `409` | Conflict (`Idempotency-Key` still in flight; `/dialog/respond` refused: no dialog, title changed, no such button; `/dialog/rules` refused: protected dialog or rule limit) |
| `410` | Gone (declared artifact file deleted) |
| `413` | Payload Too Large (request body exceeds limit) |
| `422` | Unprocessable (`Idempotency-Key` reused with a different body) |
| `423` | Locked (`MODAL_BLOCKED`: Studio shows a modal dialog waiting for input; answer it with `POST /dialog/respond`) |
| `429` | Too Many Requests (concurrent or rate limit exceeded) |
| `503` | Service Unavailable (`STUDIO_BUSY`: main thread busy, or job queue full) |

---

### `GET /status`

**Purpose:** Check if server is running
**Authentication:** Not required

**Response:**
```json
{
  "running": true,
  "version": "2.0.0"
}
```

---

### `GET /health`

**Purpose:** Health check for monitoring and load balancers
**Authentication:** Not required

**Response:**
```json
{
  "status": "ok",
  "version": "2.20.0",
  "running": true,
  "auth_enabled": true,
  "active_requests": 0,
  "uptime_seconds": 3600,
  "server_instance_id": "srv-bed6d08ff115f4b6",
  "scene_revision": 666,
  "script_running_ms": null,
  "main_thread_state": "ready",
  "main_thread_stall_ms": 95,
  "modal": null
}
```

`main_thread_state` is `ready`, `busy` (a script is running or the main
thread missed its heartbeat), or `modal_blocked` (a dialog is waiting for
input; `modal` then gives its class and how long it has been open).
`script_running_ms` is how long the current main-thread script has run.

---

### `GET /metrics`

**Purpose:** Request statistics and performance tracking
**Authentication:** Not required

**Response:**
```json
{
  "total_requests": 1523,
  "successful_requests": 1489,
  "failed_requests": 28,
  "auth_failures": 6,
  "active_requests": 2,
  "uptime_seconds": 86400,
  "success_rate_percent": 97.77
}
```

**Note:** Counters persist across DAZ Studio restarts (saved to QSettings).

---

### `GET /capabilities`

**Purpose:** Machine-readable discovery of versions, routes, feature flags,
limits and render engines, so clients can adapt instead of hard-coding them
**Authentication:** Required (if enabled). Uses the read chain (IP whitelist +
auth, not rate limited)

**Response** (abridged):
```json
{
  "schema_version": 1,
  "compatibility_hash": "3f9a1c0b7d2e4a55",
  "server": { "name": "DazScriptServer", "version": "2.11.0" },
  "studio": { "version": "4.24.0.3", "sdk_version": "4.5.0.100", "sdk_major": 4,
              "qt_version": "4.8.7", "qt_build_version": "4.8.7" },
  "routes": [ { "method": "POST", "path": "/execute", "auth": true, "kind": "json" } ],
  "plugin_routes": [ { "method": "POST", "path": "/my-exporter/export", "auth": true,
                       "owner": "MyExportServer", "plugin": "my-exporter" } ],
  "companion_plugins": [
    { "name": "my-exporter", "registered": true, "version": "1.0.0",
      "description": "Scene export",
      "routes": [ { "method": "POST", "path": "/my-exporter/export", "auth": true },
                  { "method": "GET", "path": "/my-exporter/export/:id", "auth": true } ] }
  ],
  "features": { "async": true, "report_file": true, "sse_scene_events": true,
                "render_animation": true, "companion_plugins": false },
  "limits": { "max_body_size_mb": 5, "max_script_length_kb": 1024,
              "max_concurrent_requests": 10, "max_batch_variants": 100,
              "max_animation_frames": 1000, "async_max_queue_depth": 100,
              "async_result_ttl_seconds": 3600, "stale_job_timeout_minutes": 30 },
  "rate_limit": { "enabled": false, "max_requests": 60, "window_seconds": 60,
                  "applies_to": "write" },
  "security": { "auth_enabled": true, "ip_whitelist_enabled": false,
                "auth_headers": ["X-API-Token", "Authorization: Bearer"] },
  "render_engines": {
    "registered": [ { "class_name": "DzIrayRenderer", "name": "NVIDIA Iray", "active": true } ],
    "selectable": ["viewport", "iray"],
    "active_class": "DzIrayRenderer",
    "source": "live",
    "read_at": "2026-11-14T18:02:11Z"
  }
}
```

- `limits` reports the current settings, not the compiled defaults.
- `render_engines` is read from `DzRenderMgr` on the main thread.
  `selectable` lists the values `POST /render` accepts for `engine` right now.
  While DAZ Studio is busy (rendering, loading a scene), the server returns the
  last document it built instead of blocking, with `"source": "snapshot"`.
- `compatibility_hash` fingerprints the schema version, the route table
  (including companion-plugin routes) and the feature flags. It doesn't change
  with limits, settings or render engines, so clients can cache their
  route/feature decisions by it.
- `companion_plugins` lists each companion plugin with its version and routes.
  Routes a plugin registered without naming itself (older plugins) are grouped
  by the class of their handler object, with `"registered": false` and
  `"version": null`. `plugin_routes` is the same routes as a flat list.
- Clients must ignore unknown keys. `schema_version` goes up only on breaking
  changes to the document's shape.
- dazpy: `DazClient.capabilities()` / `AsyncDazClient.capabilities()`.

---

### `GET /dialog` and `POST /dialog/respond`

**Purpose:** See and answer the modal dialog Studio is blocked on, so an
unattended job doesn't hang on a prompt
**Authentication:** Required

`GET /dialog` returns the same snapshot a `423 MODAL_BLOCKED` body carries as
`modal`, or `{"active": false}`:

```json
{ "active": true, "class_name": "QMessageBox", "title": "Save Changes?",
  "message": "Save the scene?", "buttons": ["Yes", "No", "Cancel"], "duration_ms": 1830 }
```

`POST /dialog/respond` clicks one of those buttons:

```bash
curl -X POST http://127.0.0.1:18811/dialog/respond -H "X-API-Token: $TOKEN"      -d '{"button": "No", "title": "Save Changes?"}'
# {"success": true, "clicked": "No", "title": "Save Changes?", "class_name": "QMessageBox"}
```

- `button` must equal one label from `buttons` and match exactly one enabled
  button. `title` is optional: with it, the click happens only if the open
  dialog still has that title.
- Nothing is clicked on a 409: `NO_MODAL_DIALOG`, `DIALOG_CHANGED` (`detail`
  names the open dialog) or `DIALOG_BUTTON_UNAVAILABLE` (`detail` lists the
  buttons).
- Neither route is refused with 423, and the click isn't held back behind the
  script that opened the dialog. Each click is logged to the server pane and
  to Studio's `log.txt`. The dialog state is re-read before the response,
  so `GET /dialog` and `/health` show the result at once (or the next
  dialog, if the click opened one).
- Only Qt dialogs are reachable. Native OS dialogs, such as Windows file
  pickers, aren't Qt widgets: they never cause a 423 and can't be answered.
  Progress dialogs aren't answered either (cancel a render with
  `POST /render/{id}/cancel`).

dazpy (needs plugin 2.20.0 or later): `client.dialog()`, `client.respond_to_dialog("No", title="Save Changes?")`,
and a 423 raises `ModalBlockedError` with `.modal`, `.title` and `.buttons`.

---

### `GET`, `POST`, `DELETE /dialog/rules`

**Purpose:** Let a dialog that keeps interrupting an agent be answered
automatically: "when a dialog titled X opens, click Y"
**Authentication:** Required

```bash
curl -X POST http://127.0.0.1:18811/dialog/rules -H "X-API-Token: $TOKEN" \
     -d '{"title": "Joint Limits", "button": "No"}'
# {"success": true, "rule": {"title": "Joint Limits", "button": "No", "added_at": "..."},
#  "replaced": false, "enabled": false}
curl "http://127.0.0.1:18811/dialog/rules" -H "X-API-Token: $TOKEN"
# {"success": true, "enabled": false, "scope": "Studio6", "rules": [...], "recent": [...], "auto_dismissed": 0}
curl -X DELETE "http://127.0.0.1:18811/dialog/rules?title=Joint%20Limits" -H "X-API-Token: $TOKEN"
# {"success": true, "removed": true}
```

- **Nothing is clicked until a person turns it on.** Rules fire only while
  "Auto-dismiss known dialogs using rules" is ticked in the DazScriptServer
  pane (`enabled`). It starts unticked and no route changes it. Known limit:
  a script run through `/execute` or the package runner could still change
  it (such a script could also click any dialog itself).
- When ticked, a newly opened Qt dialog is clicked if its title equals a
  rule's title exactly (after trimming; no partial or case-insensitive
  match) and exactly one visible, enabled button has the rule's label. This
  happens whenever the server is running, including for dialogs you open
  yourself. Each dialog is considered once, when it opens.
- Copy `title` and `button` from `GET /dialog`. One rule per title; adding a
  rule for the same title replaces its button. At most 50 rules
  (`409 DIALOG_RULE_LIMIT`); `title` and `button` at most 256 characters
  each after trimming (`400 INVALID_FIELD`).
- Dialogs that can lose work can't get a rule (`409 DIALOG_RULE_PROTECTED`):
  titles containing overwrite, replace, missing, save, delete, discard, quit
  or exit, and the buttons Don't Save, Discard, Replace, Overwrite, Delete,
  Yes to All and Replace All. These are checked again before every click,
  and a dialog is also never clicked if its message contains one of those
  words or it offers one of those buttons, so a rule on a generic title
  ("DAZ Studio") can't answer a save prompt.
- Each dialog is considered once while it stays open, also after a nested
  dialog it opened closes. A rule that clicks 5 times within 10 s (a dialog
  that reopens after every click) is paused and reported as `paused` until
  you add it again.
- Every auto-click is logged to the pane and `log.txt`, counted in
  `/metrics` as `dialog_auto_dismissed`, and kept in `recent` (last 20).
- Rules and the switch are saved per DAZ Studio major version (`scope`), so
  DS4 and DS6 keep separate lists; named instances share their version's
  list. Settings export/import leaves them out.

dazpy (needs plugin 2.20.0 or later): `client.dialog_rules()`, `client.add_dialog_rule("Joint Limits", "No")`,
`client.remove_dialog_rule("Joint Limits")`.

---

### Request identity, idempotency and errors

MCP servers and other automated clients retry after timeouts and DAZ Studio
restarts. These headers and fields make those retries safe and let you tell a
slow server from a restarted one.

**`server_instance_id`**: a random `srv-…` ID generated each time the server
starts. It's sent as the `X-Server-Instance-Id` header on every response
(errors included) and in the body of `/status`, `/health`, `/capabilities`
(`server.instance_id`) and every job response. If it changes, the server has
restarted, and its in-memory jobs, registered scripts and idempotency records
are gone. Async job records keep the ID of the run that accepted them.

**`X-Correlation-Id`**: send any 1–255 printable-ASCII trace ID (no spaces)
to a job route: `/execute`, `/scripts/{id}/execute`, `/execute/async`,
`/scripts/{id}/async`, `/render`, `/render/batch` or `/render/animation`. The
server echoes it in the response header and as `correlation_id` in the body,
and stores it on the async job, so `GET /requests/{id}/status`, `…/result` and
`GET /requests` return it too. If you don't send one, the server generates a
`cor-…` ID.

**`Idempotency-Key`**: accepted on the async submission routes
(`/execute/async`, `/scripts/{id}/async`, `/render`, `/render/batch`,
`/render/animation`). The rules:

| Situation | Response |
|---|---|
| First request with this key | Handled normally; a 2xx response is remembered for `limits.idempotency_ttl_seconds` (1 h) |
| Same route + same body + same key | The original response, with `"idempotent_replay": true` and header `Idempotent-Replayed: true`. No second job is queued |
| Same key, first request still being handled | `409 IDEMPOTENCY_KEY_IN_FLIGHT` (`retryable: true`, `Retry-After: 1`) |
| Same route + same key, different body | `422 IDEMPOTENCY_KEY_REUSED` |
| Same key on a different route | Independent: keys are scoped per route, so it is a new submission |
| First request failed (4xx/5xx) | Nothing remembered, so a retry runs normally |

The records live in memory only: after a
restart (new `server_instance_id`) the same key submits a new job.

```bash
curl -s -X POST http://127.0.0.1:18811/execute/async \
  -H "X-API-Token: $TOKEN" -H "Idempotency-Key: render-shot-12" \
  -H "X-Correlation-Id: mcp-call-8841" \
  -d '{"script":"Scene.getNumNodes()"}'
# {"request_id":"execute-1b2c3d4e","status":"queued","submitted_at":"…",
#  "server_instance_id":"srv-3f9a1c0b7d2e4a55","correlation_id":"mcp-call-8841",
#  "scene_revision":17}
```

```python
rid = client.execute_async_submit(script, idempotency_key="render-shot-12",
                                  correlation_id="mcp-call-8841")
```

**`scene_revision`**: a counter that starts at 0 on each server start and goes
up on every structural scene change (scene load/clear, node, skeleton, light or
camera added or removed) and after every executed script or job, since a script
can change anything. It's reported on `/status`, `/health` and job responses.
Within one `server_instance_id`, an unchanged value means no change was
observed. Property edits made by hand in the DAZ UI are not counted.

**Retry safety by operation:**

| Operation | Safe to retry? |
|---|---|
| `GET` routes, `DELETE /requests/{id}`, `POST /render/{id}/cancel` | Yes |
| `/execute/async`, `/scripts/{id}/async`, `/render`, `/render/batch`, `/render/animation` | Yes, with `Idempotency-Key`. Without one, a retry queues a second job |
| `/execute`, `/scripts/{id}/execute` | **No.** A retry runs the script again. Use the async route with a key |
| `POST /scripts/register`, `DELETE /scripts/{id}` | Yes (overwrite or delete by name) |
| `POST /scene/save-copy` | Yes (overwrites the same output path) |
| `POST /geometry/frames` | Yes (read-only evaluation) |
| `POST /dialog/respond` | **No.** A retry can click the next dialog. Pass `title` so it can't |

**One error format.** Every failure has the same envelope:

```json
{ "success": false, "error_code": "REQUEST_NOT_FOUND",
  "error": "Request not found (unknown ID, expired after its TTL, or submitted to a previous server instance)",
  "retryable": false, "detail": "execute-1b2c3d4e" }
```

- HTTP-level failures (auth, validation, limits, unknown IDs or routes) use
  4xx/5xx statuses. Job routes add `server_instance_id` and `correlation_id` to
  the error body.
- Script and job failures keep HTTP 200, because the HTTP exchange succeeded,
  and put the same fields in the body: `error_code` is `SCRIPT_ERROR` (the
  script threw), `JOB_CANCELLED` or `JOB_STALE` (stuck-job timeout), and
  `error` holds the script's own message.
- `retryable` is `true` only when an identical retry may succeed:
  `STUDIO_BUSY`, `CONCURRENT_LIMIT_EXCEEDED`, `RATE_LIMIT_EXCEEDED`,
  `SERVER_UNAVAILABLE` (e.g. queue full) and `IDEMPOTENCY_KEY_IN_FLIGHT`.
- Branch on `error_code`, never on `error`, which may be reworded. The full code
  list is in `openapi.yaml` (`ErrorResponse`). dazpy raises
  `ServerResponseError` with `.error_code`, `.detail` and `.retryable`.
- Companion-plugin routes return whatever body their plugin writes. The server
  uses the envelope only for its own errors on those paths (unknown route,
  auth, plugin unloaded).

---

### `POST /execute`

**Purpose:** Execute a DazScript and return the result
**Authentication:** Required (if enabled)

**Request Body:**

**Option 1: Inline script**
```json
{
  "script": "(function(){ return Scene.getNumNodes(); })()",
  "args": { "key": "value" }
}
```

**Option 2: Script file**
```json
{
  "scriptFile": "/absolute/path/to/script.dsa",
  "args": { "key": "value" }
}
```

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `script` | string | one of | Inline DazScript code (max configurable, default 1MB) |
| `scriptFile` | string | one of | Absolute path to `.dsa` file |
| `args` | object | optional | Arguments accessible via `getArguments()[0]` |

**Note:** If both `script` and `scriptFile` are provided, `scriptFile` takes precedence.

**Response:**
```json
{
  "success": true,
  "result": 42,
  "output": ["line 1", "line 2"],
  "error": null,
  "request_id": "a3f2b891",
  "queue_wait_ms": 3,
  "exec_ms": 12
}
```

**Response Fields:**

| Field | Description |
|-------|-------------|
| `success` | `true` if script executed without error |
| `result` | Script's return value, `null` on error |
| `output` | Lines printed via `print()` (max 10,000) |
| `error` | Error message with line number, or `null` |
| `request_id` | Unique 8-character ID for log correlation |
| `queue_wait_ms` | Milliseconds from the request's arrival until Studio's main thread started the script (time spent waiting behind other work) |
| `exec_ms` | Milliseconds the script ran. A large `queue_wait_ms` with a small `exec_ms` means contention, not a slow script |

**Processing Order:**
1. Concurrent limit check
2. IP whitelist check (if enabled)
3. Rate limit check (if enabled)
4. Body size validation
5. Authentication (if enabled)
6. Input validation
7. Script execution

---

## 📦 Script Registry

The script registry allows you to register scripts once and execute them by name/ID on subsequent requests, avoiding retransmission of large script bodies.

**Key Features:**
- Session-only storage (cleared on DAZ Studio restart)
- Clients should re-register on HTTP 404
- Register, list, execute by ID, and delete operations
- Same response format as `/execute`

---

### `POST /scripts/register`

**Purpose:** Register or update a named script
**Authentication:** Required (if enabled)

**Request:**
```json
{
  "name": "scene-info",
  "description": "Return scene node count",
  "script": "(function(){ return { nodes: Scene.getNumNodes() }; })()"
}
```

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | yes | Script ID: 1-64 chars, `[A-Za-z0-9_-]` only |
| `script` | string | yes | DazScript source code |
| `description` | string | no | Human-readable description |

**Response:**
```json
{
  "success": true,
  "id": "scene-info",
  "registered_at": "2026-03-27T10:15:00",
  "updated": false
}
```

**Note:** Re-registering an existing name overwrites the script and sets `updated: true`.

---

### `GET /scripts`

**Purpose:** List all registered scripts
**Authentication:** Required (if enabled)

**Response:**
```json
{
  "scripts": [
    {
      "name": "scene-info",
      "description": "Return scene node count",
      "registered_at": "2026-03-27T10:15:00"
    }
  ],
  "count": 1
}
```

---

### `POST /scripts/{id}/execute`

**Purpose:** Execute a registered script by ID
**Authentication:** Required (if enabled)

**Request:**
```json
{
  "args": { "label": "FN Ethan" }
}
```

**Response:** Same format as `POST /execute`

**Error Response (404):**
```json
{
  "success": false,
  "error": "Script not found: 'scene-info'"
}
```

**Handling 404:** Client should detect 404, re-register scripts, then retry.

---

### `DELETE /scripts/{id}`

**Purpose:** Remove a script from the registry
**Authentication:** Required (if enabled)

**Response:**
```json
{
  "success": true,
  "id": "scene-info"
}
```

**Error Response (404):**
```json
{
  "success": false,
  "error": "Script not found: 'scene-info'"
}
```

---

## ⚡ Async Operations

For long-running scripts (renders, exports, batch jobs), use the async endpoints to avoid blocking the HTTP connection. Scripts still execute serially on DAZ Studio's main thread — async means the HTTP response is returned immediately while execution is queued.

**Typical async workflow:**

```python
import requests, time

BASE = "http://127.0.0.1:18811"
HEADERS = {"X-API-Token": token}

# 1. Submit asynchronously
r = requests.post(f"{BASE}/execute/async", headers=HEADERS,
                  json={"script": "App.getRenderMgr().doRender(); return 'done';"})
req_id = r.json()["request_id"]

# 2. Poll until complete
while True:
    status = requests.get(f"{BASE}/requests/{req_id}/status", headers=HEADERS).json()
    if status["status"] in ("completed", "failed", "cancelled"):
        break
    time.sleep(2)

# 3. Fetch result
result = requests.get(f"{BASE}/requests/{req_id}/result", headers=HEADERS).json()
print(result["result"])
```

**Or use `?wait=true` to long-poll in one step:**

```python
result = requests.get(f"{BASE}/requests/{req_id}/result?wait=true&timeout=300",
                      headers=HEADERS).json()
```

---

### `POST /execute/async`

**Purpose:** Submit an inline script or host-side script file for asynchronous execution
**Authentication:** Required (if enabled)

**Request Body:** Same as `POST /execute`, plus optional `reportFile` for
structured job observation.

`reportFile` is an absolute host-side path to a JSONL file owned by this job.
The server truncates it when the request is accepted. The script may then write
one JSON object per line. The path is injected into the script's argument object
as reserved field `getArguments()[0].__dssReportFile`, so callers do not have to
duplicate it inside `args`:

```jsonl
{"type":"progress","value":0.25,"current":1,"total":4,"phase":"render","message":"Plate 1"}
{"type":"log","level":"info","message":"Loaded scene"}
{"type":"output","path":"C:/renders/run/plate-1.png","kind":"image","label":"plate"}
```

Progress events require either `value` (0–1) or `current` plus `total`. Log
events require `message`. Every write to the file updates the job's
`last_activity_at` (taken from the file's modification time), so a long step
with nothing else to report can write `{"type":"heartbeat"}` to show it is
still alive; unknown event types are otherwise ignored. Output events require `path`; repeating a path updates
that manifest entry. A `manifest` event may provide an `outputs` array. Use a
unique report file for every job. Declared outputs can be downloaded over HTTP;
see [Artifacts](#-artifacts-job-output-downloads).
`reportFile` may not be the submitted `scriptFile`, because the server owns and
truncates the former before the job is queued.

DAZ Studio 6 ingests report events from polling workers, so progress, logs, and
outputs are visible while the main thread is occupied by the script. DAZ Studio
4's JSON parser is main-thread-only; Studio 4 therefore ingests the final report
after execution returns and does not expose report-driven progress while the job
is still running.

**Response (immediate):**
```json
{
  "request_id": "a3f2b891",
  "status": "queued",
  "submitted_at": "2026-04-09T10:15:00"
}
```

---

### `POST /scripts/{id}/async`

**Purpose:** Submit a registered script for asynchronous execution
**Authentication:** Required (if enabled)

**Request Body:** Same as `POST /scripts/{id}/execute`

**Response (immediate):** Same shape as `POST /execute/async`

---

### `GET /requests/{id}/status`

**Purpose:** Poll the status of an async request
**Authentication:** Required (if enabled)

**Response:**
```json
{
  "request_id": "a3f2b891",
  "status": "running",
  "progress": 0.25,
  "progress_supported": true,
  "progress_source": "report",
  "last_activity_at": "2026-04-09T10:15:01",
  "idle_ms": 320,
  "observation": {
    "progress": {"value": 0.25, "current": 1, "total": 4, "phase": "render"},
    "log_tail": [{"level": "info", "source": "script", "message": "Loaded scene"}],
    "log_total": 1,
    "log_truncated": false,
    "output_manifest": {"count": 0, "outputs": []},
    "report_file": "C:/renders/run/job.jsonl"
  },
  "elapsed_ms": 1240,
  "queue_position": 0
}
```

**Status values:**

| Status | Final? | Meaning |
|---|---|---|
| `queued` | no | Waiting for the main thread |
| `running` | no | Executing |
| `cancel_requested` | no | Cancel asked while running; waiting for the script to return |
| `stale` | no | Running past the stale timeout; `success: false`, but can still change to its real outcome |
| `completed` | yes | Finished successfully |
| `failed` | yes | Script error |
| `cancelled` | yes | Work really stopped: cancelled while queued, or a render aborted after a cancel |
| `completed_after_cancel_request` | yes | Cancel was asked but the script finished; result kept |
| `completed_after_stale` | yes | Finished after being marked stale; result kept |

Once set, `cancel_requested_at` and `stale_at` stay in status and result responses.

`queue_position` is only meaningful when `status` is `queued`.

**Progress and liveness fields** (status, result and `GET /requests` entries):

| Field | Meaning |
|---|---|
| `progress_source` | `frames` (animation render: one step per frame), `report` (the job's `reportFile` progress events), or `none` |
| `progress_supported` | `true` when `progress` can move while the job runs: animation renders, and `report` jobs on Studio 6. Studio 4 parses a report only after the script returns, and a single-frame render has only start and finish, so those are `false` |
| `last_activity_at` | Latest sign of life: start, a frame boundary, a report-file write, a printed line (Studio 4 only), or completion. `null` while queued |
| `idle_ms` | Milliseconds since `last_activity_at`; present only while the job is running, `cancel_requested` or `stale` |

A growing `idle_ms` on a job with `progress_supported: true` means it has
stopped reporting, which tells you more than `elapsed_ms` alone. For
animation renders, `observation.progress` reads
`{"value": 0.4, "current": 2, "total": 5, "frame": 3, "phase": "rendering",
"message": "Rendering frame 3 of 5"}`: `current` counts finished frames and
`frame` is the one rendering now. On completion it becomes `current == total`
with `phase: "done"`.

---

### `GET /requests/{id}/result`

**Purpose:** Fetch the final result of an async request
**Authentication:** Required (if enabled)

**Query Parameters:**

| Parameter | Default | Description |
|-----------|---------|-------------|
| `wait` | `false` | Block until the request completes |
| `timeout` | `300` | Max seconds to wait when `wait=true` |

**Response (completed):**
```json
{
  "success": true,
  "result": "done",
  "output": [],
  "error": null,
  "request_id": "a3f2b891",
  "duration_ms": 45230,
  "queue_wait_ms": 120,
  "exec_ms": 45100,
  "completed_at": "2026-04-09T10:15:47",
  "status": "completed"
}
```

`queue_wait_ms` runs from the submit request's arrival until the job started
and `exec_ms` is how long it ran (also on `/requests/{id}/status` once the job
has started). A job cancelled while queued has neither.

Completed, failed, and cancelled results also include `observation`. The log
tail is capped at the newest 100 entries; `log_total` and `log_truncated` make
the loss explicit. Ordinary captured `print()` output is folded into the same
tail at completion while remaining available in the legacy `output` field.

Returns HTTP 404 if the request ID is unknown or has been purged (TTL: 1 hour).

---

### `DELETE /requests/{id}`

**Purpose:** Cancel a queued or running async request
**Authentication:** Required (if enabled)

**Cancellation behaviour:**
- `queued` → removed from the queue; status `cancelled`
- `running` → status `cancel_requested`; render jobs also get `killRender()`.
  A running script can't be interrupted, so poll the request for its real
  outcome (`cancelled`, `completed_after_cancel_request` or `failed`).
  Cancelling again while `cancel_requested` is a no-op that returns 200.
- finished → 400

**Response (running request):**
```json
{
  "request_id": "a3f2b891",
  "status": "cancel_requested",
  "message": "Cancellation requested; a running script cannot be interrupted and will finish on its own. Poll the request for the final outcome.",
  "cancel_requested_at": "2026-04-09T10:15:05"
}
```

A queued request answers with `"status": "cancelled"` and also includes `cancelled_at`.

---

### `GET /requests`

**Purpose:** List all active and recently completed async requests
**Authentication:** Required (if enabled)

**Response:**
```json
{
  "requests": [
    {
      "request_id": "a3f2b891",
      "status": "running",
      "submitted_at": "2026-04-09T10:15:00",
      "elapsed_ms": 1240
    }
  ],
  "total": 1,
  "queued": 0,
  "running": 1,
  "completed": 0
}
```

**Note:** Completed, failed, and cancelled requests are automatically purged after 1 hour.

---

## 📦 Artifacts (job output downloads)

Clients that don't share a filesystem with DAZ Studio (an MCP sidecar, a
container, another machine) can download a job's outputs over HTTP. Only files
the job **declared** can be fetched:

- outputs declared in its `reportFile` (`output` / `manifest` events), and
- for render jobs, the `output_path` (`/render`, `kind: "render"`) or
  `output_paths` (`/render/animation`, `kind: "frame"`) it wrote. A render that
  reports `success: false` declares nothing.

Each `observation.output_manifest.outputs[]` entry carries an `artifact_id`
(its position in the manifest; re-declaring a path keeps the ID) and a `url`.
The URL takes IDs only, never paths, so a client can't name an undeclared file.
Both routes use the read middleware chain (IP whitelist, then auth) and are not
rate limited. Artifact records expire with the job (1 hour).

### `GET /artifacts/{id}`

Lists the job's artifacts with file metadata read at request time:

```json
{
  "success": true,
  "request_id": "rnd-3f2a91c0",
  "status": "completed",
  "count": 1,
  "artifacts": [
    {
      "artifact_id": "0",
      "url": "/artifacts/rnd-3f2a91c0/0",
      "path": "C:/renders/shot-01.png",
      "kind": "render",
      "filename": "shot-01.png",
      "content_type": "image/png",
      "size": 482113,
      "available": true,
      "thumbnail_supported": true
    }
  ]
}
```

A `/render` (or `/render/batch` variant) with Iray canvases on also lists each
canvas EXR it wrote, `<dir>/<base>_canvases/<base>-<name>-<type>.exr`, with
`kind` `canvas`, `label` the canvas type (such as `Depth` or `Normal`) and
`metadata.canvas_name` its name.

`available` is false (and `size` null) when the declared path is missing, is a
directory, or is not absolute. `thumbnail_supported` says whether `?thumbnail`
should work (see below). It is judged by extension and size only; the content
is checked when a thumbnail is requested.

### `GET /artifacts/{id}/{artifact_id}`

Streams the file with `Content-Type` (by extension), `Content-Length`,
`Accept-Ranges: bytes` and `Content-Disposition: inline; filename=...`.

- `Range: bytes=0-1023`, `bytes=1024-` and `bytes=-512` return `206` with
  `Content-Range`. A range outside the file returns `416`.
- `HEAD` returns the headers without the body.

| Situation | Response |
|---|---|
| Unknown or expired job | `404 REQUEST_NOT_FOUND` |
| Job declared no such artifact | `404 ARTIFACT_NOT_FOUND` |
| ID isn't 1-64 chars of `A-Z a-z 0-9 - _` (e.g. `..`, `a.png`) | `400 INVALID_FIELD` |
| Declared file is missing, a directory, or a relative path | `410 ARTIFACT_UNAVAILABLE` |
| File's real path is outside the [allowed artifact folders](#-artifact-folders), or under `~/.daz3d` | `403 ARTIFACT_OUTSIDE_ROOTS` |

### Thumbnails: `GET /artifacts/{id}/{artifact_id}?thumbnail=<px>`

Returns a scaled copy of an image artifact instead of the file, for previews
of renders that may be thousands of pixels across.

- `thumbnail` is the longest edge in pixels, 16-1024. The aspect ratio is kept
  and the image is never upscaled (a 300×150 render at `thumbnail=1024` stays
  300×150).
- `format=png` (default, keeps alpha) or `format=jpeg` (quality 85, alpha
  flattened onto white).
- The source needs an extension listed in `/capabilities`
  `thumbnail_source_formats`, which are the Qt image plugins this Studio has
  loaded. PNG, JPEG, BMP and TIFF are typical; EXR and HDR usually aren't. It
  must also be at most 64 MB (`limits.thumbnail_max_source_mb`) and 100
  megapixels.
- Decoding runs on Studio's main thread, because Qt's image code isn't proven
  safe on the server's worker threads under Qt 4.8. The server reads the
  file on the worker and only hands the decode and scale to the main thread.
  While the main thread is busy (rendering, loading a scene, running a long
  job), or if it doesn't get to the request within 10 s, the answer is
  `503 STUDIO_BUSY` with `Retry-After`.
- Thumbnails are cached in memory per file size and mtime, size and format
  (64 entries). `X-Thumbnail-Cache: hit|miss` shows which, and a cached
  thumbnail is served even while Studio is busy.

| Situation | Response |
|---|---|
| `thumbnail` not an integer 16-1024, or `format` not `png`/`jpeg` | `400 INVALID_FIELD` |
| No Qt decoder for the extension, undecodable content, or over the limits | `422 THUMBNAIL_UNSUPPORTED` |
| Studio's main thread busy, or no decode within 10 s | `503 STUDIO_BUSY` (retryable) |

```python
from dazpy import DazClient

client = DazClient()
rid = client.render_submit("C:/renders/shot-01.png", engine="iray")["request_id"]
client.get_request_result(rid, wait=True, wait_timeout=600)

client.list_artifacts(rid)                         # metadata
png = client.download_artifact(rid, 0)             # bytes
client.download_artifact(rid, 0, "local.png")      # stream to a file
head = client.download_artifact(rid, 0, byte_range=(0, 1023))
client.download_artifacts(rid, "out/")             # every available artifact
thumb = client.get_artifact_thumbnail(rid, 0, 256)  # PNG bytes, longest edge 256
client.get_artifact_thumbnail(rid, 0, 512, format="jpeg", dest="preview.jpg")
```

`AsyncDazClient` has the same methods as coroutines.

---

## 🧊 Geometry Frames Export

### `POST /geometry/frames`

**Purpose:** Return the deformed figure mesh (and optionally world-space bone
origins) for a list of frames as one binary payload. Only the figure is
re-evaluated per frame, not the whole scene: about 9 ms per frame on a dressed
Genesis 8 figure, compared with about 232 ms per frame for the equivalent
DazScript loop, with bit-identical values.

**Request Body:**
```json
{
  "frames": [0, 10, 20],
  "node": "Genesis 8 Female",
  "indices": [0, 1, 2],
  "surfaces": ["Face"],
  "bones": ["lHand", "rHand"],
  "resolution": "base",
  "sceneUpdate": true
}
```

| Field | Required | Description |
|---|---|---|
| `frames` | yes | Non-empty list of frame numbers |
| `node` | no | Figure name or label. Default: the first figure (a skeleton without a follow target) |
| `indices` | no | Vertex subset to return |
| `surfaces` | no | Adds every vertex of these surfaces to the subset |
| `bones` | no | Bones whose world-space origins are returned per frame |
| `resolution` | no | `"base"` (default) or `"current"`. `"base"` switches Resolution Level to Base only if the cached mesh isn't already the base cage (rare, about 1 s) |
| `sceneUpdate` | no | Default `true`. `false` skips the final Scene update (about 130 ms); for back-to-back calls, let only the last one update |
| `channels` | no | Override channels: `{"bone": "lIndex2", "property": "XRotate"}`, `{"node": "name/label", "property": p}`, `{"morph": "name/label"}` or `{"property": p}` on the figure. Properties and morphs match by name, then label. At most 1000 |
| `values` | with `channels` | Override sets: one row per set, one number per channel |
| `vertices` | no | Default `true`. `false` returns bone origins only and skips the mesh deformation (`numVerts` is 0), for pure bone IK. Needs `bones`; not with `indices`/`surfaces` |

Without `indices` or `surfaces`, all vertices are returned. The original frame
and resolution level are restored afterwards.

**Channel overrides.** With `channels` + `values`, every frame is evaluated
once per override set, with the set's values written to each channel's own
(local) value at that frame's time; ERC and limits apply as when set from
DazScript. Use it to sample poses without a DazScript loop. Before the next
frame every channel is restored: a key that existed gets its value back, a key
the override created is deleted, and a keyless channel loses the keys again
and gets its value back. Frames × sets may not exceed 10000. The payload is
then version 2 (below); its `mismatches` field counts restores the server
could not verify and should be 0.

**Bones only.** `"vertices": false` skips the mesh deformation and returns
only the `bones` origins, which a bone IK loop needs. The layout is
unchanged: `numVerts` is 0 and the vertex sections are empty. It works with
and without override sets.

**Response 200** (`application/octet-stream`, little-endian):

```
char    magic[4]      "DZGF"
uint32  version       1 without override sets, 2 with
uint32  numFrames
uint32  numVerts      vertices per evaluation (subset size if a subset was given)
uint32  numBones
uint32  flags         bit 0: index section present, bit 1: override sets
uint32  numSets       v2: override sets per frame (v1: 0)
uint32  mismatches    v2: channel restores that could not be verified (v1: 0)
int32   frames[numFrames]
uint32  indices[numVerts]                   only if flags & 1
v1: float32 verts[numFrames][numVerts][3]
    float32 bones[numFrames][numBones][3]
v2: float32 verts[numFrames][numSets][numVerts][3]
    float32 bones[numFrames][numSets][numBones][3]
```

Errors use the usual JSON error body (for example a missing `frames` field, an
invalid `resolution`, or `figure not found`).

**dazpy:**

```python
from dazpy import DazClient

with DazClient() as client:
    gf = client.export_geometry_frames([0, 10, 20], bones=["lHand", "rHand"])
    print(gf.frame(10)[0])     # (x, y, z) of vertex 0 at frame 10
    print(gf.bone("lHand"))    # lHand origin for each frame

    # Two poses of the left index finger at frame 0, scene left untouched.
    # vertices=False skips the mesh: only bone origins come back.
    gf = client.export_geometry_frames(
        [0], bones=["lIndex3"], vertices=False,
        channels=[{"bone": "lIndex2", "property": "XRotate"}],
        values=[[0], [60]])
    print(gf.sets[1].bone("lIndex3"))  # fingertip origin with the bend
    assert gf.restore_mismatches == 0
```

---

## 🔔 Scene Events (SSE)

`GET /scene/events` opens a persistent HTTP connection and streams DAZ Studio scene-change notifications as **Server-Sent Events**. Each event is a UTF-8 line in the form:

```
data: {"type":"node.added","ts":1716307200123,"data":{"node_id":"0x1a2b3c4d","node_name":"Genesis 9","node_type":"DzFigure"}}

```

A `:keepalive` comment is sent every 3 seconds of idle time so clients can detect disconnects without sending an event:

```
:keepalive

```

The connection stays open until the client disconnects or the server is stopped. All configured security checks (auth, IP whitelist) apply.

---

### `GET /scene/events`

**Purpose:** Subscribe to real-time scene-change notifications
**Authentication:** Required (if enabled)

**Query Parameters:**

| Parameter | Default | Description |
|-----------|---------|-------------|
| `filter` | _(all)_ | Comma-separated list of event categories to receive. Omit to receive all. |

**Filter categories:**

| Value | Events included |
|-------|----------------|
| `node` | `node.added`, `node.removed` |
| `skeleton` | `skeleton.added`, `skeleton.removed` |
| `light` | `light.added`, `light.removed` |
| `camera` | `camera.added`, `camera.removed` |
| `selection` | `selection.list_changed`, `selection.primary_changed` |
| `scene` | `scene.loading`, `scene.loaded`, `scene.saving`, `scene.saved`, `scene.clear_starting`, `scene.cleared` |
| `time` | `time.changed` _(debounced 150 ms)_, `playback.started`, `playback.finished` |
| `render` | `render.started`, `render.finished` |

**Response headers:**
```
Content-Type: text/event-stream
Cache-Control: no-cache
Transfer-Encoding: chunked
```

---

### Event reference

Every event shares the same envelope:

```json
{
  "type": "node.added",
  "ts": 1716307200123,
  "data": { ... }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `type` | string | Dot-namespaced event name (see table below) |
| `ts` | integer | Unix timestamp in milliseconds |
| `data` | object | Event-specific payload (see below) |

**Node payload** (for `node.*`, `skeleton.*`, `light.*`, `camera.*`):

```json
{
  "node_id":   "0x1a2b3c4d",
  "node_name": "Genesis 9",
  "node_type": "DzFigure"
}
```

`node_id` is a session-stable hex pointer. Use it to correlate add/remove events for the same node within a session.

**Scene-save payload** (`scene.saving`, `scene.saved`):

```json
{ "filename": "/Users/me/Documents/MyScene.duf" }
```

**Time payload** (`time.changed`):

```json
{ "time_ticks": 4800, "time_secs": 1.0 }
```

`time.changed` is debounced — during playback it fires at most once per 150 ms regardless of frame rate.

**Empty payload** — all other events (`node.removed`, `selection.*`, `scene.loading`, `scene.loaded`, `scene.cleared`, `playback.*`, `render.*`):

```json
{}
```

**Full event type table:**

| `type` | Category | Payload fields |
|--------|----------|----------------|
| `node.added` | `node` | `node_id`, `node_name`, `node_type` |
| `node.removed` | `node` | `node_id`, `node_name`, `node_type` |
| `skeleton.added` | `skeleton` | `node_id`, `node_name`, `node_type` |
| `skeleton.removed` | `skeleton` | `node_id`, `node_name`, `node_type` |
| `light.added` | `light` | `node_id`, `node_name`, `node_type` |
| `light.removed` | `light` | `node_id`, `node_name`, `node_type` |
| `camera.added` | `camera` | `node_id`, `node_name`, `node_type` |
| `camera.removed` | `camera` | `node_id`, `node_name`, `node_type` |
| `selection.list_changed` | `selection` | _(empty)_ |
| `selection.primary_changed` | `selection` | `node_id`, `node_name`, `node_type` (or `{}` if deselected) |
| `scene.loading` | `scene` | _(empty)_ |
| `scene.loaded` | `scene` | _(empty)_ |
| `scene.saving` | `scene` | `filename` |
| `scene.saved` | `scene` | `filename` |
| `scene.clear_starting` | `scene` | _(empty)_ |
| `scene.cleared` | `scene` | _(empty)_ |
| `time.changed` | `time` | `time_ticks`, `time_secs` |
| `playback.started` | `time` | _(empty)_ |
| `playback.finished` | `time` | _(empty)_ |
| `render.started` | `render` | _(empty)_ |
| `render.finished` | `render` | _(empty)_ |

---

### Scene Events — Client Examples

#### curl

```bash
TOKEN=$(cat ~/.daz3d/dazscriptserver_token.txt)

# All events
curl -N -H "X-API-Token: $TOKEN" http://127.0.0.1:18811/scene/events

# Node and scene events only
curl -N -H "X-API-Token: $TOKEN" \
  "http://127.0.0.1:18811/scene/events?filter=node,scene"
```

#### Python — requests (no extra dependencies)

```python
import requests, json, os

token = open(os.path.expanduser("~/.daz3d/dazscriptserver_token.txt")).read().strip()

with requests.get(
    "http://127.0.0.1:18811/scene/events",
    headers={"X-API-Token": token},
    stream=True,
    timeout=None,
) as resp:
    resp.raise_for_status()
    for raw in resp.iter_lines():
        if not raw or raw.startswith(b":"):  # skip keepalives and blank lines
            continue
        if raw.startswith(b"data: "):
            event = json.loads(raw[6:])
            print(f"{event['type']}: {event['data']}")
```

#### Python — sseclient (cleaner API)

```bash
pip install sseclient-py
```

```python
import sseclient, requests, os

token = open(os.path.expanduser("~/.daz3d/dazscriptserver_token.txt")).read().strip()

response = requests.get(
    "http://127.0.0.1:18811/scene/events?filter=node,selection,scene",
    headers={"X-API-Token": token},
    stream=True,
)
client = sseclient.SSEClient(response)

for event in client.events():
    import json
    data = json.loads(event.data)
    print(data["type"], data["data"])
```

#### JavaScript — EventSource (browser)

The browser's built-in `EventSource` does not support custom headers, so pass the token as a query parameter instead (requires auth to accept it — which DazScriptServer does not currently support). Use `fetch` with `ReadableStream` for authenticated SSE from a browser:

```javascript
const token = "your-token-here";

const response = await fetch(
  "http://127.0.0.1:18811/scene/events?filter=node,scene",
  { headers: { "X-API-Token": token } }
);

const reader = response.body.getReader();
const decoder = new TextDecoder();
let buffer = "";

while (true) {
  const { done, value } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });

  const lines = buffer.split("\n");
  buffer = lines.pop();               // keep incomplete last line

  for (const line of lines) {
    if (line.startsWith("data: ")) {
      const event = JSON.parse(line.slice(6));
      console.log(event.type, event.data);
    }
  }
}
```

#### Node.js

```javascript
const http = require("http");
const fs   = require("fs");
const os   = require("os");

const token = fs.readFileSync(`${os.homedir()}/.daz3d/dazscriptserver_token.txt`, "utf8").trim();

const req = http.request(
  { hostname: "127.0.0.1", port: 18811, path: "/scene/events", method: "GET",
    headers: { "X-API-Token": token, Accept: "text/event-stream" } },
  (res) => {
    let buf = "";
    res.on("data", (chunk) => {
      buf += chunk.toString();
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (line.startsWith("data: ")) {
          const event = JSON.parse(line.slice(6));
          console.log(event.type, event.data);
        }
      }
    });
  }
);
req.end();
```

---

### Notes

- **Multiple concurrent subscribers** are supported — each `GET /scene/events` request is independent.
- **High-frequency signals** (`timeChanging` during playback, `nodeSelectionListChanged` during multi-select) are debounced before dispatch so clients are not flooded.
- **Server stop** closes all open SSE connections cleanly; clients should reconnect automatically.
- **Reverse proxy:** If using nginx in front of the server, add `proxy_buffering off` and `proxy_http_version 1.1` to the SSE location block (see [Reverse Proxy Setup](#reverse-proxy-setup-https)).

---

## 🔒 Security Features

### Built-In Security

- **Cryptographically Secure Tokens** - 128-bit entropy using OS crypto APIs
- **IP Whitelist** - Exact IP matching for access control
- **Per-IP Rate Limiting** - Sliding window algorithm prevents brute force
- **Input Validation** - Request body, script size, and file path validation
- **Audit Logging** - All requests, auth failures, and blocked IPs logged
- **Concurrent Request Limiting** - Prevents resource exhaustion attacks
- **File Permissions** - Automatic `chmod 600` on token files (Unix/macOS)

### What's NOT Included

- **HTTPS/TLS** - Use a reverse proxy (nginx, Apache) for encryption
- **X-Forwarded-For** - IP whitelist uses direct TCP connection IP only
- **User Accounts** - Single token for all authenticated access
- **Persistent Sessions** - Each request is independently authenticated

---

## 🛡️ Security Best Practices

### Localhost-Only Access (Most Secure)

For controlling DAZ Studio from the same machine:

1. ✅ Keep host set to `127.0.0.1` (default)
2. ✅ Keep authentication enabled (default)
3. ✅ Protect token file (`~/.daz3d/dazscriptserver_token.txt`)
4. ℹ️ IP whitelist and rate limiting are optional

### Network Access (Remote Clients)

For controlling DAZ Studio from other machines:

1. ✅ Change host to `0.0.0.0` (accept external connections)
2. ✅ **Required:** Enable IP whitelist with specific allowed IPs
3. ✅ **Required:** Keep authentication enabled
4. ✅ **Recommended:** Enable rate limiting (e.g., 60 requests / 60 seconds)
5. ✅ **Recommended:** Use firewall rules to restrict port access
6. ⚠️ **Never** expose to the public internet without additional security (VPN, reverse proxy with HTTPS)

### Token Security

| Do | Don't |
|----|-------|
| ✅ Treat token like a password | ❌ Commit to version control |
| ✅ Copy from UI or token file | ❌ Share publicly or in logs |
| ✅ Use "Regenerate" if compromised | ❌ Email or message token |
| ✅ Set `chmod 600` on Unix/macOS | ❌ Use same token across environments |
| ✅ Restrict file access on Windows | ❌ Disable auth on untrusted networks |

**Token File Locations:**
- Unix/macOS: `~/.daz3d/dazscriptserver_token.txt`
- Windows: `%USERPROFILE%\.daz3d\dazscriptserver_token.txt`

### Monitoring & Auditing

- ✅ Check request log regularly for suspicious activity
- ✅ Monitor `/metrics` for high failure rates or auth failures
- ✅ Set up alerts for unusual patterns (rate limit violations, auth failures)
- ✅ Review BLOCKED and AUTH FAILED entries in the log

---

## 💻 Client Examples

The repository includes example clients in multiple languages.

### Python — dazpy SDK

**Install:**
```bash
pip install dazpy-*.whl      # from the release page
# or: pip install -e .       # from source
```

**Files:**
- `tests/test_dazpy_*.py` — SDK unit tests, split by domain (mock-based, no server needed); shared fakes in `tests/dazpy_fakes.py`
- `tests/test_dazpy_integration.py` — SDK integration tests (requires running server)

**Usage:**
```python
from dazpy import DazClient, DazScene

client = DazClient()          # auto-loads token
scene  = DazScene(client)

# Inspect scene
print(scene.num_nodes(), "nodes")
for node in scene.nodes():
    print(node.label(), node.position())

# Pose a figure
figure = scene.find_skeleton_by_label("Genesis 9")
with scene.undo("T-pose arms"):
    figure.find_bone("lShldrBend").set_local_rotation(0, 0, -90)
    figure.find_bone("rShldrBend").set_local_rotation(0, 0,  90)

# Adjust morphs
smile = figure.find_modifier("PHMSmileOpen")
smile.set_value(0.75)

# Render asynchronously
from dazpy import execute_long
result = execute_long(client, "App.getRenderMgr().doRender(); return 'done';",
                      timeout=300.0)
```

### Python — Raw HTTP

**Files:**
- `tests.py` — Unified test runner (`unit`, `api`, `integration` suites)
- `tests/test_api.py` — Raw HTTP API test suite (`python tests.py api`)
- `tests/test_performance.py` — Performance benchmarks and load tests

**Usage:**
```python
import requests
import os

token_path = os.path.expanduser("~/.daz3d/dazscriptserver_token.txt")
with open(token_path) as f:
    token = f.read().strip()

response = requests.post(
    "http://127.0.0.1:18811/execute",
    headers={"X-API-Token": token},
    json={"script": "(function(){ return 'Hello!'; })()", "args": {}}
)
print(response.json())
```

### JavaScript/Node.js

**File:** `test-client.js`

**Requirements:** Node.js 18+ (built-in fetch) or `npm install node-fetch`

**Usage:**
```javascript
const fs = require('fs');
const os = require('os');

const tokenPath = `${os.homedir()}/.daz3d/dazscriptserver_token.txt`;
const token = fs.readFileSync(tokenPath, 'utf8').trim();

const response = await fetch('http://127.0.0.1:18811/execute', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'X-API-Token': token
  },
  body: JSON.stringify({
    script: "(function(){ return 'Hello from Node.js!'; })()"
  })
});

const result = await response.json();
console.log(result);
```

### PowerShell

**File:** `test-client.ps1`

**Compatible:** PowerShell 5.1+ and PowerShell Core 6+

**Usage:**
```powershell
$tokenPath = "$env:USERPROFILE\.daz3d\dazscriptserver_token.txt"
$token = Get-Content $tokenPath

$body = @{
    script = "(function(){ return 'Hello there from PowerShell!'; })()"
} | ConvertTo-Json

$response = Invoke-RestMethod `
    -Uri "http://127.0.0.1:18811/execute" `
    -Method Post `
    -Headers @{"X-API-Token" = $token} `
    -ContentType "application/json" `
    -Body $body

$response
```

**Running examples:**
```bash
# Unit tests, including dazpy (no server needed)
python tests.py unit

# Raw HTTP API tests (requires server running)
python tests.py api

# dazpy integration tests (requires DAZ Studio running)
python tests.py integration

# Performance benchmarks and load tests
python tests/test_performance.py
python tests/test_performance.py --quick   # fewer iterations, suitable for CI

# Node.js
node test-client.js

# PowerShell
powershell -ExecutionPolicy Bypass -File test-client.ps1
# Or PowerShell Core:
pwsh test-client.ps1
```

All examples include error handling, argument passing, and output capture.

---

## Writing Scripts

### Accessing Arguments

Arguments are available via `getArguments()[0]`:

```javascript
var args = getArguments()[0];
print("Hello, " + args.name);
return args.value * 2;
```

### Returning Values

Wrap scripts in an IIFE (Immediately Invoked Function Expression):

```javascript
(function(){
    var node = Scene.findNodeByLabel("FN Ethan");
    return {
        label: node.getLabel(),
        position: node.getWSPos()
    };
})()
```

### Error Handling

Throw errors to populate the `error` field:

```javascript
var args = getArguments()[0];
if (!args.label) {
    throw new Error("label is required");
}

var node = Scene.findNodeByLabel(args.label);
if (!node) {
    throw "Node not found: " + args.label;
}

return node.getLabel();
```

### Using Include

Use `scriptFile` (not inline `script`) for scripts that use `include()`:

```javascript
// File: /path/to/main.dsa
var includeDir = DzFile(getScriptFileName()).path();
include(includeDir + "/utils.dsa");

var args = getArguments()[0];
return myUtilFunction(args);
```

**Request:**
```json
{
  "scriptFile": "/path/to/main.dsa",
  "args": { "value": 42 }
}
```

### Script Registry Pattern

Register once, call many times:

```python
import requests
import os

token_path = os.path.expanduser("~/.daz3d/dazscriptserver_token.txt")
with open(token_path) as f:
    token = f.read().strip()

BASE = "http://127.0.0.1:18811"
HEADERS = {"X-API-Token": token}

def register_scripts():
    """Register all scripts on startup or after 404."""
    requests.post(f"{BASE}/scripts/register", headers=HEADERS, json={
        "name": "node-count",
        "script": "(function(){ return Scene.getNumNodes(); })()"
    })

def call_script(name, args=None):
    """Execute a registered script by name."""
    r = requests.post(
        f"{BASE}/scripts/{name}/execute",
        headers=HEADERS,
        json={"args": args or {}}
    )

    # Handle DAZ Studio restart (registry cleared)
    if r.status_code == 404:
        register_scripts()
        r = requests.post(
            f"{BASE}/scripts/{name}/execute",
            headers=HEADERS,
            json={"args": args or {}}
        )

    r.raise_for_status()
    return r.json()["result"]

# Initialize
register_scripts()

# Use
node_count = call_script("node-count")
print(f"Scene has {node_count} nodes")
```

### Rendering Example

```javascript
(function(){
    var args = getArguments()[0];

    // Load scene
    Scene.load(args.scenePath);

    // Configure render settings
    var renderMgr = App.getRenderMgr();
    var renderOptions = renderMgr.getRenderOptions();
    renderOptions.setImageFilename(args.outputPath);
    renderOptions.setImageSize(args.width, args.height);

    // Trigger render (blocks until complete)
    renderMgr.doRender(renderOptions);

    return { status: "complete", output: args.outputPath };
})()
```

**Note:** Renders block the request until complete. Use appropriate timeout settings (30-300 seconds).

---

## 🔧 Troubleshooting

### Server Won't Start

**"Port already in use" or "Failed to bind":**
- Another application is using the port
- Check if another DAZ Studio instance is running the plugin
- Try a different port number
- Check what's using the port:
  - Windows: `netstat -ano | findstr :18811`
  - macOS/Linux: `lsof -i :18811` or `netstat -an | grep 18811`

**Server starts but immediately stops:**
- Check DAZ Studio log for error messages
- Verify permissions to bind to the configured host/port
- Ports < 1024 require root privileges (use ports > 1024)

### Connection Refused

**Cannot connect from localhost:**
- Verify server is running (check UI status)
- Verify correct port (default: 18811)
- Check host is `127.0.0.1` or `0.0.0.0`
- Firewall may be blocking (add exception for DAZ Studio)

**Cannot connect from remote machine:**
- Verify host is `0.0.0.0` (not `127.0.0.1`)
- Check IP whitelist includes client IP
- Verify firewall allows incoming connections on the port
- Verify network routing between client and server

### Authentication Errors (HTTP 401)

**"Invalid or missing authentication token":**
- Verify token file exists: `~/.daz3d/dazscriptserver_token.txt`
- Copy token exactly from UI or file (no extra spaces)
- Use correct header: `X-API-Token: <token>` or `Authorization: Bearer <token>`
- If token file is corrupted, use "Regenerate" button
- Verify authentication is enabled in UI

### HTTP 403 Forbidden

**"IP not whitelisted":**
- IP whitelist is enabled and your IP is not in the list
- Add client IP to whitelist (comma-separated)
- Check actual IP (may differ due to NAT/proxy)
- Temporarily disable IP whitelist for testing

### HTTP 429 Too Many Requests

**"Rate limit exceeded":**
- Per-IP rate limit exceeded
- Wait for time window to expire (default: 60 seconds)
- Increase max requests or time window
- Temporarily disable rate limiting for testing

**"Maximum concurrent requests limit reached":**
- Too many scripts running simultaneously
- Wait for requests to complete
- Increase max concurrent requests
- Optimize scripts for faster execution
- Add delays between requests in client

### HTTP 413 Payload Too Large

**"Request body too large":**
- Request exceeds configured max (default: 5MB)
- Increase max body size in Advanced Limits
- For large scripts, use `scriptFile` instead of inline `script`

### Script Execution Errors

**"Script execution failed" or error in response:**
- Check `error` field for details (includes line number)
- Verify script syntax is valid DazScript
- Check referenced files/assets exist
- Review `output` field for print statements
- Test script manually in DAZ Studio Script IDE first

**Script times out:**
- Script exceeds timeout (default: 30 seconds)
- Increase timeout in configuration (max: 300 seconds)
- Optimize script performance
- Break long operations into multiple smaller requests

### Token File Issues

**Token file not created:**
- Plugin may lack write permissions to home directory
- Manually create `~/.daz3d/` directory
- Windows: `%USERPROFILE%\.daz3d\`
- Check DAZ Studio log for permission errors

**Token file permissions warning (Unix/macOS):**
- Plugin automatically sets `chmod 600`
- If warning persists: `chmod 600 ~/.daz3d/dazscriptserver_token.txt`

---

## ❓ Frequently Asked Questions

### Is this safe to use?

The plugin is designed with security in mind:
- ✅ Cryptographically secure API tokens
- ✅ Optional IP whitelist and rate limiting
- ✅ Input validation and size limits
- ✅ Audit logging of all requests

**However:** Any client with a valid token can execute arbitrary DazScript code with full access to your DAZ Studio scene, file system (within script permissions), and system resources. **Treat your API token like a password** and only share it with trusted applications.

### Can I use this in production?

**Yes!** This plugin is production-ready:
- Concurrent request limiting prevents resource exhaustion
- Rate limiting prevents abuse
- Health and metrics endpoints for monitoring
- Configurable timeouts and limits
- Comprehensive error handling and logging

Many users run this plugin 24/7 for batch rendering, asset processing, and integration workflows.

### What's the performance impact?

**Idle:** Negligible CPU usage when not processing requests.

**Under load:** Performance depends on your scripts. The plugin adds < 10ms overhead per request. The limiting factor is usually DazScript execution time and DAZ Studio's single-threaded scene graph operations.

### Can I run multiple instances?

No. Each DAZ Studio process can only load the plugin once.

**Alternatives:**
- Run multiple DAZ Studio instances on different ports (separate processes)
- Use concurrent request limit for multiple simultaneous requests in one instance

### Does this work with DAZ Studio CLI/headless mode?

The plugin requires DAZ Studio GUI (it's a pane plugin). For headless automation, run DAZ Studio in a virtual display environment:
- Linux: Xvfb
- Windows: Hidden window

### Can I execute multiple scripts in parallel?

Yes, up to the configured concurrent request limit (default: 10).

**Important notes:**
- All scripts execute on DAZ Studio's main thread (SDK requirement)
- Scripts are executed serially, not truly in parallel
- The concurrent limit prevents too many requests from queuing
- Heavy scene operations may block other requests

### What DazScript features are supported?

**All standard DazScript features work:**
- Scene graph manipulation (load, modify, render)
- File I/O operations
- Include/import of other scripts (use `scriptFile`)
- App objects and APIs
- Print statements (captured in `output` array)

The only difference from manual script execution is that arguments are passed via the `args` JSON object instead of command-line parameters.

### How do I debug scripts?

1. **Use `print()` statements** - Captured in response `output` array
2. **Check the `error` field** - Includes line numbers
3. **Test manually first** - Run in DAZ Studio Script IDE
4. **Check UI request log** - Shows status and duration
5. **Use `request_id`** - Correlate requests between client and server logs

### Can I trigger renders?

**Yes!** Execute any DazScript that renders:

```javascript
(function(){
    var args = getArguments()[0];
    Scene.load(args.scenePath);

    var renderMgr = App.getRenderMgr();
    var renderOptions = renderMgr.getRenderOptions();
    renderOptions.setImageFilename(args.outputPath);

    renderMgr.doRender(renderOptions);
    return "Render complete";
})()
```

**Note:** Renders block the request until complete. Use appropriate timeout settings.

### How do I upgrade to a new version?

1. Stop the server in DAZ Studio
2. Close DAZ Studio
3. Replace the plugin DLL/dylib in plugins folder
4. Restart DAZ Studio
5. Start the server

Your API token and settings persist across upgrades (stored separately).

### Where are settings stored?

**Settings (QSettings):**
- Windows: Registry key `HKEY_CURRENT_USER\Software\DAZ 3D\DazScriptServer`
- macOS: `~/Library/Preferences/com.daz3d.DazScriptServer.plist`
- Linux: `~/.config/DAZ 3D/DazScriptServer.conf`

**API Token:**
- All platforms: `~/.daz3d/dazscriptserver_token.txt`

---

## Advanced Topics

### Performance Tuning

**For high-throughput scenarios:**
- Increase max concurrent requests (default: 10, max: 50)
- Increase timeout for long-running scripts
- Enable rate limiting to prevent monopolization
- Monitor `/metrics` endpoint for bottlenecks

**For resource-constrained environments:**
- Decrease max concurrent requests
- Decrease max body size and script length
- Decrease timeout to prevent blocking

### Integration Patterns

**Health Check / Polling:**
```python
import requests
import time

# Wait for server to be ready
while True:
    try:
        response = requests.get("http://localhost:18811/health")
        if response.json()["running"]:
            break
    except:
        time.sleep(1)
```

**Batch Processing with Retries:**
```python
import requests
import time

def process_batch(items, token):
    for item in items:
        max_retries = 3
        for attempt in range(max_retries):
            try:
                result = execute_script(item, token)
                log_success(item, result)
                break
            except requests.HTTPError as e:
                if e.response.status_code == 429:
                    time.sleep(5)  # Wait for rate limit
                elif attempt == max_retries - 1:
                    log_error(item, e)
                else:
                    continue
```

**Docker/Kubernetes Health Probe:**
```bash
curl -f http://localhost:18811/health || exit 1
```

### Reverse Proxy Setup (HTTPS)

For production deployments requiring HTTPS, use a reverse proxy:

**nginx example:**
```nginx
server {
    listen 443 ssl;
    server_name daz-api.example.com;

    ssl_certificate /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    # SSE event stream — must disable buffering so events reach clients immediately
    location /scene/events {
        proxy_pass http://127.0.0.1:18811;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_http_version 1.1;        # required for chunked transfer encoding
        proxy_buffering off;           # disable buffering for SSE
        proxy_cache off;
        proxy_read_timeout 3600s;      # keep connection alive for long-lived streams
        chunked_transfer_encoding on;
    }

    location / {
        proxy_pass http://127.0.0.1:18811;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 300s;  # For long-running scripts
    }
}
```

**Important:** The current version does not parse `X-Forwarded-For` headers. IP whitelist and rate limiting will see the reverse proxy's IP, not the original client IP. This is a known limitation.

### Deployment Checklist

When deploying to production:

- [ ] Enable authentication (default)
- [ ] Enable IP whitelist with specific allowed IPs
- [ ] Enable rate limiting (e.g., 60 requests / 60 seconds)
- [ ] Set appropriate concurrent request limit for workload
- [ ] Configure timeout based on expected script duration
- [ ] Secure token file permissions (`chmod 600` on Unix/macOS)
- [ ] Set up monitoring on `/health` and `/metrics` endpoints
- [ ] Configure firewall rules to restrict port access
- [ ] Test failover behavior (DAZ Studio crashes/restarts)
- [ ] Document token rotation procedure for team
- [ ] Consider HTTPS via reverse proxy for network exposure

---

## Contributing

Contributions are welcome! See areas for improvement:

**Security:**
- X-Forwarded-For support for reverse proxy deployments
- Wildcard IP matching (e.g., `192.168.1.*`)
- Per-endpoint authentication policies
- Token expiration and automatic rotation

**Features:**
- Per-node property/transform change events in SSE stream (currently scene-level only)
- Webhook callbacks — register a URL to receive HTTP POST on scene events (alternative to persistent SSE connection)
- Script result caching
- Request queueing with priorities
- Multiple API tokens with labels
- CORS header configuration

**Observability:**
- Prometheus metrics endpoint format
- Structured logging (JSON)
- Distributed tracing support

**Developer Experience:**
- Pre-built binaries for Windows/macOS
- Docker image with DAZ Studio and plugin
- More example clients (Go, Rust, C#)

Open a GitHub issue to request features or report bugs.

### Development

For plugin development, see `CLAUDE.md` for detailed architecture notes and development guidelines.

---

## License & Attribution

This repository uses two licenses:

- **DazScriptServer plugin** (everything outside `dazpy/` and `daz-ts/`): [AGPL v3](LICENSE),
  with an additional permission (AGPL section 7) to link the plugin with the DAZ Studio SDK
  and DAZ Studio. See the top of [`LICENSE`](LICENSE).
- **dazpy** ([`dazpy/LICENSE`](dazpy/LICENSE)) and **daz-ts** ([`daz-ts/LICENSE`](daz-ts/LICENSE)):
  MIT. The SDKs talk to the plugin only over HTTP, so applications that use them are not
  bound by the plugin's AGPL terms.

**Dependencies:**
- [cpp-httplib](https://github.com/yhirose/cpp-httplib) - Header-only HTTP library (MIT License)
- [miniz](https://github.com/richgel999/miniz) - ZIP reading for package import (public domain / Unlicense)
- [DAZ Studio SDK](https://www.daz3d.com/daz-studio-4-5-sdk) - Required for building (proprietary, not included)

**Platform APIs:**
- Windows: CryptoAPI for secure random number generation
- macOS/Linux: `/dev/urandom` for secure random number generation

**Authors:**
- Original implementation: Blue Moon Foundry
- Production-ready improvements: BMF and Community contributors

For questions, issues, or feature requests, please open an issue on GitHub.
