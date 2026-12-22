# Changelog

All notable changes to DazScript Server are documented here.

## [Unreleased]

### Added

- **daz-ts: retry identity and modal-dialog recovery.** The async execute and
  render submit methods take `idempotencyKey` / `correlationId` (sent as
  `Idempotency-Key` / `X-Correlation-Id`). New `dialog()`, `respondToDialog()`,
  `dialogRules()`, `addDialogRule()` and `removeDialogRule()`; `423
  MODAL_BLOCKED` raises `ModalBlockedError` (`modal`, `title`, `buttons`) and
  other unmapped error bodies from these routes raise `ServerResponseError`.
  Submit methods now throw on `IDEMPOTENCY_KEY_REUSED` / `_IN_FLIGHT` instead
  of returning an empty `request_id`. Also new in daz-ts: the registered-script
  family (`registerScript`, `listScripts`, `deleteScript`, `executeRegistered`,
  `executeRegisteredAsyncSubmit`) and identity options on `executeBatchAsync`.
- **`check_openapi_parity.py` counts indirectly built SDK calls.** A
  `sdk-route: METHOD /path` comment declares them; dazpy's cancel and dialog
  rule delete helpers are annotated, so its report is 30/30 (was 27/30).
- **Live Iray render progress on `GET /render/{id}/progress`.** For a
  single-frame Iray render the `progress` event keeps `request_id` and
  `percent` and gains optional `phase` (string, e.g. `"Iteration"` or
  `"Scene Access: Retrieving textures"`), `iteration` (integer), `elapsed_s`
  (integer) and `converged_percent` (number, the latest "% of image
  converged" from Daz's log). `percent` is `min(100, converged_percent /
  convergence target * 100)`, with the target read from the Iray "Rendering
  Converged Ratio" setting; it stays 0 when the target cannot be read (95 is
  never assumed). Fields are omitted when unreadable. Progress is attached
  only while exactly one server-submitted single-frame render request is
  running, not for animations, renders started from Studio's own UI, or
  several concurrent render requests. Iray only; checked live on Studio 4.24 and
  6.26 (see docs/LIVE_SMOKE.md). It reads Daz's progress dialog text and log lines, which are
  undocumented, and disappears quietly if Daz changes them. daz-ts exports a
  `RenderProgress` type for these fields; dazpy passes unknown fields through
  as a dict.

### Fixed

- **dazpy and daz-ts artifact downloads no longer clobber the destination on a
  failed transfer (xqy4).** `download_artifact` / `downloadArtifact` (sync and
  async) stream into a `<dest>.<token>.part` file beside the destination and
  rename it into place only after the body is complete, so an interrupted
  re-download keeps the previous file and leaves no partial or staging file
  behind. A body shorter than its `Content-Length` is rejected instead of
  published. `get_artifact_thumbnail(dest=...)` publishes the same way.
- **A `width`/`height` render override no longer leaks (jez7).** `POST /render`
  and `/render/animation` restore `DzRenderOptions.imageSize` after the job,
  also when it fails. Verified live on DS4 (viewport and Iray).
- **`engine: viewport` no longer returns a grey picture under the Iray draw
  style (v3a0).** The NVIDIA Iray draw style draws no textures into a
  ScreenShot render. The render now switches the viewport to Texture Shaded
  for the job and back afterwards (also on failure); the job result's
  `engine.viewport_draw_style` reports `previous`, `used` and `switched`.
  The render type, active renderer and viewport camera were already restored
  after engine/camera overrides. Verified live on DS4 4.24.

- **HTTP workers can no longer reach a freed pane (qp71).** Each Start creates a
  `ServerRunState`; every route handler (including companion-plugin routes and
  SSE streams) holds it open while it can touch the pane. Stop and pane
  disposal close it, so new requests get 503 and long polls (`?wait=true`) and
  main-thread waits end at their next check instead of holding the stop join.
  The destructor waits for the run to go idle before freeing anything; leaking
  the async manager is now only the last resort for a stuck worker. Start while
  the previous listener drains is refused with a log line.

## [2.20.0] - 2026-12-05

Plugin, dazpy and daz-ts release: plugin and dazpy 2.20.0, daz-ts 0.4.1. The
plugin adds dialog recovery (`/dialog`, auto-dismiss rules), queue/exec
timings and render canvas artifacts; dazpy adds crowds, impostors, frustum
culling and seating; daz-ts 0.4.1 carries the Iray canvas crash fix.

### Added

- `sit_on(..., drape_dforce=True)` and `seat.drape_seated(scene, figure,
  lift=25, frames=30)`: drape a seated figure's dForce clothing over the seat
  with an animated lift instead of a single-frame simulation (which starts the
  cloth inside the cushion, so it falls through). Other figures' dForce items
  are frozen, the figure's Y translation is keyed `lift` cm higher at frame 0
  and seated at frame `frames`, frames `0..frames` are simulated with Start
  Bones From Memorized Pose off; then the figure's own key, the Simulation
  Settings and the frozen items are put back and the timeline is left on frame
  `frames`, which shows the drape. `drape_dforce` implies `include_clothing`;
  `SitResult.drape` (`DrapeResult`: items, held, skipped, frame) reports it and
  a warning says when the figure wears no unfrozen dForce item. Refused before
  anything moves if the figure's Y translation is animated (more than Studio's
  one static key). Live, Studio 6.26, Alice on a sofa: skirt 6.8 cm into the
  cushion (101 vertices) -> 0.22 cm, 0 vertices over 1 cm, 15 s.
  (daz-mcp-server-dhu.31)

- `sit_on(..., include_clothing=True)`: the post-sit fit check also reads the
  visible items the figure wears (`worn_vertices()`, each item and its
  children by elementID) and checks each against the seat and the rest of the
  prop, so a thick coat, skirt or gown sinking into the cushion fails it.
  `merge_worn_fit()` folds them in: the deepest penetration, summed
  penetrating and obstacle vertices, and `fit.penetrating_node` /
  `fit.obstacle_node` naming the worst node; the pelvis gap stays the
  skin's, and placement is still planned on the skin. `FitCheck` gains
  `clothing_checked`, `penetrating_node` and `obstacle_node`. Off by default.
  (daz-mcp-server-dhu.30)
- `DazScene.cull_offscreen(camera, margin=0.2, resolution=None, keep=())`
  and `DazScene.restore_culled(token=None)`: hide from the render every mesh
  or instance whose world bounding box lies entirely outside the camera's
  frame widened by `margin` (a fraction of the half-frame), and show it again
  after. Lights, cameras, emissive meshes (Iray `Emission Color`, or a legacy
  `DzDefaultMaterial`'s `Ambient Color`), instance targets with their
  children, instance groups and anything partly behind the camera are kept.
  Each cull is recorded inside Studio under a token, so `restore_culled()`
  with no token puts back every cull, even ones a client lost track of. The
  planner (`dazpy._render_cull.plan_cull`) is pure Python over
  `frame_extent`. An instance's own bounding box is a zero box at the world
  origin, so instances are tested with their target's box moved to the
  instance. A hidden mesh also drops out of shadows and reflections in the
  frame. Returns a `CullResult`. Live-tested on Studio 6 (park scene, 173
  meshes: 41 hidden, 67 M -> 62 M Iray triangles, images equal but for
  reflections in chrome).
  (daz-mcp-server-dhu.16)
- `GET /artifacts/{id}` lists the Iray canvas EXRs a `/render` (or
  `/render/batch` variant) wrote, not only the main image: with canvases on,
  each `<dir>/<base>_canvases/<base>-<name>-<type>.exr` that exists becomes an
  artifact with `kind` `canvas`, `label` the canvas type (`Depth`, `Normal`,
  ...) and `metadata.canvas_name`. The render result carries the same list as
  `canvas_paths`. A client on another machine can now download the passes.
  (daz-mcp-server-dhu.22)
- `queue_wait_ms` and `exec_ms` on script and job results, so a slow call can
  be told apart as main-thread contention or script runtime. `queue_wait_ms`
  runs from the HTTP request's arrival (for async jobs and renders, the submit
  request's) until the main thread starts it, so it includes a submission
  that itself waited for the main thread (Studio 4 scripts, every render);
  `exec_ms` is how long the script ran. Sent on `/execute`
  and `/scripts/{id}/execute` responses, on async `/requests/{id}/status` once
  the job has started and `/requests/{id}/result` once it has finished, and on
  the render progress stream's `complete`/`error` events. A job cancelled
  while queued has neither. dazpy: `ExecutionResult.queue_wait_ms` /
  `.exec_ms` and the same on `RenderResult`; `None` from an older server.
  (daz-mcp-server-dhu.3)
- `GET /dialog` and `POST /dialog/respond`: read the Qt modal dialog Studio is
  blocked on and click one of its buttons by exact label, so an unattended job
  stuck on a prompt can continue. An optional `title` refuses the click if a
  different dialog has opened. Nothing is clicked on a 409: `NO_MODAL_DIALOG`,
  `DIALOG_CHANGED` or `DIALOG_BUTTON_UNAVAILABLE` (the detail lists the
  buttons). Neither route is refused with 423, and the click runs even while
  the script that opened the dialog is still running. Every click is logged to
  the pane and Studio's log. Native OS dialogs (file pickers) are out of
  reach. dazpy: `dialog()` / `respond_to_dialog()` on both clients, and a 423
  now raises `ModalBlockedError` (a `ServerResponseError`) carrying the
  dialog's `modal`, `title` and `buttons`. (daz-mcp-server-dhu.1)
- Dialog auto-dismiss rules: `GET`, `POST` and `DELETE /dialog/rules`. A rule
  is an exact dialog title plus one button label ("when Joint Limits opens,
  click No"). Rules fire only while a person ticks the new "Auto-dismiss known
  dialogs using rules" checkbox in the pane's Dialog Rules group, which starts
  unticked; no route changes it (known limit: a script run through `/execute`
  could). When ticked, a newly opened Qt dialog whose title matches exactly
  and that has exactly one enabled button with the rule's label is clicked,
  whenever the server is running. Dialogs that can lose work (titles with
  overwrite, replace, missing, save, delete, discard, quit, exit; buttons
  such as Don't Save or Replace) are refused with `409 DIALOG_RULE_PROTECTED`
  and checked again before every click, along with the dialog's message and
  every button it offers, so a rule on a generic title can't answer a save
  prompt. A rule that fires 5 times in 10 s is paused (`paused` in the list)
  until re-added; at most 50 rules
  (`409 DIALOG_RULE_LIMIT`), title and button at most 256 characters each
  (`400 INVALID_FIELD`). A queued click is dropped if the rule was removed,
  replaced or paused, or the server stopped, before it ran. Every auto-click is logged, counted in
  `/metrics` as `dialog_auto_dismissed` and kept in the route's `recent`
  list. Rules and the switch are saved per major version, so DS4 and DS6
  keep separate lists, and settings export/import leaves them out. The pane
  lists the rules with a Remove button, and the log names a protected rule
  written into the settings by hand, which never fires. dazpy: `dialog_rules()`,
  `add_dialog_rule()`, `remove_dialog_rule()` on both clients.
  (daz-mcp-server-dhu.2)
- dazpy `crowd` module: offline crowd placement math. `focus_zones()` splits
  the ground into a sharp zone (real figures only) and a blurred band
  (billboards allowed) from the camera's depth of field, using
  `shot_library.depth_of_field_limits` and its 0.03 mm circle of confusion; a
  figure counts as blurred only when its whole height is outside the sharp
  range. `scatter()` is a seeded Poisson-disk sampler over a `Region` (box,
  polygon or a bounding box's footprint) with minimum spacing, `count` or
  `density` (per m²) and `KeepOut` circles around heroes and furniture.
  `facing_yaw()` / `clamped_yaw()` turn cards toward the camera, optionally
  limited to ±N° (default 25) around each card's base heading.
  (daz-mcp-server-dhu.7)
- dazpy `impostor` module: billboard cards and Iray impostor bakes for
  background crowds. `create_billboard()` adds a one-face quad (feet at its
  origin, facing +Z) with a native Iray Uber material (`new
  DzUberIrayMaterial()`, no dialog) whose Base Color and Cutout Opacity read
  one RGBA image. `bake_impostor()` renders a figure and everything under it
  with Iray on a transparent background from 1, 4 or 8 angles through a
  temporary 200 mm camera, feet on the tile's bottom edge so each tile maps
  1:1 onto a card of `frame.width_cm` × `frame.height_cm`; the dome is hidden
  for the bake and restored, the camera removed and the viewport camera put
  back, even on failure. Optional `make_cards` and `remove_source` (removes
  the figure with its fitted items). Pure helpers: `impostor_frame()`,
  `tile_angles()`, `tile_filename()`, `pick_tile()`. (daz-mcp-server-dhu.9)
- dazpy `crowd_scene` module: `build_instanced_crowd()` places crowd members
  (`CrowdMember`: position, yaw, scale) with one `DzInstanceGroupNode` per
  distinct source (a baked card or low-poly figure), spreads members evenly
  over the sources in a seeded order and adds seeded yaw/scale jitter. Each
  source stays visible as one member (instances of a hidden node don't render
  in Iray), and the whole crowd goes under one group node; `remove_crowd()`
  takes it out again (script-added nodes leave no undo item). 30 cards from 3
  sources build in under 0.3 s and import into Iray as 60 triangles and 3
  textures, against ~272k–3M triangles and 39 textures for one real Genesis 9.
  (daz-mcp-server-dhu.10)
- dazpy `crowd_scene.orient_crowd()`: turns every card and instance item in a
  crowd to face a camera position around Y only (real figures stay put); run
  it again after the camera moves. (daz-mcp-server-dhu.11)
- dazpy `seat` module: sit a figure on a chair, sofa or bed by its geometry,
  not its bounding box (whose top is the backrest on most chairs).
  `find_seat_surface()` bins vertex heights and takes the highest band that
  covers close to the widest floor area (a cushion top over the seat pan, a
  mattress over the frame, not the arm rests), and returns a height map of it
  with a `back_direction` toward whatever rises above it. `plan_sit()` tries
  facing away from the backrest, then the prop's other axes, and places the
  pelvis back against the backrest, or with everything below the buttocks
  hanging past the front edge (a chair pose on a bed faces off its side), then
  checks it offline. `fit_check()`: pelvis-to-surface gap <= 2 cm and limb
  penetration < 1 cm. `sit_on(scene, figure, prop)` does it live: reads the
  prop and its child nodes (props too, which `/geometry/frames` does not
  take), turns the figure, stages it with `build_sit_recipe()` and measures
  the result. Live on Genesis 9: gap 0.0 cm on two chairs and a twin bed.
  (daz-mcp-server-dhu.13)
- dazpy `seat`: pick a seat on sofas, benches and beds. `SeatSurface.seats(forward)`
  splits the surface across the figure's facing at cushion seams (a column
  dipping 1.5 cm below the cushions beside it) and gaps, and a seamless
  stretch every 55 cm, numbered from the seated figure's left. `plan_sit()` /
  `sit_on()` take `seat=` (index, negative from the right) and `near=(x, z)`
  (the seat nearest that point, at the point when the hips fit); by default
  they take the seat nearest the middle, so a two-seat sofa seats on a cushion
  instead of its seam. Plans and results report `seat: {index, count}`.
  `fit_check()` and `plan_sit()` now measure penetration down to the seat's
  measured `SeatSurface.thickness` (top to underside, median over interior
  cells; at least 3 cm) instead of a fixed 12 cm, so a shin slanting into a
  20 cm mattress side is caught and calves tucked under a 4 cm chair seat are
  not. Single-sheet surfaces keep 12 cm; `depth=` still overrides.
  Fixes from a live three-cushion sofa, where `sit_on` had picked the arm
  rests: `find_seat_surface()` measures each band's area only over cells
  whose top it is near (a backrest's front face and the base under the
  cushions no longer count), and takes the highest band nearly as wide as
  the widest one with something rising beside it (not the flat top of a deep
  back cushion, nor arm rests); `rear_edge()` stops at the seat's last full
  row, not at scraps behind it; and a figure facing away from the backrest
  sits up to 25 cm forward of it when its knees would not reach a deep seat's
  front edge. `plan_sit()` / `sit_on()` refuse a figure that is not sitting
  (skin more than 35 cm under the pelvis: the feet of a standing figure, which
  had "passed" standing on the cushion), and `sit_on()` waits out a busy
  Studio for up to 120 s, as recipes do (it is busy for a moment after a pose
  change re-fits clothing). Live on Genesis 9: all three seats and two `near`
  points pass with a 0.0 cm gap and no penetration; clothed, the trousers
  rest 0.56 cm into the cushion, inside the 1 cm limit. (daz-mcp-server-dhu.24)
  Arm rests a few cm beside the end cushions no longer skew the backrest
  direction: depending on where the 4 cm cell boundaries fell, one arm could
  count and its mirror image not, turning the back 43 degrees off. An arm
  matched by its mirror one cell further out on the other side is now left out.
  (daz-mcp-server-dhu.29)
  On a prop turned about Y the seat grid now follows the prop's own axes
  (`find_seat_surface(..., yaw=)`, which `sit_on` passes from the prop's Y
  rotation; `SeatSurface.yaw`, `to_frame()` and `from_frame()`): on a grid along
  the world axes, the outline of a turned sofa's seat took in a wedge of its
  diagonal backrest and the back direction came out 5-40 degrees off, more than
  `snap_direction` corrects. It is now within 1.3 degrees at any turn, the same
  as unturned. (daz-mcp-server-dhu.33)
  `sit_on()` plans in the posed body's frame: the facing comes from the hip
  joints, not the root node (a pose can turn the hips 50 degrees from it), and
  the root is turned by the difference (`SitResult.root_yaw`). Only skin at
  most 2 cm in front of the pelvis counts as buttocks, so a perched pose's
  sloping thighs no longer make the contact while the buttocks float.
  (daz-mcp-server-dhu.38) `SeatSurface.obstacles` holds the prop parts rising
  above the seat (arm rests, backrest); `fit_check()` counts figure vertices
  inside them (`FitCheck.obstacle_vertices`) and fails past
  `MAX_OBSTACLE_VERTICES`, so legs through a sofa arm no longer pass.
  (daz-mcp-server-dhu.36) `fit_check(floor=)` reports `floor_gap`, and
  `sit_on()` measures it against the prop's bottom, worn items included
  (heels; `FitCheck.lowest_node`), as a warning in `SitResult.warnings`
  rather than a failure. (daz-mcp-server-dhu.32)

- `DazScene.get_dforce_settings()` and `DazScene.set_dforce_settings(settings)`:
  read and change the dForce Simulation Settings pane (the active engine's
  `DzDForceEngineSettings` property holder) by property name or label:
  `"Frames To Simulate"`, `"Simulation Range"`, `"Start Bones From Memorized
  Pose"`, `"Subframes"`, collision settings and the rest. Checkboxes take
  bools, choices their item text (case ignored) or index, the range
  `(start, end)` frames. Every entry is checked before any is written, so a
  bad name or value raises `ValueError` and changes nothing.
  `run_dforce_simulation(frames=...)` sets the frames to simulate:
  `"current"`, `"timeline"` (the play range) or `(start, end)`.
  (daz-mcp-server-e32)

### Fixed

- `run_dforce_simulation(memorized_pose=...)` did nothing: it wrote
  `getGlobalSimulationSettings()`, a copy rebuilt on every call, so two
  simulations with `True` and `False` produced identical cloth. It now writes
  the "Start Bones From Memorized Pose" property on the settings holder, which
  the engine reads. The default is now `None`, which leaves the pane's setting
  alone; before, the default `False` was silently ignored, so callers that
  relied on the pane keep the same behaviour. The holder is a JavaScript-owned
  object that a script GC would free (and the next
  `getGlobalSimulationSettings()` then crashes Studio), so every script that
  fetches it pins it in `__dazSimSettingsPin` on the script engine's global
  object (reached with `(function(){ return this; })()`: Studio 4's QtScript
  has no `globalThis`). (daz-mcp-server-e32)

- `plan_sit()` / `sit_on()` no longer sink the upper thighs into the seat:
  the buttocks were set on the height map with the thighs left out (skin
  more than 2 cm in front of the pelvis), so thighs hanging lower than the
  buttocks, or a cushion crowning in front of them, sank past the 1 cm limit
  (a G9 sitting pose on the Cloth Sofa couch: 1.17 cm, 4-6 cm in front of the
  pelvis). The new `settle_lift()` then lifts the pelvis until no interior
  skin sinks more than half the limit (else just under it), never more than
  `max_gap`, so the buttocks float at most that. Live on that couch every
  cushion now passes (0.5 cm, gap 0.67 cm on the middle one).
  (daz-mcp-server-dhu.37)
- `export_geometry_frames()` (sync and async) retries a busy Studio inside
  `waiting_out_busy()`, like `execute()`, so `sit_on()` no longer fails when
  it reads the figure while a pose change re-fits its clothing.
  (daz-mcp-server-dhu.30)
- `POST /dialog/respond` no longer hangs when the button opens another modal
  dialog (seen live: a `DzBasicDialog` whose "Open" button calls
  `MessageBox.information`). The click used to run inside the HTTP call, and
  a nested `exec()` kept it from returning until the nested dialog closed, so
  the request timed out. The click now runs in the next event-loop pass and
  the response comes once the handler has returned or opened a nested dialog,
  with two new fields: `click_returned` and `modal` (the modal state right
  after the click, as `GET /dialog` returns it: the nested dialog, which
  another `/dialog/respond` can answer). A dialog that closes between the
  check and the click gets `409 DIALOG_CHANGED`. (daz-mcp-server-0d4)
- `/render`, `/render/batch` and `/render/animation` with `width`/`height`
  rendered at the camera's own size when the camera has "Use Local
  Dimensions" on: such a camera renders at its "Pixel Size" and ignores the
  Render Settings image size (live, Studio 6.26: 694x800 asked, a 1042x1231
  file written, and Render Settings still read back 694x800). The requested
  size is now also written to the camera's Pixel Size for the render, with
  "Constrain Proportions" off, and both are restored afterwards, also when the
  render fails. Verified unstretched (a cube's projected extent matched the
  prediction). The result says what was changed in `local_dimensions`
  (`{camera, previous, applied}`, or null). dazpy's pre-render checks and
  frustum cull now take the frame shape from such a camera's Pixel Size too.
  (daz-mcp-server-dhu.35)
- dazpy `sit_on()`: the prop's yaw came from its local Y rotation, so a
  chair or sofa unturned under a turned group (or one whose X/Z rotation
  turns its facing) was gridded along the wrong axes and the back direction
  drifted the way dhu.33 measured. It is now read from the prop's world
  rotation: the direction its +Z points, seen from above.
  (daz-mcp-server-dhu.34)
- Iray canvases could crash DAZ Studio 6 (daz-mcp-server-dhu.27). A canvas
  definition has no Qt parent, so once a script had touched one, the script
  engine's garbage collector freed it while Render Settings still listed it;
  the next `findCanvasDefinition` crashed in `QV4::QObjectWrapper::wrap`.
  dazpy `list_canvases` / `add_canvas` / `remove_canvas` / `render`, the
  daz-ts equivalents and the plugin's `/render` canvas listing now keep every
  canvas they touch referenced in `__dazCanvasPins` on the script engine's
  global object (shared with daz-mcp-server), find canvases by walking the
  list, and raise `RenderError` asking for a Studio restart when the list
  already holds a freed entry. `list_canvases` leaves freed entries out. The
  global object is reached with `(function(){ return this; })()`, since Studio
  4's QtScript has no `globalThis`, and dropping a deleted canvas's pin
  tolerates Studio 4 throwing where Studio 6 reads `undefined`; live on DS4
  4.24, add, render and remove a canvas all work.
- dazpy `render()` (sync and async) returned a `RenderResult` with an empty
  `request_id` once it had waited for the render, so `list_artifacts()` /
  `download_artifacts()` could not be called with it. It now carries the
  job's id.
- dazpy `impostor`: removing a baked source (`remove_source=True`) and
  `crowd_scene.remove_crowd()` use Studio's own Delete action on the selected
  root. `Scene.removeNode()` from a script took 40-90 s per figure-level node
  in 4.24 (a Genesis 9 with fitted items 3.5 minutes); the action removes the
  whole tree in 0.1 s with no dialog, and a crowd of 639 nodes with two real
  figures in 4 s. The selection is put back; without the action it falls back
  to removing node by node, bones excepted. (daz-mcp-server-dhu.11)
- dazpy `impostor.create_billboard()`: the card's Base Color map was never
  set, because `findProperty()` matches names and Base Color's name is
  "Diffuse Color". Properties are now looked up by their UI label.
  (daz-mcp-server-dhu.11)
- dazpy `build_sit_recipe()`: with only a `seat_point`, both feet were also
  aimed at the seat point, and averaging the three placements pulled the
  pelvis about two thirds of the pelvis-to-feet distance off the seat. Feet
  are now placed only from `support_points`. (daz-mcp-server-dhu.13)

## [2.19.0] - 2026-12-02

### Added

- `POST /geometry/frames` takes channel overrides: `channels` (bone, node or
  figure float properties, or morphs) plus `values` (one row per override
  set). Each frame is evaluated once per set, and every channel is restored
  before the next frame (an existing key gets its value back, a key the
  override created is deleted, a keyless channel loses the keys again). With
  overrides the payload is DZGF version 2: `verts[frames][sets][verts][3]`,
  with the set count and a count of unverified restores in the header.
  Without them the payload stays version 1. Frames × sets is capped at
  10000. dazpy (`export_geometry_frames(channels=, values=)`,
  `GeometryFrames.sets`) and daz-ts (new `exportGeometryFrames()`) support
  it. Harvested from the BlackByteDE fork (9506cd4). (daz-script-server-3p12)
- `POST /geometry/frames` takes `"vertices": false` to return bone origins
  only. It skips the mesh deformation, so pure bone IK pays only for the bone
  positions. `numVerts` is 0 and the DZGF layout is unchanged; it needs
  `bones` and can't be combined with `indices`/`surfaces`. dazpy
  (`export_geometry_frames(vertices=False)`) and daz-ts (`vertices: false`)
  support it. Harvested from the BlackByteDE fork (319b515).
  (daz-script-server-3p13)
- dazpy `DazScene.undo_status()` returns an `UndoStatus` (`can_undo`,
  `can_redo`, `undo_caption`, `redo_caption`, `undo_steps`, `redo_steps`;
  the counts are `None` on builds without `getNumUndoItems`).
  `undo_last(steps=1)` / `redo_last(steps=1)` now step several levels, stop
  when the stack runs out, and return the captions they stepped over (they
  returned `None`). daz-ts has the same: `undoStatus()`,
  `undoLast(steps)` / `redoLast(steps)` returning `string[]`.
  (daz-script-server-8pwm)
- dazpy `DazMaterial.property_values()` reports a texture map on numeric and
  color channels (Diffuse Color, Glossy Roughness, ...) in a new
  `MaterialProperty.map` field; before, only image properties showed a map,
  so a textured channel looked flat. `copy_from()` now copies those maps
  too, passing the source's loaded texture so no file is looked up. It
  returns a `MaterialCopyResult`, which still unpacks as `(copied, skipped)`
  and adds `maps_copied` and `maps_not_cleared` (channels here that kept a
  map the source doesn't have; maps are never cleared, since a map write can
  open a modal). The copy is now one undo step, "Copy Material"; before,
  its property writes recorded no undo step at all, so Edit > Undo
  skipped it. From the BlackByteDE fork (44dd7ea). (daz-script-server-t1ft)
- Requests that need the main thread fail at once with 423 `MODAL_BLOCKED`
  while Studio shows a modal dialog waiting for input; the authenticated
  error names the dialog's title, text and buttons. `/health` reports
  `main_thread_state` (`ready`, `busy`, `modal_blocked`),
  `main_thread_stall_ms` and a short `modal` summary. (#80)
- `/status` and `/health` report `script_running_ms`: how long the current
  main-thread script has run, or null. Both answer without the main thread,
  so they work while a script holds it.

### Changed

- A script that has run for 10 s or more on DAZ Studio's main thread now makes
  new sync requests (`/execute`, registered scripts, scene routes) fail at once
  with 503 `STUDIO_BUSY`, saying how long it has run, instead of each one
  waiting the whole 30 s queue timeout behind it. In a live session one stuck
  script cost seven calls 31 s each before this. Shorter scripts still queue
  as before. `/capabilities` serves its snapshot during such a script.
  (daz-script-server-hklf)

### Fixed

- `POST /render` and `/render/batch` return 400 for an unknown `camera`.
  They used to fall back to the current camera, so the job succeeded from
  the wrong view. (`/render/animation` already checked.) (s2uz)

- dazpy `load_morph(reverse_deformations_pose_path=...)` reported every
  successful reverse-deformation pose as a failure (the call returns an
  error code, 0 on success). It now also checks the pose file exists on
  the Studio machine first, since a missing file pops two blocking
  dialogs. From the BlackByteDE fork (76bb854). (iahl)

- daz-ts `undoLast()` / `redoLast()` called `App.getUndoStack()`, which
  DazScript doesn't have, so both failed. They now use the global
  `UndoStack`, as dazpy already did. (daz-script-server-bv4j)

- `POST /scene/save-copy` no longer overwrites the scene's own file when the
  scene has unsaved changes. Restoring the scene's filename takes a second
  `saveScene()` to the original path, which saved the unsaved changes there
  (in a live session a copy to another folder replaced the source `.duf`).
  The handler now copies the original file and its thumbnails aside before
  saving and puts them back afterwards, and reports `original_preserved: true`.
  If the file cannot be put back, the call fails with 500 and names the temp
  copy that holds the previous contents.

- The pane's active-requests and event-clients labels never updated, and every
  sync request logged `QMetaObject::invokeMethod: No such method
  DzScriptServerPane::updateActiveRequestsLabel()` twice: both update methods
  were plain members that HTTP workers tried to queue by name. (dyh1)

- dazpy `UndoGroup` / `DazScene.undo()` and daz-ts `UndoGroup` /
  `withUndo()` / `DazScene.undo()` recorded no undo step. They sent
  `beginUndo()` and `acceptUndo()` as separate requests: DAZ Studio 4 drops a
  group left open when a script ends, and on Studio 6 the global
  `beginUndo()`/`acceptUndo()` record nothing even inside one script. A
  following `undo_last()` undid the step before the group. Both SDKs now
  queue the `execute()` calls made inside the group and send them as one
  script wrapped in `UndoStack.beginHold()` … `UndoStack.accept(label)`, so
  results read inside the group stay empty until it ends. If a queued script
  throws, `UndoStack.cancel()` reverts the earlier changes and no step is
  recorded. (dj0n, n4yp)

## [2.18.0] - 2026-11-28

Plugin, dazpy and daz-ts release: plugin and dazpy 2.18.0, daz-ts 0.3.1. A
fix release for dForce in both SDKs. The plugin is unchanged apart from its
version; upgrading it is optional. Live smoke results for this release are in
[`docs/smoke-results/`](docs/smoke-results/README.md).

### Fixed

- `DazScene.run_dforce_simulation` reported every run as failed with
  "dForce simulation failed: [object Object]": `simulate()` and
  `customSimulate()` return a `DzError` object, which is truthy even on
  success. It now reads the error code (0 = success) and reports failures as
  `getErrorMessage` text with the code. A whole-scene run with no
  dForce-enabled node fails up front with "no dForce-enabled nodes in the
  scene" instead of DAZ Studio's "Operation failed (code 98)". Verified live
  on DS4 4.24 (a 21.5 s whole-scene run returns success); daz-mcp-server ran
  the same script on DS4 4.24 and DS6 6.26.
- `DazScene.clear_dforce_simulation` no longer pops DAZ Studio's modal "No
  objects to clear dForce simulation data from" (which blocks the main
  thread until someone clicks OK) on a scene without dForce: it returns
  `False` and leaves the engine alone. It returns `True` after clearing.
- daz-ts 0.3.1: the same two fixes. `DazScene.runDforceSimulation()` reads
  the `DzError` code instead of its truthiness (every `wait: true` run threw
  "dForce simulation failed: [object Object]") and fails up front with "no
  dForce-enabled nodes in the scene"; `clearDforceSimulation()` returns
  `Promise<boolean>` and skips `clearSimulation()` (and its blocking modal)
  when no node has dForce. Both SDKs share the same scripts. Verified live on
  DS6 6.26: a 33 s whole-scene run resolves and the clear returns `true`.

### Changed

- Live test files are opt-in (#75). Every live test module skips unless
  `DAZ_LIVE_TESTS=1` (running a file directly, or `tests.py api|integration`,
  counts as opting in), so `pytest tests/` no longer drives a running Studio.
  Tests that clear the scene refuse one with your content unless
  `DAZ_LIVE_ALLOW_CLEAR=1` (`tests/live_gate.py`; `tests/test_live_gate.py`
  enforces both). Same opt-in variable as daz-mcp-server.

## [2.17.0] - 2026-11-27

Plugin, dazpy and daz-ts release: plugin and dazpy 2.17.0, daz-ts 0.3.0.
Upgrade the plugin. It carries the server fixes from the 2026-11-25 repo
review (start/stop teardown, one bounded main-thread crossing per request,
Package Runner hardening). dazpy 2.17.0 adds scene recipe v2 (asset
references, compatibility checks, fitting); daz-ts 0.3.0 adds camera-move
easing and per-key interpolation and rejects non-finite numbers.

### Added

- **dazpy scene recipe v2: asset references, compatibility and fitting**
  (5d6f.21). With `"recipe_version": 2` (schema
  `schemas/scene-recipe.v2.schema.json`, shared reference schema
  `schemas/asset-ref.v1.schema.json`):
  - Any asset can be an asset reference: `path`, `product`, `sku` or `find`,
    plus `file` / `type` to narrow and a `resolved` pin. `find` / `product` /
    `sku` are answered by `StudioFinder` (Studio's content database) or
    `ContentBrowserFinder` (daz-content-browser, `DAZ_BROWSER_URL`). A
    `find`'s candidates are narrowed by type and by the target figure's
    compatibility. Only a clear single match is accepted; anything else is
    `ambiguous_asset` listing the candidates (`incompatible_asset` when every
    candidate is made for another figure). `dazpy.recipe.pin()` fills in every `resolved` pin, and
    recorded resolutions are reused on later applies.
  - Before the scene changes, every preset and fitted item is checked against
    its actor's figure from asset metadata (`incompatible_asset`;
    `compatibility_unknown` warning when there is none). Nothing is loaded to
    find out, so an incompatible item can't pop Studio's modal.
  - Actors in layers: `node` takes over a figure by Scene-pane label (or
    creates and labels it), `presets` are applied in order, and `wearing`
    `add` / `replace` / `remove` entries fit and remove hair, clothing and
    accessories by label or content type (`hair`, `top`, `wardrobe`, ...).
    Multi-node items (hair plus cap, outfit presets) are one entry. Removals
    run last; a failed apply leaves replaced hand content in place.
  - Every loaded node records its `source` (requested reference, resolved
    file / SKU / product, finder, actor, group). `observe` reports
    `source_changed` for items swapped by hand.
  - New codes. Errors: `invalid_asset_ref`, `asset_not_found`,
    `ambiguous_asset`, `content_database_unavailable`, `incompatible_asset`,
    `ambiguous_node`, `node_not_found`, `take_over_asset_changed`,
    `replace_target_missing`, `remove_target_missing`. Warnings:
    `compatibility_unknown`, `pin_mismatch`, `pin_file_missing`,
    `finder_fallback`, `search_incomplete`, `similar_node_label`,
    `unrestorable_removal`, `preset_dropped`.
  v1 recipes behave exactly as before. Documented in `docs/scene_recipes.rst`
  (worked "Abby" example). Live acceptance tests:
  `tests/test_recipe_live.py -k AssetFitting`, with content paths from
  `DAZ_LIVE_*` env vars. Live acceptance: 9/9 on DS4 4.24 and DS6 6.26.
  Do not mix dazpy < 2.17 with a scene a v2 recipe was applied to: older
  dazpy reads fitted-item records as actors and ignores `adopted_from_scene`,
  so applying the same recipe id as v1 could delete a taken-over figure.

- **Live test for companion-plugin routes** (ih7u): `TestPluginRoutes` in
  `tests/test_api.py` covers `registerPluginRoute()` and the catch-all
  dispatch from end to end: the path-param envelope (including a `"` in a
  segment), raw bodies, auth on GET/POST/PUT, 404 before auth for unknown
  paths, the 500 replies for an invalid status or a missing slot, the 503 for
  a deleted receiver, `/capabilities` listing, and unregistering. The tests
  use a built-in receiver (`PluginRouteSelfTest`). The new `Q_INVOKABLE`
  `DzScriptServerPane::setPluginRouteSelfTest(bool)` registers it under
  `/_selftest/`, so a test can turn it on and off through `POST /execute`.
  It is off by default. `HttpResult` moved to its own header,
  `include/HttpResult.h`.
- **dazpy and daz-ts camera-move easing:** `shots.Keyframed` takes
  `easing` (`"linear"`, `"smooth"`, `"ease_in"`, `"ease_out"`) and each
  `CameraKeyframe` an `interpolation` (`"linear"`, `"constant"`, `"smooth"`)
  for the segment after it, overriding the move's easing. `applyShot` /
  `apply_shot` set the interpolation on the camera's position and rotation
  keys after writing them. `"smooth"` is Studio's default curve. `"ease_in"`
  starts gently and arrives at speed (a two-key move is `t²`), and
  `"ease_out"` is the reverse. Both use Hermite keys with tangents computed
  per control, so speed stays continuous through interior waypoints.
  `CinematicAnimatedShot` / `applyAnimatedShot` take `easing` too. The
  low-level `DazNode.set_transform_key_interpolation()` /
  `setTransformKeyInterpolation()` sets per-key interpolation directly. Both
  fields are optional, and plans without them serialise as before. Live-verified
  on Studio 4.24 and 6.26.
- **dazpy primitives for expression, posture and gaze tools** (5d6f.29), added
  so daz-mcp-server's morph tools can drop their embedded DazScript:
  - `DazNode.set_numeric_candidates([(names, value), ...])` sets one dial per
    slot, using the first name that resolves (node property name, then
    property label, then `DzMorph` modifier name/label), reads it back, and
    returns a `NumericCandidateMatch` per slot. Expression controls on stock
    Genesis 8/9 are node-level controller properties, not morph modifiers, so
    `set_morph_values` can't reach them.
  - `DazSkeleton.set_bone_axes({bone: {"x": deg}})` writes only the named
    axes and returns the bones it couldn't find. `set_bone_rotations` always
    writes all three axes.
  - `DazSkeleton.bone_names()` returns every bone name in one call.
  - `DazScene.viewport_camera()` returns a `ViewportCamera` snapshot of the
    camera the active viewport looks through, including Studio's built-in
    view cameras ("Perspective View"), which aren't scene nodes.
  Live-verified on Studio 4.24 with Genesis 9 and Genesis 8 Female.
- **dazpy node references and property search** (daz-mcp-server-nde), so
  MCP tools that resolve user-written node references can drop their
  embedded DazScript:
  - `DazScene.resolve_node(ref)` accepts an elementID, a `Parent/Label` path
    or a label/name. It raises `AmbiguousNodeError` (with `matches`) when a
    label fits several nodes, and returns a proxy bound to the node's
    elementID, typed as skeleton, camera, light or node.
  - `NodeIdentifier(kind="element_id")` is supported by every node,
    skeleton and bone lookup. `DazNode.element_id` reads it.
  - `DazScene.find_nodes(query)` and `DazNode.describe()` return `NodeInfo`
    (label, name, type, elementID, parent, child count).
  - `DazNode.set_numeric_property(name, value, substring_fallback=,
    unlock=)` finds a property by label or name across node properties and
    the modifier stack, unlocks it, writes it, and reads it back.
  - `DazNode.numeric_properties(include_modifiers=True)` also collects morph
    channels and modifier properties. The default stays node-only.
  - `DazNode.morph_info(pattern, include_zero)` lists morphs with label,
    value and group path.
  - New exceptions: `AmbiguousNodeError`, `PropertyNotFoundError`.
  - `DazNode.unparent()` moves a node to the scene root.
  - `DazNode.hierarchy(max_depth)` returns the descendant tree with
    elementIDs. `DazScene.load(path, replace=True)` clears the scene and then
    merges, which avoids `OpenNew`'s blocking "save changes?" prompt.
  Live-verified on Studio 4.24.
- **dazpy material helpers** (daz-mcp-server-et7), one call each:
  `DazNode.material_info()` (index, name, label and shader for every zone),
  `DazNode.resolve_material(ref)` (by label, then name, and the error lists
  the available zones), `DazMaterial.describe()`, `property_values()`
  (typed values: colors as `#rrggbb`, image maps as file paths),
  `set_property_value(name, value)` (a number, or `#RRGGBB` for colors),
  and `copy_from(source)`.
  `DazNode.apply_surface_preset(path, map_paths=, allow_missing=)` selects
  the node and all its surfaces and checks that the referenced texture maps
  exist before opening the preset, since Studio's Missing Files dialog
  blocks the server. `DazScene.content_path(relative)` resolves
  content-library paths. Live-verified on Studio 4.24.
- **dazpy frame-based keyframes** (daz-mcp-server-scz):
  `DazNode.find_numeric_property(name)` returns a `DazProperty` found by
  label or name across node properties and the modifier stack.
  `DazProperty.set_key_at_frame()`, `keys_by_frame()` and
  `remove_key_at_frame()` take timeline frames and convert them with
  `Scene.getTimeStep()`, where `set_key()`/`get_keys()` use DzTime ticks.
  `clear_keys()` now returns how many keys it removed.
- **dazpy property metadata and batch writes** (daz-mcp-server-ksl):
  `DazNode.property_details(kind)` and `property_detail(name)` return
  `PropertyDetails` (type, value, range, default, group path, and
  animatability via `canAnimate()`). `DazScene.set_numeric_properties(ops)`
  sets many properties across nodes in one call and reports each
  operation's error separately (`BatchPropertyResult`).
- **`DazSkeleton.look_at(point, chain)`** turns a weighted bone chain
  (for example chest, neck, head, eyes) toward a world point in one call
  and returns each bone's kept rotation (`LookAtResult`). Directions are
  worked out in each bone's own rotation frame, so turned figures and
  Genesis eyes (oriented 180° about Z) aim correctly. A final weight of 1
  aims the last bone exactly, within its joint limits. Live-verified on
  Genesis 9 and Genesis 8 Female: under 1° error within joint limits.
- **dazpy viewport, camera/light listing and environment mode**
  (daz-mcp-server-qrd):
  - `DazScene.set_viewport_camera(camera_or_label)` takes a `DazCamera` or
    a label, including Studio's built-in view cameras ("Perspective View",
    ...), and returns the previous camera's label.
  - `DazScene.camera_info()` / `light_info()` list cameras (position, focal
    length) and lights (position, flux, on) in one call.
  - `DazLight.aim_at(x, y, z)`, like `DazCamera.aim_at`.
  - `DazRenderSettings.draw_ground_plane` reads or sets whether renders
    draw the ground plane.
  - `DazRenderSettings.set_environment_properties([(names, value), ...])`
    sets Environment Options properties in one call.
  - `DazRenderSettings.environment_mode` / `set_environment_mode()` read
    and write Iray's Environment Mode on Studio 4 and 6.
- `DazNode.subdivision()` / `set_subdivision(view, render=None)` read and set
  the mesh's SubD levels (the shape's `SubDIALevel` / `SubDRenderLevel`).
- **dazpy dForce and Transfer Utility helpers** (daz-mcp-server-1kd):
  - `DazNode.add_dforce_dynamic_surface()` adds the modifier.
  - `dforce_influence_weights()` / `set_dforce_influence_weights(default,
    overrides)` read and write the per-vertex weights.
  - `set_dforce_property(name, value)` sets a modifier property.
  - `dforce_surface_properties(material)` /
    `set_dforce_surface_property(name, value, material)` read and write a
    surface's simulation settings.
  - `freeze_dforce(on=True)` freezes the simulated shape; this is dForce's
    "bake". `DazScene.freeze_dforce()` does the same for the whole scene in
    one call.
  - `DazScene.transfer_utility(source, target, ...)` runs the Transfer
    Utility silently.
  Errors list the modifiers or settings that are available. Verified live
  on Studio 4.24, except the Transfer Utility (unit-tested only).
- `DazNode.key_numeric_candidates([(names, [(frame, value), ...]), ...])` and
  `DazSkeleton.key_bone_axes({bone: {axis: [(frame, deg), ...]}})` keyframe
  candidate dials and single bone axes at timeline frames, in one call each.
- `DazNode.key_color(name, [(frame, (r, g, b)), ...])` keyframes a color
  property, such as a light's "Color".
- **dazpy content, asset and Morph Loader Pro helpers** (daz-mcp-server-z2h):
  - `DazScene.content_categories(parent)` / `content_files(category)` list
    content-library folders and `.duf` files across every content
    directory.
  - `DazScene.strand_hair_nodes()` lists Strand-Based Hair nodes.
  - `DazNode.save_support_asset(path, ...)` saves the node silently with
    `DzNodeSupportAssetFilter`.
  - `DazNode.load_morph(obj_path, ...)` builds a morph from an OBJ with
    Morph Loader Pro and returns `MorphLoadResult` (morph name and the
    loader's log).
  Verified live on Studio 4.24, except the support-asset save itself, which
  writes into the content library; its validation was checked.
- `DazScene.all_node_transforms()` entries add `element_id` and `type`
  (lights, cameras, bones, figures, wearables, props). `DazScene.time_step()`
  returns ticks per frame.
- `DazNode.fitted_item_info()` lists the items fitted to a figure as
  `FittedItem` (label, name, `clothing`/`hair`/`prop`, elementID).

### Fixed

- **`python tests.py unit` no longer touches a running DAZ Studio.**
  `tests/test_scene_check_live.py` was missing from the live-file list, so
  every unit run against a reachable Studio cleared its scene, loaded a
  Genesis 9 figure and rendered with Iray. It is now excluded like the other
  live files (and the unit run takes about a third of the time).
- **dazpy recipe rollback restores every entity's ownership record.** When
  `apply_recipe` failed after writing records for several existing entities,
  rollback restored the last entity's record onto the last node once per
  entity (a late-binding closure), leaving the others with the new, unapplied
  record. Each undo now binds its own node and record. Found by ruff B023.
- **Studio 6: package dependencies with a trailing newline are rejected.**
  The `.dzpkg` manifest's dependency check used a PCRE `^...$`, which also
  matches before a final `"\n"`, so `"requests\n"` passed on Studio 6 (Studio 4
  already rejected it). It now uses the same whole-string match as the other
  validators.
- **A render that writes no file now fails** (alaz). `POST /render` to an
  unwritable path (e.g. a folder on an unmapped drive) with the viewport
  engine reported `completed` and an SSE `complete` event with
  `file_size_bytes: 0`, because Studio's `renderFinished` signal said the
  render succeeded. The render script now checks for a non-empty output file
  after a successful render, so the job fails with `SCRIPT_ERROR`
  ("Render finished but wrote no file to ...") and the progress stream sends
  an `error` event. `POST /render/animation` checks each frame the same way
  and now restores the playhead even when a frame fails. Live-verified on
  Studio 4.24 and 6.26.
- **A render that doesn't succeed is `failed`, not `completed`** (rzp1). A
  render job whose script reported `success: false` without a client cancel
  (stopped from Studio's render window, a figure removed before the job ran)
  was marked `completed` with job-level `success: true`, and the progress
  stream sent `complete`. It's now `failed` with `SCRIPT_ERROR` and the
  script's error (or "Render did not complete (it failed or was stopped in
  DAZ Studio)"), and the stream sends `error`. A client cancel still gives
  `cancelled` / `JOB_CANCELLED`. Live-verified on Studio 6.26 by cancelling
  an Iray render in the UI.
- **`GET /render/{id}/progress` ends cleanly** (7qv4). After its terminal
  event the stream aborted the connection instead of sending the final
  chunk, so clients that read to the end failed with "Response ended
  prematurely". It could also end before writing a terminal event that was
  queued behind a progress event. It now ends with the zero-length chunk once
  every queued event has been sent.
- **Imported and saved settings use the pane's ranges** (yau7.5.2).
  `SettingsService` validated and clamped some settings against wider
  ranges than the settings pane allowed (timeout 1-300 s, concurrent
  requests 1-50, rate limit 1-10000 requests per 1-3600 s). A value
  inside the wide range but outside the pane's range was then silently
  clamped to the nearest bound by the spin box. Both now share the
  documented ranges in `include/ServerConfig.h`, so an out-of-range value
  is reported and replaced with the default.

- **`POST /render/batch` is all-or-nothing** (9qph). When the queue ran out
  of room partway through a batch, the server returned a retryable 503 after
  some variants were already queued, so an identical retry queued them
  twice. Capacity for every variant is now checked and the variants are
  enqueued under one lock: a full queue rejects the whole batch with 503
  `SERVER_UNAVAILABLE` ("No variants queued: ...") and queues nothing, which
  makes the retryable flag accurate.
- **dazpy: every exception is importable from `dazpy` and `dazpy.aio`**
  (yau7.6.1). `DazError`, `AuthenticationError`, `ServerResponseError`,
  `StudioBusyError`, `ScriptRuntimeError`, `ScriptSyntaxError` and the rest
  were only reachable through `dazpy.exceptions`. `ConnectionError` and
  `TimeoutError` are importable by name but stay out of `__all__`, so
  `from dazpy import *` never shadows the builtins.
- **dazpy: `except TimeoutError:` / `except ConnectionError:` now catch SDK
  errors** (yau7.6.2). `dazpy.TimeoutError` and `dazpy.ConnectionError`
  subclass the builtins as well as `DazError`; messages are unchanged.
- **dazpy and daz-ts: NaN/infinity no longer produce invalid or garbage
  DazScript** (yau7.6.5). A non-finite number passed to a numeric setter
  (position, rotation, scale, morph value, focal length, gamma, keyframe
  value, ...) used to reach Studio as `nan` (a ReferenceError) or as
  `NaN`/`Infinity`, written into the scene. It now raises `ValueError`
  (dazpy) or `RangeError` (daz-ts) before any request is sent, via the new
  `ScriptBuilder.js_num` / `ScriptBuilder.jsNum` helpers, which
  `serialize_arg` / `serializeArg` also use (nested values too). JSON payloads
  embedded in dazpy scripts (poses, recipe transforms, numeric candidates,
  dForce weight overrides, ...) go through `ScriptBuilder.to_js`
  (`json.dumps(..., allow_nan=False)`), so they are checked too (yau7.6.10).
- **dazpy: render-progress SSE streams are always closed, and `on_progress`
  errors are raised** (yau7.6.4). `render(..., on_progress=...)` (sync and
  async) used to treat an exception from the callback as "SSE unavailable"
  and silently fall back to polling. It now closes the stream and re-raises
  it. The sync wait closes the stream response on every exit,
  `AsyncDazClient` closes it as soon as the wait returns rather than at
  garbage collection, and `DazClient.stream_render_progress()` /
  `stream_scene_events()` close a non-200 response before returning `None`.
- **dazpy: `retry_on_busy` honours `Retry-After` and the server's
  `retryable` flag; `AsyncDazClient.waiting_out_busy()`** (yau7.6.3). Each
  retry now waits at least the server's `Retry-After` (it used to ignore it
  and back off from 1 s). Errors the server marks `retryable`
  (`RATE_LIMIT_EXCEEDED`, `SERVER_UNAVAILABLE`, `IDEMPOTENCY_KEY_IN_FLIGHT`)
  are retried too. `render_batch_submit` retries them only against plugin
  2.17+, whose batches are all-or-nothing (see below); an older plugin could
  have queued part of the batch. `ServerResponseError.retry_after` carries the
  header. `AsyncDazClient` gains `waiting_out_busy(max_wait)`, scoped to the
  current task, and its retry deadline uses `time.monotonic()` instead of the
  deprecated `asyncio.get_event_loop()`.
- **Package Runner: first-run uv install piped an unpinned script into a
  shell** (yau7.4.6). The toolchain bootstrap ran astral's install script
  (`irm … | iex` on Windows, `curl … | sh` on macOS) with no version pin or
  checksum, so a compromised endpoint would run code in the user's session.
  It now downloads the uv 0.13.7 release archive for the platform with the
  system `curl` (HTTPS only, no shell), checks its SHA-256 against a digest
  built into the plugin, and only then extracts the `uv` binary. A mismatch
  fails the `install-uv` step and deletes the download. An existing
  `bin/uv` is still reused as before.
- **Package Runner: `.dzpkg` extraction accepted Windows device names and
  alternate data streams** (yau7.4.4). An archive entry such as `CON`,
  `nul.txt`, `sub/COM1.json` or `foo:bar` passed the path check. Each path
  segment is now rejected if it is a reserved device name (with or without
  an extension), contains `:` or another character Windows forbids in file
  names, or ends in a dot or space. A failed write (for example on a full
  disk) is now reported as an error when extracting an entry or writing
  `dsp_runner.py`, the package inputs file or the dependency status cache,
  where before it could leave a truncated file and report success.
- **Package Runner: a hung package froze DAZ Studio** (yau7.4.3). The
  importer waited for the package process with no limit, on the main thread
  that also serves the HTTP API. The process is now killed after the
  manifest's optional `timeoutSeconds` (default 1800, at most 86400) and the
  import reports an error.
- **Package Runner: manifest `dependencies` and `entryPoint` were not
  validated** (yau7.4.5). A dependency starting with `-` reached
  `uv pip install` as an option (for example `--index-url` pointing at
  another index), and `entryPoint` could be an absolute path or climb out
  of the package with `..`. Dependencies must now be plain requirements
  (name, optional extras and version specifiers), and `entryPoint` must
  resolve to a file inside the package. Both are checked before the package
  replaces an existing install.
- **dazpy: `fitted_items()` included the figure's bones** (the root bone is
  a direct child of the figure) and returned name-bound proxies. It now
  skips bones and binds by elementID.
- **dazpy: `export_fbx()` / `export_obj()` failed silently** when the
  exporter was missing or `writeFile` returned an error. Both now raise
  `DazError`.
- **dazpy: lights were typed as cameras.** `DzLight` inherits `DzCamera`,
  and `DazScene.nodes()` checked for cameras first, so every light came
  back as a `DazCamera`. Lights are now checked first, and `resolve_node()`
  does the same.
- **dazpy: `create_light()` / `create_camera()` without a name returned an
  unusable proxy.** Studio leaves a new node's name empty, so the proxy
  looked up `Scene.findNode("")`. Both now return a proxy bound to the new
  node's elementID.
- **dazpy: `DazBone` methods inherited from `DazNode` read the wrong figure.**
  `position`, `label`, visibility, transforms and the other `DazNode` methods
  looked the bone up with `Scene.findNode(<bone name>)`. Every Genesis
  figure has a bone named `head`, so with two figures loaded,
  `g8.find_bone("head").position` returned Genesis 9's head. They now
  resolve through the bone's own skeleton, as `DazBone`'s own methods
  already did. `reparent()` and `fit_to()` likewise resolve their target
  node through its proxy. Plain nodes generate the same lookup as before.
  Live-verified on Studio 4.24.
- **dazpy: `DazPose.apply_full()` (and so `DazSceneState.apply()`) failed
  on figures with file properties.** It wrote 0 to every figure property
  missing from the pose, including `DzFileProperty` entries that some
  content adds (for example "Preview Clothing Template"), and Studio
  rejected the script. It now zeroes only number-valued properties, the
  same set `capture()` records, so it also no longer clears a figure's
  "Point At" target. Live-verified on Studio 4.24.

## [2.16.0] - 2026-11-23

Plugin, dazpy and daz-ts release: plugin and dazpy 2.16.0, daz-ts 0.2.0.
Upgrade the plugin. It fixes a crash in render progress streams and a bug
that could leave every request getting 429, and it adds a trust boundary for
artifact downloads (see the upgrade note under **Security**). dazpy 2.16.0
still works with plugin 2.12 or newer, and daz-ts 0.2.0 with plugin 2.11 or
newer.

### Added

- **dazpy pre-render checks:** `DazScene.check(camera=None, *, engine,
  resolution, allow_crop)` and `dazpy.recipe.check(recipe, scene, shots=)`
  return a `CheckReport` of `CheckFinding`s with a severity. Framing: a figure
  partly outside the camera's frame (`subject_out_of_frame`, with the edges
  crossed, so a cut-off head shows as `top`), entirely outside it
  (`subject_not_in_frame`), or no figure in view at all (`no_subject_in_frame`,
  error). Lighting: `no_light` (error) when no light is on, the environment is
  Scene Only or at intensity 0, and the headlamp is off. One Studio script per
  check. Recipe shots gain `allow_crop` (schema v1, optional) to silence the
  framing warnings for a deliberate crop. `recipe.apply(..., require_clean=True)`
  rolls back when the applied scene has check errors (`ApplyResult.check`), and
  `recipe.render(..., require_clean=True)` raises the new `SceneCheckError`
  before rendering.
- **dazpy:** `DazScene.create_group(name, label=None, position=None)` creates
  an empty group node (`DzGroupNode`), e.g. a camera-rig parent, and returns
  it as a `DazNode`. The label (default: the name) is set after the node is
  added, since DS4 drops a label set before `Scene.addNode`.
- **daz-ts:** ports of `dazpy.shots` and `dazpy.shot_library` as the
  `shots` and `shotLibrary` modules: typed shot/coverage models with
  `applyShot`, the shot builders, line-of-action and thirty-degree
  continuity checks, camera moves, rack focus, dialogue coverage and
  `applyCoverage`. Plans serialise to dazpy's JSON format, so either SDK
  reads the other's. `DazCamera` gains `setFocalDistanceAtFrame()` and
  `clearFocalDistanceKeys()`.
- **daz-ts:** `MIN_SERVER_VERSION` (2.11, the oldest plugin daz-ts needs)
  and `DazClient.checkServerVersion()`, which reads `GET /status` and returns
  a `VersionCheck` (`compatible`, upgrade `message`). Unlike dazpy, daz-ts
  never checks on its own; call it when you want to know.
- `SECURITY.md` (supported versions, private vulnerability reporting, scope)
  and a docs index at `docs/README.md`. Plans for shipped features moved to
  `docs/superpowers/plans/archive/`.
- **daz-ts on npm:** the package is now `@bluemoonfoundry/daz-ts`
  (`npm install @bluemoonfoundry/daz-ts`; imports change from `"daz-ts"`).
  It has its own release train: a `daz-ts-v<version>` tag publishes it from
  `publish-daz-ts.yml` via npm trusted publishing with provenance.
  `scripts/check_daz_ts_version.py` keeps the tag, `package.json` and
  `package-lock.json` in step. The release tarball is now
  `bluemoonfoundry-daz-ts-*.tgz`.

- **daz-ts:** Phase 5 multi-figure interaction posing, ported from dazpy:
  rig profiles (`buildRigProfile()`, `FigureRigProfile`: rig family, bone
  chains, anchors), `InteractionPlan` and its constraint classes
  (`HandTarget`, `FootTarget`, `LookAtTarget`, `BalanceTarget`,
  `ContactTarget`, `PoseTarget`), the IK solver (`alignHandTarget()`,
  `alignFootTarget()`, `alignSingleLimbTarget()`), the recipe builders
  (`buildHugRecipe()`, `buildKissRecipe()`, `buildHandshakeRecipe()`,
  `buildFightRecipe()`, `buildSitRecipe()`, `buildTouchRecipe()`,
  `buildFaceEachOtherRecipe()`) and `DazScene.applyInteractionRecipe()`.
  A builder returns the same constraints as dazpy's `build_*_recipe` for
  the same inputs.
- **dazpy / daz-ts math3:** `Quat.from_dz` / `to_dz` and `from_dz_euler` /
  `to_dz_euler` (`fromDz` / `toDz`, `fromDzEuler` / `toDzEuler` in daz-ts)
  convert to and from Studio's `DzQuat`, which stores the conjugate of the
  math3 quaternion for the same rotation, and Studio's rotation-order
  strings, which are the reverse of math3's `order`. Verified live on
  Genesis 9 bones and a camera.

### Changed

- **dazpy / daz-ts:** the hug recipe's arms now wrap around the partner
  instead of reaching for the front of its shoulder. Hand targets gain
  `wrap` (`HandTarget(..., wrap=True)` / `{ wrap: true }`): the arm passes
  two waypoints beside the partner's ribs, under its arm, then stops on the
  upper back. A hand-only pass turns the fingertips across the back toward
  the spine, bending at most `WRAP_HAND_LIMIT` (70 degrees) per axis. A
  wrapped partner is staged at `WRAP_SEPARATION` (26 cm, origin to origin),
  inside the 30 cm reach minimum. Live DS6, 2 x Genesis 9: both arms
  converge (39.4 -> 0.13 cm). Each wrist ends 10.8 cm behind the partner's
  spine, each elbow 18 cm out to the side (outside the ribs), and the
  fingertips 1.2 cm from the spine. `alignSingleLimbTarget` takes an
  explicit `chain` option.
- **dazpy / daz-ts:** the face_each_other recipe now turns the second actor
  in place to face the first figure's origin (or, when both stand at the same
  spot, to face back along the first figure's heading). It moves nobody and
  runs no IK. Before, it validated but left both figures as they were. The
  pose patch's `figureYawDegrees` / `figure_yaw_degrees` carries the turn.
- **dazpy / daz-ts:** the hug, kiss, handshake and fight interaction recipes
  now turn the second actor to face the first before staging and place it
  straight in front, at a distance the limbs can reach (0.85 of an arm's
  reach from the shoulder joint, 0.95 of a leg's from the hip). Before, staging only moved figures sideways, so in a hug or kiss
  the second actor's hand had to reach behind its own body. Handshake hands
  now aim at one meeting point between the two figures. In the kiss recipe,
  B's hand now goes to A's opposite shoulder (`r_shoulder` for B's
  `l_hand`), not the cross-body one. The pose patch has
  a new `figureYawDegrees` / `figure_yaw_degrees` field. Applying it needs a
  skeleton with `localEuler`/`setRotation` (`local_euler`/`set_rotation`),
  which `DazSkeleton` has. Touch and sit staging is unchanged (y1td).

- **Licensing:** the repository now has a `LICENSE` file: AGPL v3 for the
  plugin, with an additional permission to link with the DAZ Studio SDK and
  DAZ Studio. `dazpy` and `daz-ts` are MIT and ship only their own MIT
  license. dazpy's PyPI description is now `dazpy/README.md`.

### Security

- **Artifact trust boundary:** `GET /artifacts/{id}/{artifact_id}` (and its
  thumbnails) now serves a declared output only when the opened file's real
  path, with symlinks and junctions resolved, is inside an allowed artifact
  folder. Defaults: the system temp folder plus the user's Documents,
  Pictures, Desktop and Downloads. Configure the list, or switch the
  restriction off, under **Artifact Folders** in the server pane. Files under
  `~/.daz3d` are always refused. A refused file answers HTTP 403
  `ARTIFACT_OUTSIDE_ROOTS` and lists as `available: false`; `/capabilities`
  reports `security.artifact_roots_enabled` and `security.artifact_roots`.
  dazpy raises `ServerResponseError` and daz-ts `ArtifactError` for it (not
  `AuthenticationError`). **Upgrade note:** jobs that write outputs elsewhere
  (e.g. `D:/renders`) need that folder added.

- **Server:** the API token is compared in constant time. On macOS the
  token file is created with mode 0600 before anything is written to it, so
  it is never briefly readable by other users. The zip entry-count limit
  can no longer be skipped by a zip64 archive whose count overflows a
  32-bit integer. The auth, IP whitelist and rate-limit on/off flags are
  now thread-safe.

### Fixed

- **dazpy on Studio 4:** the environment (Environment Options) is now found
  on Studio 4, which keeps it as a scene node rather than a render element.
  `apply_hdri_environment` no longer raises `RenderError`, and recipe
  environment reads and `set_environment` work there.
- **dazpy:** the first scene-recipe `apply` after Daz Studio starts could fail
  and roll back: the first Genesis 9 load on a cold DS4 takes 19–32s (warm:
  ~15s), past the client's 30s HTTP timeout. Recipe asset loads and pose-preset
  opens now wait up to 300s. `DazClient.execute()` takes a per-call `timeout`,
  and timeout errors report the timeout that actually expired.
- **dazpy / daz-ts:** `DazCamera.depth_of_field` / `depthOfField()` returned
  the bool property's raw `1`/`0` instead of `True`/`False` (typed `bool`).
  Found by the new shot live tests (`tests/test_shots_live.py` and
  `daz-ts/test/integration/shots.integration.test.ts`, same scenarios).
- **dazpy / daz-ts:** `DazViewport.capture` failed on Studio 6 ("Property
  'updateGL' ... is not a function"): Qt6's `Dz3DViewport` has no
  `updateGL()`. The capture scripts now call `update()` when `updateGL()` is
  missing.
- **Scene recipes:** changing only an actor's pose no longer moves the figure
  when the pose preset also sets the figure's root transform (common in
  prop-interaction poses). The figure node's transform is kept across the
  pose; the recipe's `transform` channel still wins when it changes too.
- **dazpy / daz-ts on Studio 6:** Studio 6's script engine lists `inherits`,
  `className`, `deleteLater` and `name` in every `for...in` loop. Scene-state
  restore reported them as missing cameras/lights, and a recipe rollback that
  had to reparent nodes could fail. Every generated loop now skips inherited
  keys.
- **dazpy / daz-ts:** `AuthenticationError` (HTTP 401/403) now keeps the
  server's `ErrorResponse` fields: `status_code`/`error_code`/`detail`/
  `retryable` in dazpy, `statusCode`/`errorCode`/`detail`/`retryable` in
  daz-ts (e.g. `AUTH_INVALID_TOKEN`, `IP_NOT_WHITELISTED`). The message uses
  the server's `error` text when the body is JSON.
- **Server:** sync `POST /execute` and `POST /scripts/{id}/execute` no longer
  use up the concurrent-request limit behind a long or stuck script. Each
  queued request used to wait for the main thread with no timeout, even
  after its client disconnected, until every new request got 429
  `CONCURRENT_LIMIT_EXCEEDED`. A request still queued when its client
  disconnects or the server timeout passes is now dropped and answered with
  503 `STUDIO_BUSY`.
- **Render progress (SSE):** an SSE client disconnecting just as a render
  finished could make the server write to freed memory. Event fields are
  now fully JSON-escaped, so a newline in a render error or output path no
  longer breaks the stream. The `complete` event of an animation render
  reports the total size of its frames instead of 0. The three 404s from
  `GET /render/{id}/progress` now return the standard `ErrorResponse`.
- **dazpy shots:** shot and recipe framing now match Studio, which applies a
  camera's Frame Width to the frame *height* at any aspect. Framing used it
  as the width, so every shot stood 1/aspect too far back (33% too loose at
  4:3), and thirds compositions, `compose_aim` and the two-shot fit used the
  wrong frame width. `over_the_shoulder` takes `aspect`, and the coverage
  and dialogue builders pass it on.
- **dazpy / daz-ts interaction recipes:** figures are staged from their real
  anchor offsets and kept on the floor; before, every figure was staged at
  the origin and two-figure recipes left the figures overlapping. Contact
  targets stop at the partner's skin, not inside it at the joint. Genesis 9
  gains a `chest` anchor and every rig gains `l_hip` / `r_hip`, so the
  fight recipe's strikes resolve. `BalanceTarget`'s pelvis takes an anchor
  or a bone name in both validation and staging. A target with no point and
  no resolvable figure is reported as unresolved instead of being aimed at
  the world origin. Genesis 3/8 `*Bend` bones are no longer treated as
  helper bones and left out of the IK chains.
- **Server:** zip package installs remove their staging folder when the final
  step fails. Token-loading messages, including a crypto-API failure, now
  appear in the server log; they were dropped before the log view existed.
- **Build:** `./build.sh --debug` now produces a Debug build on macOS
  (single-config generators); CMake no longer forces Release.

## [2.15.0] - 2026-11-19

dazpy-only release. The plugin binaries are rebuilt with the new version
number; no plugin code changed, and plugin 2.12.x users need not upgrade.
2.14.0 was tagged in this changelog but never published to PyPI or GitHub
Releases; its changes ship in this release.

### Added

- **daz-ts 0.1.0**, a TypeScript/Node.js (>= 18) SDK in `daz-ts/`: the
  counterpart to dazpy, at parity with its client, batching, scene-graph
  proxies, rendering, pose/animation/scene-state capture, and the poses,
  materials, lighting and cinematics helpers. Interaction/IK posing is not
  ported yet. daz-ts versions independently of the plugin and dazpy. It is
  built and unit-tested in CI and attached to GitHub releases as
  `daz-ts-*.tgz`; it is not on the npm registry yet.
- **`dazpy.shots`**: typed, JSON-serialisable `Shot`, `Sequence` and
  `CoveragePlan` models (shot size, angle, lens, composition, orbit/keyframed
  movement, focus pulls, blocking and gaze beats, lighting continuity,
  storyboard metadata, render outputs) and `apply_shot()`. The
  `dazpy.cinematics` builders now run through it (same API and behaviour;
  each gains `to_shot()`). Static shots and coverage plans convert to scene
  recipe cameras and shots (`Shot.to_recipe()`,
  `CoveragePlan.merge_into_recipe()`). New `DazCamera.set_focal_distance_at_frame()`
  / `clear_focal_distance_keys()` for focus pulls.
- **`dazpy.shot_library`**: common cinematic shots on top of `dazpy.shots` --
  establishing, master, two-shot, clean singles, insert, POV, over-the-shoulder
  and shot/reverse-shot pairs; a `LineOfAction` that keeps every camera on one
  side of the 180-degree line (eyelines match across cuts) with `check_axis`,
  `check_thirty_degree` and `check_plan`; headroom and lead-room composition;
  push-in/pull-out, arc and dolly/truck/pedestal/crane/pan/tilt/handheld moves;
  rack focus and depth-of-field limits; single-actor coverage presets,
  two-actor dialogue coverage and `conversation()` cutting dialogue beats; consistent `shot_name()` ids;
  `compose_aim()` (thirds / golden section), `look_rotation()` with dutch roll,
  and camera-pose helpers that accept `DazNode.rotation`'s quaternion.
  `apply_shot()` gains `clear_keys=False` so successive moves on one camera chain.
- **Scene recipe cameras** (additive, still `recipe_version` 1): `shot_type`
  accepts `extreme_wide`, `wide`, `medium_wide`, `medium_close_up` and
  `extreme_close_up` as well; new `angle` (`eye_level`, `high`, `low`,
  `birds_eye`, `worms_eye`; exclusive with `elevation_deg`) and `composition`
  (`center`, `left_third`, `right_third`) for framing cameras.

## [2.14.0] - 2026-11-18

dazpy-only release. The plugin binaries are rebuilt with the new version
number; no plugin code changed, and plugin 2.12.x users need not upgrade.

### Fixed

- **`DazScene.undo_last()` / `redo_last()`** called `App.getUndoStack()`,
  which DazScript doesn't have, so both failed. They now use the global
  `UndoStack`.
- **Bone rotation order was always `""`.** `DazBone.rotation_order`,
  `DazSkeleton.bone_metadata()` and `DazScene.scene_snapshot()` returned the
  `DzRotationOrder` object, which serializes to an empty string. They now
  return the real per-bone order (e.g. `"YZX"`, `"XZY"`). Code that reads
  `rotation_order`, including the interaction/IK helpers, now gets real values.

### Added

- `DazScene.run_dforce_simulation(memorized_pose=...)` sets the active
  simulation engine's `startFromMemorizedPose` global setting before
  simulating. It mirrors the "Start Bulge from Memorized Pose" checkbox in
  DAZ Studio's Simulation Settings pane.
- `DazSkeleton.bone_metadata()` entries carry `rest_orientation` (the bone's
  rest quaternion, `x/y/z/w`) and `axis_limits` (live `min`/`max` per rotation
  axis).

## [2.13.0] - 2026-11-16

dazpy-only release. The plugin binaries are rebuilt with the new version
number; no plugin code changed, and plugin 2.12.x users need not upgrade.

### Changed

- **dazpy plugin version check.** The check now compares the plugin against
  `dazpy.MIN_SERVER_VERSION` (the oldest plugin this dazpy needs, currently
  2.12) instead of dazpy's own version, so a dazpy-only release no longer tells
  users to upgrade an unchanged plugin. It re-checks after a dropped connection
  and when the plugin's `X-Server-Instance-Id` changes (Studio restarted), and a
  check that couldn't reach Studio no longer counts as done. The warning names
  the plugin's address and puts upgrading the plugin first, and is emitted once
  per running plugin.

### Added

- `dazpy.VersionCheck` and `client.version_check`: the latest check's plugin
  and dazpy versions, the minimum, the URL checked, `compatible`, and an upgrade
  `message`.
- `on_version_check=` on `DazClient` and `AsyncDazClient`: a callback receiving
  every completed check, so apps (such as an MCP server) can show it where
  their users look.
- `dazpy.MIN_SERVER_VERSION`.

## [2.12.0] - 2026-11-15

### Added

- **Scene recipes (5d6f.18).** New `dazpy.recipe` module: `validate`, `plan`,
  `apply`, `observe` and `render` over a versioned JSON scene description
  (`schemas/scene-recipe.v1.schema.json`, also shipped as dazpy package data and
  returned by `recipe_schema()`). Apply is incremental and three-way: it
  compares the recipe, the last-applied state and the live scene, keeps hand
  tweaks with a `hand_tweak_kept` warning, and reports conflicts
  (`on_conflict="ask" | "recipe_wins" | "scene_wins"`, per-path `resolutions`).
  A failed apply rolls back by compensation. Sync only; no `dazpy.aio`
  variants. Includes `docs/examples/recipes/g9-portrait.json`, live tests
  (`tests/test_recipe_live.py`) and `docs/scene_recipes.rst`.

- **`DazClient.waiting_out_busy(max_wait)`.** A context manager: within it,
  this client's calls on the current thread (including those the node and
  scene proxies make) retry a busy Studio as if passed `retry_on_busy=True`.
  Studio 6 reports busy briefly after a load or clear; the recipe functions
  use it (up to 120 s per call).

### Fixed

- **`DazScene.load` now merges, as documented.** It passed load mode `0`
  which Studio treats as open (it replaced the current scene); it now passes
  `DzScene.MergeFile`. Callers that relied on it clearing the scene should
  clear first.

## [2.11.0] - 2026-11-15

### Added

- **Companion-plugin discovery registry.** Plugins can name themselves with
  `registerCompanionPlugin(name, version, description)` and attribute routes
  with a 5th `pluginName` argument to `registerPluginRoute()` (the 4-argument
  form still works). `GET /capabilities` adds `companion_plugins`: each plugin's
  name, version, description and routes; unattributed routes are grouped by
  handler class with `"registered": false`. `plugin_routes` entries gain
  `plugin`. The parity check's hand-kept route list moved to
  `companion_plugins.json`, and `check_openapi_parity.py --live URL` checks a
  running server's companion routes against it and `openapi.yaml`.

- **Artifact thumbnails.** `GET /artifacts/{id}/{artifact_id}?thumbnail=<px>`
  returns a scaled PNG (or JPEG with `format=jpeg`) of an image artifact: the
  longest edge fits in 16-1024 px, the aspect ratio is kept, and nothing is
  upscaled. The HTTP worker reads the file. Decoding and scaling run on the
  main thread through a queued call with a 10 s timeout, and the server
  answers `503 STUDIO_BUSY` while Studio is busy, so no request hangs behind
  a render. Results are cached per file size/mtime (`X-Thumbnail-Cache`).
  Artifacts that can't be thumbnailed return the new `422
  THUMBNAIL_UNSUPPORTED`. `GET /artifacts/{id}` entries gain
  `thumbnail_supported`. `/capabilities` adds `features.artifact_thumbnails`,
  `thumbnail_source_formats` and `limits.thumbnail_min_px` / `_max_px` /
  `_max_source_mb`. dazpy adds `get_artifact_thumbnail()` on `DazClient` and
  `AsyncDazClient`.

- **Job liveness and progress metadata.** Status, result and `GET /requests`
  records now carry `progress_supported`, `progress_source`
  (`frames` / `report` / `none`), `last_activity_at` and, while the job is
  active, `idle_ms`. Activity comes from job start, frame boundaries,
  report-file writes (so `{"type":"heartbeat"}` keeps a long step alive),
  printed lines on Studio 4, and completion. New `/capabilities` flags:
  `job_activity`, `animation_frame_progress`.

- **Per-frame progress for `/render/animation` on Studio 6.** Studio 6 shims
  `print()`, so the `[DAZPY_FRAME]` marker never reached the server and
  animation renders reported no progress until they finished. The animation
  script now also writes a server-owned frame report that polling workers read
  live. On both SDKs `observation.progress` reports frame N of M (`frame`,
  `current`, `total`, `phase`, `message`). The SSE frame events are still
  Studio 4 only.

- **Live smoke-test matrix: `tests/smoke_live.py`.** A scoped check against a
  running DAZ Studio covering API basics, async jobs, both SSE streams, one
  64×64 render per engine (Iray / Filament / viewport), and optionally the
  vangard-daz-mcp tools. Render settings are snapshotted, read back after every
  change (job readback plus an independent live read), and restored. `--record`
  writes a per-release × SDK report to `docs/smoke-results/`. A
  `workflow_dispatch` workflow (`live-smoke.yml`) runs it on a self-hosted
  runner. See `docs/LIVE_SMOKE.md`.

- **dazpy covers every documented operation.** `DazClient` and
  `AsyncDazClient` add `list_scripts()` (`GET /scripts`),
  `delete_script(name, missing_ok=False)` (`DELETE /scripts/{id}`) and
  `export_geometry_frames(frames, ...)` (`POST /geometry/frames`), which decodes
  the binary DZGF payload into a `GeometryFrames` object (`frame(n)`,
  `bone(name)`, `raw` bytes for numpy). `parse_geometry_frames()` is exported
  for callers that fetch the payload themselves.

- **Artifact downloads: `GET /artifacts/{id}` and
  `GET /artifacts/{id}/{artifact_id}`.** Clients no longer need to share a
  filesystem with DAZ Studio to fetch job outputs. Only files the job declared
  can be downloaded: `reportFile` outputs, plus the image(s) a render job wrote,
  which now also appear in its output manifest. Manifest entries gain a stable
  `artifact_id` and a `url`. Downloads support byte ranges (206 / 416) and
  `HEAD`, and go through the IP whitelist and auth. New error codes:
  `404 ARTIFACT_NOT_FOUND` and `410 ARTIFACT_UNAVAILABLE`. dazpy adds
  `list_artifacts()`, `download_artifact()` and `download_artifacts()` to
  `DazClient` and `AsyncDazClient`.

- **`GET /capabilities` discovery endpoint.** Returns the plugin, DAZ Studio,
  SDK and Qt versions, every route (including companion-plugin routes), feature
  flags, the current body/script/batch/animation/queue limits, rate limit and
  security settings, and the render engines read live from `DzRenderMgr`.
  `compatibility_hash` changes only when routes, feature flags or the schema
  change. While DAZ Studio is busy the server returns its last snapshot instead
  of 503. dazpy adds `DazClient.capabilities()` and
  `AsyncDazClient.capabilities()`.

- **`Idempotency-Key` on job submission.** `/execute/async`,
  `/scripts/{id}/async`, `/render`, `/render/batch` and `/render/animation`
  accept the header. A retry with the same route, body and key within an hour
  returns the original response (`idempotent_replay: true`) instead of queueing
  a second job. Reusing a key with a different body returns
  `422 IDEMPOTENCY_KEY_REUSED`. A retry while the first request is still being
  handled returns `409 IDEMPOTENCY_KEY_IN_FLIGHT`.

- **Server identity and correlation IDs.** Every response carries an
  `X-Server-Instance-Id` header, a new random ID on each server start. It is
  also reported on `/status`, `/health`, `/capabilities` and every job
  response, so clients can detect a restart. Job routes accept
  `X-Correlation-Id` (or generate one) and echo it, and async job records store
  it. `/status`, `/health` and job responses also report `scene_revision`, a
  counter of observed scene changes and executed scripts.

- **Retry safety documented per operation** in the README and `openapi.yaml`.

- dazpy: every `*_submit` method takes `idempotency_key=` and
  `correlation_id=`, and `ServerResponseError` gains `.retryable`.

- **`DazSceneState` restore report and optional full-scene backup.**
  `DazSceneState.apply()` now also returns `skipped` (one
  `{"kind", "name", "reason"}` entry per figure, camera, light or fit target
  deleted since capture), `complete` and `backup`. `restored` and `errors`
  are unchanged, and skipped nodes still appear in `errors`.
  `DazSceneState.capture(scene, backup_path=...)` writes a `save_copy()`
  backup before capturing and keeps the result in `.backup` (round-trips
  through `to_dict()`/`from_dict()`). The README's new "Pose Checkpoints vs.
  Full Scene Backups" section lists what a checkpoint does and does not
  cover.

- **Configurable stuck job timeout.** A new **Stuck Job Timeout** setting under
  Advanced Limits (5–1440 minutes, default 30) sets how long an async job can
  run before it is reported as `stale`. It applies immediately, without
  restarting the server.

- **Daz Studio 6.26 on macOS.** Releases ship
  `libdsp_DazScriptServer-ds6.26-macos.dylib`, built against the 6.26 macOS SDK.
  The single x86_64 build serves both Intel and Apple Silicon Macs, since
  Studio 6 runs under Rosetta 2. The macOS DS6 output now keeps the `lib`
  prefix (`libdsp_DazScriptServer.dylib`), matching the SDK samples
  ([#51](https://github.com/bluemoonfoundry/daz-script-server/issues/51)).

### Changed

- **`GET /render/{id}/progress` streams animation frame events on Studio 6.**
  Studio 6 shims `print()`, so the `[DAZPY_FRAME]` marker never reached the
  stream there. The SSE handler now polls the job's server-owned frame report,
  every 0.5 s, the same source job status uses, and emits `progress` events
  (`percent`, `frame`, `total_frames`) as Studio 4 already did. Frames faster
  than 0.5 s are merged into an event for the latest frame. Frame events
  are never duplicated or reordered, and a subscriber that joins mid-render
  first gets the latest frame. The OpenAPI example payloads for this stream now
  match what the server sends.

- **`DazSceneState.apply()` treats only `NodeNotFoundError` as a missing
  skeleton.** Any other lookup failure is now reported as
  `Failed to look up skeleton <name>: …` in `errors` instead of
  `Skeleton not found`, and is not listed in `skipped`.

- **One error format everywhere.** Every failure now returns
  `{"success": false, "error_code", "error", "retryable", "detail"?}`. This
  replaces the bare `{"success": false, "error": "…"}` bodies from unknown
  request IDs, render-cancel misuse, registry deletes and companion-plugin
  404/503 responses. httplib's own empty-body errors (404, 400, 500) get the
  same JSON. Sync and async script failures keep HTTP 200 and now include
  `error_code: "SCRIPT_ERROR"` (or `JOB_CANCELLED` / `JOB_STALE` for jobs).
  New codes: `REQUEST_NOT_FOUND`, `ROUTE_NOT_FOUND`, `NOT_A_RENDER_REQUEST`,
  `REQUEST_ALREADY_FINISHED`, `BAD_REQUEST`, `IDEMPOTENCY_KEY_IN_FLIGHT`,
  `IDEMPOTENCY_KEY_REUSED`, `SCRIPT_ERROR`, `JOB_CANCELLED`, `JOB_STALE`. The
  `error` text for unknown request IDs changed, so clients should branch on
  `error_code` instead.

- `/capabilities` `compatibility_hash` changes, because new feature flags
  were added (`idempotency_key`, `correlation_id`, `server_instance_id`,
  `scene_revision`, `error_envelope`).

- **dazpy finds Iray render settings by class, not by position.** Iray
  Canvases and the HDRI/environment helpers used to read
  `getRenderElementObjects()[1]` and `[3]`. They now look for
  `DzIrayPropertyHolder` and `DzEnvironmentNode` by class, then by label.
  Only if neither matches do they fall back to the old index, and then they
  raise a `RuntimeWarning`. Checked live on DAZ Studio 6.26. Those groups only
  exist while the render type is Software (Iray); in viewport mode they are
  absent, the canvas/environment calls return `None` or do nothing as before,
  and the error messages now say to switch to Iray.

- **Cancelling a running job no longer claims it was cancelled.** A running
  script can't be interrupted, so cancelling it now returns
  `cancel_requested` (render jobs also get `killRender()`). When the script
  returns, the status becomes what really happened: `cancelled` (render
  aborted), `completed_after_cancel_request` (result kept) or `failed`. Jobs
  that run past the stuck job timeout become `stale` instead of a permanent
  `failed`, and change to `completed_after_stale` if they finish later.
  `cancel_requested_at` and `stale_at` stay in responses. Clients that treated
  the cancel response's `"cancelled"` as final should poll for the outcome.

### Fixed

- **Request body limit on every route.** The configured Max Request Body Size
  was only checked on `POST /execute`, after httplib had already buffered up to
  100 MB. The server now passes the limit to httplib, which stops reading at the
  cap and returns 413 `BODY_TOO_LARGE` on every route.

- **IP whitelist and rate limiter on every authenticated route.**
  `/scripts/register`, `DELETE /scripts/:id`, `/requests/*`,
  `/render/:id/cancel`, `/render/:id/progress`, `/scene/save-copy`,
  `/geometry/frames` and `/scene/events` only checked the token. They now run
  the IP whitelist too, and the POST/DELETE routes are rate limited. Polling and
  streaming GETs are not rate limited.

- **Companion-plugin routes now require authentication.** Routes registered via
  `registerPluginRoute()` used to run no checks at all, so they were reachable
  without a token. They now go through the same IP whitelist, token check and
  (for non-GET methods) rate limit and body limit as built-in routes.
  Unregistered paths still return 404.

- **`iray_samples` is applied instead of ignored.** `/render` and
  `/render/batch` accepted `iray_samples` but never used it. It now sets Iray's
  Max Samples for that render only (the previous value is restored afterwards),
  and the job result reports `requested`, `applied`, `previous` and
  `restored`. Invalid values, or `iray_samples` with a viewport or Filament
  engine, return 400; a job whose render isn't actually Iray fails instead of
  rendering at the scene default.

### Removed

- **USD export routes and their dazpy methods**, until the daz-bridge-usd
  companion plugin is ready. `POST /export/usd` and `GET /export/usd/{id}` are
  no longer documented in `openapi.yaml` or declared in
  `companion_plugins.json`, and `export_usd_submit()` /
  `get_usd_export_status()` are gone from `DazClient` and `AsyncDazClient`.

- The `DS6_MACOS_ENABLED` repository variable gate on macOS DS6 release builds.

## [2.10.1] - 2026-11-12

### Added

- dazpy: `DazClient` and `AsyncDazClient` check the server version on their
  first request and emit `ServerVersionWarning` when the plugin's major.minor
  is older than dazpy's (e.g. a Studio 6.25 user on plugin v2.9.3 with a newer
  dazpy). Best-effort and non-blocking; opt out with `check_version=False`.
  New `DazClient.server_version` / `AsyncDazClient.get_server_version()`.

- dazpy: `DazClient` and `AsyncDazClient` now own registered-script
  registration and execution (`register_script`, `execute_registered`,
  `execute_registered_async_submit`), detailed script/render cancellation
  (`cancel_request_detail`), long-poll timeout policy, and generic server-error
  mapping through the new `ServerResponseError`. Status, health, metrics,
  request management, exports, and async SSE streams all use the same typed
  authentication, connection, timeout, busy, and server-response errors, so
  integrations can depend on dazpy instead of duplicating endpoint URLs, wire
  payloads, and error handling. Contributed by @abrady
  ([#38](https://github.com/bluemoonfoundry/daz-script-server/pull/38)).

### Changed

- dazpy: `status()`, `health()`, `metrics()`, `list_requests()`, the request
  status/result calls, and the USD export calls now raise
  `ServerResponseError` (a `DazError`) for any unhandled 4xx/5xx response.
  Previously only 401/403 raised and other error responses were returned as
  plain dicts. 404 on request status/result and USD export status still returns
  `{"status": "not_found"}`.

### Documentation

- README (also the PyPI project page): added "What's New" sections for
  v2.9.1 to v2.10.1, which were missing, so the newest release notes no longer
  stop at v2.9.0. Install instructions now point to PyPI instead of a pinned
  2.9.0 wheel.
- Documented `POST /geometry/frames` (added in 2.9.3) in the README and
  `openapi.yaml`. `openapi.yaml`'s `info.version` was stuck at 2.9.1.

### CI

- `scripts/check_version_consistency.py` checks that the version in
  `pyproject.toml` matches `dazpy/__init__.py`, `docs/conf.py`,
  `include/common_version.h`, `openapi.yaml`, the README badge and newest
  "What's New" section, and the newest CHANGELOG entry. It runs in CI, and
  tagged releases also check the tag against it before publishing to PyPI or
  creating the GitHub release. PyPI publishing uses `skip-existing`, so before
  this a tag without a matching bump appeared to succeed while PyPI kept the
  previous upload and README.

## [2.10.0] - 2026-11-12

**Daz Studio 6 builds now require Studio 6.26.** Studio 6.25 users: stay on
v2.9.3 and `pip install dazpy==2.9.3`. No HTTP API or dazpy API changes.

### Fixed

- Emit the SDK-provided version tag for Windows Studio 6 plugins when the
  SDK supports it. Rebuilding with SDK 6.26.2026.27900 or newer resolves the
  "it has no SDK version tag" loader rejection in Studio 6.26
  ([bluemoonfoundry/daz-script-server#45](https://github.com/bluemoonfoundry/daz-script-server/issues/45)).

### Changed

- **Daz Studio 6 builds now target Studio 6.26 only.** Studio 6.26 loads only
  plugins built against SDK 6.26.2026.27900, and Studio 6.25 rejects plugins
  built against newer SDKs, so no single DS6 binary can serve both. Release
  assets are renamed `dsp_DazScriptServer-ds6.26-*`. **Studio 6.25 users should
  stay on v2.9.3**, the last 6.25-compatible release, and pin the client with
  `pip install dazpy==2.9.3` (dazpy does not yet check the server version).
- CI fails DS6 builds whose plugin lacks a `DzPluginSDKVersionTag` matching the
  SDK it was compiled against (`scripts/check_sdk_tag.py`).
- macOS DS6 release builds are paused until the 6.26 macOS SDK is available
  (re-enable with the `DS6_MACOS_ENABLED` repository variable).

## [2.9.3] - 2026-10-21

### Structured async job observation

Async script submissions may name a per-job `reportFile`. The server truncates
it at submission, incrementally ingests its JSONL events while Daz's main thread
is occupied, and exposes one `observation` record through status and result:
structured progress, the most recent 100 log entries with truncation metadata,
and a deduplicated output manifest. Request lists carry a bounded observation
summary. Both `DazClient` and `AsyncDazClient` accept `report_file=` for inline
and file-backed async jobs. Live report ingestion is available on Studio 6;
Studio 4 parses the final report on the main thread after execution returns.

### `POST /geometry/frames` — binary deformed-vertex export

Returns the deformed figure mesh (optionally a vertex/surface subset) plus
world-space bone origins for a list of frames as one `application/octet-stream`
payload. Only the figure is re-evaluated per frame, not the whole scene; ~9ms
per frame on a dressed Genesis 8 figure vs. ~232ms/frame for the equivalent
DazScript loop, with bit-identical values.

### Fixed

- DS6 leaves `mgr[renderFinished(bool)]` undefined, so a chained `.connect()`
  threw before `doRender()` could run. The signal is now bound only if it
  exists; otherwise a completed `doRender()` is treated as success.
- Plugin-route responses were sent through the `const char*` overload of
  `set_content()`, which calls `strlen()` internally and silently truncated
  any response body at its first NUL byte. The body length is now passed
  explicitly.

## [2.9.2] - 2026-08-21

### dazpy script-call batching

`Batch` gains `add_operation()`/`add_prelude()` with configurable size
limits, plus `DazElement.snapshot()`/`set_properties()`,
`DazNode.set_transform()`, `DazSkeleton.set_state()`, a single-call
`zero_figure()` default path, and one-request async batch submission via
`execute_batch_async()`. Main-thread wait time is now exposed in
`GET /metrics`. See `docs/api/batch.rst` and `docs/quickstart.rst` for
usage and the whole-batch failure/no-rollback semantics.

### Fixed

`DazScene.find_skeleton()` now retries `Scene.getSkeletonList()` on a
transient miss instead of immediately raising `NodeNotFoundError` -- the
lookup has been observed to momentarily omit a skeleton that is actually
present, under load from a burst of other main-thread script calls.

## [2.9.1] - 2026-08-20

### Async script-file jobs

`POST /execute/async` now implements the `scriptFile` form already described
by the API schema. File-backed requests keep the path in the queue and call
`DzScript::loadFromFile()` when execution starts, preserving
`getScriptFileName()` and relative `include()` behavior instead of flattening
the file to inline source. `DazClient` and `AsyncDazClient` expose this as
`execute_file_async_submit()`; the existing status/result/list/cancel methods
manage the returned request id.

On Studio 6, the result-capturing `evaluate()` wrapper now forwards the
request's explicit filename; Studio otherwise treats the wrapper as anonymous
source and returns an empty `getScriptFileName()`. Script enqueue
handlers also submit directly from the HTTP worker into the mutex-protected
queue on Studio 6, so a new async request returns while Daz's main thread is
occupied and can be cancelled before it starts. Studio 4 retains main-thread
submission because its JSON fallback uses `QScriptEngine`. UI logging remains
queued to the main thread.

## [2.9.0] - 2026-08-16

### Added

- **dazpy.cinematics — CinematicStaticShot, OrbitCamera, FrameSubject,
  CinematicAnimatedShot** — domain-level camera-shot builders on top of
  `DazCamera`/`DazScene`. `apply_static_shot()` places/aims/configures a
  camera in one call (position, `look_at` target or explicit rotation,
  focal length, depth of field, aspect/pixel dimensions).
  `apply_orbit_camera()` sweeps a camera around a target across a frame
  range by baking a per-frame position/aim on every timeline frame
  (widening the scene's animation range as needed so `Scene.setFrame()`
  doesn't clamp past frame 30 on a fresh scene). `apply_frame_subject()`
  frames a subject at a named shot distance (`close_up` / `medium` /
  `full_body`). `apply_animated_shot()` (`CinematicAnimatedShot`) is the
  interpolated-keyframe counterpart to `OrbitCamera` — it writes real DAZ
  Studio keyframes at each `CameraKeyframe` waypoint
  (`set_position_at_frame()`/`set_rotation_at_frame()`) and lets DAZ Studio
  interpolate between them via its own animation curves, instead of a
  per-frame bake.
- **dazpy.lighting — ThreePointLightSetup, HDRIEnvironment** —
  `apply_three_point_light_setup()` creates and places a conventional
  key/fill/rim light rig around a target (`Vec3` or `DazNode`), via
  angle/distance spherical placement or explicit world-space positions per
  light. `apply_hdri_environment()` (`HDRIEnvironment`) applies image-based
  dome lighting — environment map, intensity, dome rotation,
  dome/scene/both mode, dome visibility, and IBL sampling resolution —
  validating the image path exists before any DazScript call (an invalid
  path passed to the underlying `setMap()` can hang or crash DAZ Studio via
  a blocking file-not-found dialog) and verifying a post-apply
  "Environment Intensity" readback so a silent no-op on an unexpected DAZ
  Studio build surfaces as a `RenderError` instead of failing invisibly.
- **dazpy.poses — apply_pose, reset_transforms, zero_figure** — `apply_pose()`
  applies a `DazPose` (or loads one from a JSON path first) to a skeleton in
  one call. `reset_transforms()` zeroes a node's local position/rotation and
  resets scale to 1.0. `zero_figure()` drives every bone rotation and morph
  on a skeleton to zero without touching the figure's root transform by
  default; an opt-in `include_props=True` also zeroes node-level numeric
  properties via `DazPose.apply_full()` for rigs that route transforms
  through built-in dials, at the cost of that root-transform guarantee.
- **dazpy.math3.AxisRemap** — a generic signed-axis-permutation converter
  for `Vec3`/`Quat`/`BoundingBox` between coordinate conventions (e.g. DAZ
  Studio's Y-up to Blender/glTF-style Z-up), with a ready-made
  `Y_UP_TO_Z_UP` preset. Reflective remaps (determinant `-1`) are supported
  for vectors/bounding boxes but correctly rejected for `apply_quat()`,
  since a reflection has no quaternion representation.
- **DazSkeleton.bone_rotations_quat()** — returns local-space quaternion
  rotations for every bone in one HTTP round-trip (`{bone: {x, y, z, w}}`),
  as an alternative to `bone_rotations()` for callers who will compose the
  result with another rotation (e.g. via `AxisRemap.apply_quat()`) — this
  avoids the per-bone Euler rotation-order ambiguity that
  `DazBone.rotation_order` would otherwise require tracking.
- **dazpy.DazCamera — aperture / bokeh controls** — `f_stop` (DOF blur
  intensity, backed by the "F/Stop" property), `aperture_blades` (bokeh
  blade count; `0` = circular, 3+ = polygonal), and
  `aperture_blade_rotation` (polygon rotation angle), completing the last
  item split off from #20. Property labels confirmed against a live DAZ
  Studio instance. (GH #25)
- **dazpy.materials — IrayMaterial, TextureMap, SurfaceProperty** —
  declarative Iray Uber Base material setup built on `DazMaterial`:
  `apply_iray_material()` sets base color, metallic, roughness, glossy
  reflectivity, cutout opacity, bump, and top coat weight, plus texture-slot
  assignment (`apply_texture_map()`, with file-existence validation before
  any DazScript call) and generic named-channel get/set
  (`get_surface_property()`/`set_surface_property()`) for channels not
  covered by the typed fields. (GH #31)
- **Frame-level progress streaming for animation renders** — the
  `GET /render/:id/progress` SSE stream now emits a progress event at each
  frame boundary during an animation render, instead of only start/terminal
  events. `buildAnimationRenderScript()` prints a `[DAZPY_FRAME] n/total`
  marker right before each frame's `doRender()` call;
  `DzScriptServerPane::onMessagePosted()` intercepts it (only while a render
  is actually running) and reports it via `RenderProgressBroker::
  notifyProgress()` as `percent = 100 * (frame-1) / total`. The DAZ SDK
  exposes no `renderProgress(int)` signal and Iray posts no parseable
  intra-frame progress text through the debug-message channel, so this
  print-marker is the only real progress source available — single-frame
  renders still only get the 0% start / terminal finish events. (GH #31)

### Async client — `dazpy.aio.AsyncDazClient`

New `dazpy.aio` module with `AsyncDazClient`, an `httpx.AsyncClient`-backed
mirror of `DazClient`'s full method surface (`execute`, `execute_file`,
async submit/status/result/list/cancel, render submit/batch/animation, USD
export, server-health endpoints) as `async def` methods, including
`asyncio`-native `retry_on_busy`/`max_wait` backoff and an async context
manager (`async with AsyncDazClient() as client:`) for connection-pool
lifecycle. Requires the optional `httpx` dependency (`pip install
dazpy[aio]`). Removes the need for async callers (FastAPI, FastMCP,
ComfyUI, Temporal) to wrap synchronous `DazClient` calls in
`asyncio.to_thread()`.

### `DazClient` connection pooling + `close()`

`DazClient` now uses a pooled `requests.Session` for connection reuse
instead of a fresh connection per call, and gained `close()` and context
manager support (`with DazClient() as client:`), mirroring
`AsyncDazClient`'s connection-lifecycle handling.

### Fix: `/scene/save-copy`'s clean-scene fast path had no busy coverage

Live testing plus code inspection (`daz-script-server-aaa`) found that
`/scene/save-copy` completely bypassed `SceneSaving` busy tracking when the
scene was already clean: that branch calls `QFile::copy()` directly and
never touches `DzScene::saveScene()`, so the `sceneSaveStarting`/`sceneSaved`
signals that drive busy detection never fired — any request landing during
that copy got no `503 STUDIO_BUSY` fast-fail at all. (A live SSE capture
confirmed the *dirty*-scene branch, which does call `saveScene()`, fires
these signals reliably — the gap was specific to the clean-scene shortcut.)
`SceneEventBroker::enterBusy()`/`exitBusy()` are now public, and
`handleSaveCopy()` brackets its entire body (both branches) with an RAII
`BusyScope` guard, giving explicit, signal-independent busy coverage for
this handler.

### Fix: render success reporting trusted `doRender()`'s undocumented return value

`doRender()`'s C++ signature is `bool doRender(...)`, but the DAZ SDK's own
docs have no "Returns:" section for it at all -- its return value is
unspecified. `dazpy.DazRenderSettings.render()` guessed at its meaning
(`err === 0 || err === true`) and was found, live, to report `success: true`
for a render the user cancelled mid-progress from the DAZ Studio UI. The
async render endpoints (`/render/submit`, `/render/animation`, backing
`DazClient.render_submit()`/`render_animation_submit()`) were worse --
`buildRenderScript()`/`buildAnimationRenderScript()` in
`src/DzScriptServerPane.cpp` didn't check the return value at all and
hardcoded `success: true` unconditionally.

Both now derive success from `DzRenderMgr.renderFinished(bool succeeded)`,
the SDK's explicit, named completion signal -- already trusted elsewhere in
this codebase (`SceneEventBroker.cpp`) as the "guaranteed exit path" that
fires correctly across error/cancel cases. The animation loop tracks
per-frame success and reports the AND of all frames.

### Fix: `render()` "clown render" when Iray Canvases are enabled (GH #32)

`DzIrayPropertyHolder.findCanvasDefinition(name, true)` implicitly
reassigns the `Active Canvas` enum property to whichever canvas was most
recently created/looked-up (confirmed against a live instance). Once any
non-Beauty canvas (Depth, MaterialID, ...) existed, `doRender()` would save
that canvas's pass as the primary output file instead of the true beauty
image -- producing a flat, per-material-region "clown render" in place of
the expected beauty render. Manual use via the Render Settings UI didn't
hit this because the UI's canvas list keeps `Active Canvas` on Beauty
unless a user deliberately changes it.

`DazRenderSettings.render()` now forces `Active Canvas` back to `Beauty`
(creating it if missing) immediately before `doRender()` whenever
`renderToCanvases` is on, guaranteeing the primary saved output always
matches the method's documented "render the scene" contract regardless of
what canvases were added or last touched.

### Fix: SDK6 (Qt6) nightly build failed on `QtCore/qregexp.h`

`QRegExp` was removed from Qt6 Core in favor of the separate `Qt5Compat`
module, which lives under a different include path
(`QtCore5Compat/qregexp.h`, not `QtCore/qregexp.h`) — breaking the nightly
SDK6 build with a missing-header error on all three Qt6 platforms (Windows,
macOS Intel, macOS Apple Silicon). The one `QRegExp` use (parsing
`[DAZPY_FRAME] n/total` progress markers) now uses `QRegularExpression`
when building against SDK6, guarded by the existing `DAZ_SDK_MAJOR_VERSION`
pattern; SDK4 keeps `QRegExp`, since it targets Qt 4.8, which predates
`QRegularExpression` entirely.

### Changed: example scripts moved to `daz-script-server-examples`

The example scripts formerly under this repo's `docs/examples/` now live in
their own repo,
[daz-script-server-examples](https://github.com/bluemoonfoundry/daz-script-server-examples),
kept up to date with the current `dazpy` API and organized by category with
per-example READMEs. `docs/examples/` now just points there.
`sprite_matrix` and `comfyui_enhance` are the exception — this repo's own
test suite imports them directly as unit-test fixtures, so they moved to
`tests/fixtures/rendering/` instead; the examples repo carries its own
documented, standalone copies of both for general use.

## [2.8.1] - 2026-07-24

### Truthful Iray/Viewport render-engine selector

`DazRenderSettings.render_engine_state()` reads `DzRenderOptions.renderType`
and the active renderer class/name as separate facts, returning a schema-1
record with a normalized `verified_iray` / `verified_non_iray` /
`unavailable` status and field-level live-readback provenance. A retained
`NVIDIA Iray` active-renderer name never overrides a Viewport/OpenGL
`renderType`.

`DazRenderSettings.set_render_engine("iray" | "viewport")` is an explicit
persistent setter that selects the registered `DzIrayRenderer` plus
`Software` for Iray, or `ScreenShot` for Viewport, applies the change, and
returns only after exact readback. Missing renderers, mutation/apply
faults, malformed replies, and readback disagreement raise `RenderError`;
unknown engine names raise `ValueError` before dispatch.

The `engine` field on `/render`, `/render/batch`, and `/render/animation`
also accepts `viewport` and uses the same fail-closed mutation/readback
rules.

## [2.8.0] - 2026-07-23

DAZ Studio's Qt main thread is single-threaded: if a user drives DAZ Studio
through its own UI (loading a scene, saving, clearing the scene, rendering)
at the same time the HTTP API is in use, requests that need the main thread
used to block indefinitely via `Qt::BlockingQueuedConnection`, with no
timeout and no signal to the caller.

`/execute`, `/scripts/:id/execute`, the async-enqueue endpoints, and the
render-submit endpoints (`/render`, `/render/batch`, `/render/animation`)
now check DAZ Studio's busy state first and fail fast with `503` and
`error_code: "STUDIO_BUSY"` (plus a `Retry-After` header) instead of
hanging. Busy state is tracked via `SceneEventBroker`'s existing `DzScene`
signal connections (scene load/save/clear, render — start/finish pairs).

`dazpy` gains a `DazBusyError` exception hierarchy — `StudioBusyError`
(503) and `ConcurrencyLimitError` (429) — each carrying `reason` and
`retry_after`. This also fixes a pre-existing bug where `429
CONCURRENT_LIMIT_EXCEEDED` responses were misreported as
`ScriptRuntimeError`. Opt-in `retry_on_busy`/`max_wait` keyword arguments
(capped linear backoff, off by default) are available on `execute`,
`execute_file`, `execute_async_submit`, `render_submit`,
`render_batch_submit`, and `render_animation_submit`.

Design: `docs/superpowers/specs/2026-07-22-studio-busy-handling-design.md`.
Plan: `docs/superpowers/plans/archive/2026-07-22-studio-busy-handling.md`.

## [2.7.2] - 2026-07-19

No functional changes to `dazpy`'s behavior. `2.7.1`'s version bump missed
three places still reading `2.7.0`: `dazpy.__version__` itself (already
baked into the published `2.7.1` wheel, which is why this needed a new
version rather than a doc-only fix), `openapi.yaml`'s `info.version` plus
two response examples, and the plugin's own `DZSRV_VERSION_STR`
(`common_version.h` — what `/status`/`/health` actually return at
runtime). All three now correctly say `2.7.2`.

## [2.7.1] - 2026-07-19

No functional changes. The `2.7.0` dazpy wheel was uploaded to PyPI before
a README fix landed (see `2.7.0` below), and PyPI has no way to update an
already-published version's metadata/description — the project page stayed
stuck showing pre-`2.7.0` text. Republished under a new version to fix the
displayed description; `2.7.1`'s dazpy source is identical to `2.7.0`'s.
Plugin binaries are rebuilt and retagged alongside it since this repo's
release pipeline ties both to one version number, but contain no code
changes either.

## [2.7.0] - 2026-07-19

### Added

- **`DazRenderSettings` Iray Canvas support** (`list_canvases()`,
  `add_canvas()`, `remove_canvas()`, `canvases_enabled`,
  `canvas_output_paths()`) — enumerate, create, and remove Iray Canvases
  (normal/depth/material-ID/etc. passes) and resolve their output file paths
  for a given render, closing GitHub issue #19's Canvas gap. Backed by
  `App.getRenderMgr().getRenderElementObjects()[1]`, confirmed against a live
  DAZ Studio instance — no server-side changes needed.
- **`DazScene.create_camera()` / `DazScene.create_light()`** — factory
  methods to create new camera and light nodes and add them to the scene,
  returning `DazCamera`/`DazLight` wrappers usable with the rest of the
  existing API (`set_position`, `aim_at`, `set_color`, etc). `create_light()`
  accepts `"spot"`, `"point"`, or `"distant"`.
- **`DazNode.delete()` / `DazNode.reparent()`** — remove a node from the
  scene entirely, or move it to a new parent in the hierarchy via the
  `removeNodeChild`/`addNodeChild` pattern, optionally preserving its
  world-space transform (`preserve_world_transform=True` by default).
- **`DazProperty.raw_value`** — read/write a property's own dial value,
  excluding any `DzERCLink` controller contributions. Use this instead of
  `.value` whenever a save/restore round trip needs to be exact (see Fixed,
  below, for why `.value` is unsafe for that).
- **`DazScene.overview()`** — one-call top-level scene snapshot (root
  figures, cameras, lights, open scene file, primary selection, node count).
- **`DazScene.node_hierarchy(root, max_depth=None)`** — one-call descendant
  tree rooted at a single named node (typically a figure), with a `type` on
  every entry and an optional recursion-depth limit. Complements the
  existing `node_tree()`, which always starts from every scene root.
- **`DazSceneState`** — full scene checkpoint: every skeleton's complete
  pose (via `DazPose`, so bone-level, not just the root transform) plus
  camera and light transforms/key properties, captured and restored via
  `raw_value` throughout so repeated capture/apply cycles are idempotent.
- **`DazCamera.lens_shift_x` / `.lens_shift_y`** — read/write properties
  backed by `DzCamera`'s "Lens Shift X/Y (mm)" controls, the same values the
  render engine uses — needed for depth-based effects (fog, DOF-driven line
  weight) to match the actual render.
- **`DazScene.export_fbx()` / `.export_obj()`** — synchronous export via DAZ
  Studio's native `DzFbxExporter`/`DzObjExporter`, unlike the async job
  pattern `export_usd_submit()` uses — there's no custom pipeline behind
  these to poll on. `RunSilent` is forced on to avoid the native exporter's
  modal options dialog hanging the HTTP handler's thread.
- **`DazViewport.draw_style()` / `.set_draw_style()`** — controls the
  viewport's preview quality (Wireframe .. NVIDIA Iray) via
  `getUserDrawStyle()`/`setUserDrawStyle()`, distinct from
  `DazRenderSettings.active_engine()` below. `set_draw_style()` reads the
  style back after setting it and raises `ValueError` if it didn't take,
  since `setUserDrawStyle()` silently no-ops on an unrecognized label.
- **`DazRenderSettings.active_engine()` / `.set_active_engine()`** — query
  and switch the Render Settings "Engine" dropdown. Correctly distinguishes
  `DzRenderOptions.renderType` (which governs "viewport"/
  "multi_pass_opengl") from `renderMgr.getActiveRenderer()` (which only
  applies in Software mode) — the two are easy to conflate since the UI
  presents them as one dropdown. `set_active_engine()` raises `RenderError`
  for a pluggable renderer name that isn't registered (e.g. the Filament
  plugin not installed).
- **`DazRenderSettings` Iray quality/samples control** —
  `max_samples`/`max_time_secs`/`quality` properties and
  `set_quality_preset()` (draft/preview/good/final), backed by the active
  Iray renderer's property holder since these aren't exposed on
  `DzRenderOptions`. Plus `DazClient.list_requests()`, wrapping the existing
  `GET /requests` endpoint to list all tracked async requests by status.
- **Per-frame animation render submission** — `POST /render/animation` and
  `DazClient.render_animation_submit()`, mirroring the existing
  single-render pattern as one trackable async request that loops a
  start/end frame range, writing each frame to `output_path` with its
  `{frame}` token substituted (zero-padded).
- **`DazNode.fit_to()` / `.unfit()` / `.fitted_items()`** — clothing/prop
  fit-to-figure control, matching what `vangard-daz-mcp`'s hand-rolled
  fit/unfit/list-fitted scripts previously did outside `dazpy`.
- **`DazProperty.get_keys()` / `.remove_key()` / `.clear_keys()`** —
  keyframe curve introspection and single-key removal on an animated
  property, without hand-rolled DazScript.
- **dForce simulation control** — a `DazDForce` modifier proxy
  (`freeze_simulation`/`freeze()`/`unfreeze()`, backed by
  `DzDForceModifier`'s "Freeze Simulation" property), wired into `DazNode`'s
  modifier discrimination plus a new `dforce_modifiers()` filter, and
  `DazScene.run_dforce_simulation()` / `.is_simulating()` /
  `.clear_dforce_simulation()` driven by `DzSimulationMgr`. Long-running
  simulations use the existing async execute-and-poll path.
- **General scene-change event stream client** — `DazClient.
  stream_scene_events()` plus `dazpy/_scene_events.py`
  (`SceneEvent`/`watch_scene_events()`/`wait_for_scene_event()`), mirroring
  the existing render-progress stream so callers can watch or block on
  node/light/camera/selection/scene/time/render events over the server's
  existing `GET /scene/events` SSE endpoint without hand-rolling SSE
  parsing.
- **`DazElement.numeric_properties()` / `.class_name`** —
  `numeric_properties()` returns `{label: value}` for every numeric property
  on an element in one round trip, instead of needing one round trip per
  property after `list_properties()`. `class_name` exposes the DazScript
  class name (e.g. `"DzFigure"`) for any element.

### Fixed

- **ERC-inflation fix in `DazPose` didn't cover bone rotation channels** —
  the earlier fix that switched morphs and node properties to
  `getRawValue()`/`setRawValue()` left bone `XRotControl`/`YRotControl`/
  `ZRotControl` channels on plain `getValue()`/`setValue()`. For rigs where
  one bone's rotation is ERC-driven from another (e.g. auto-follow
  bend/twist ratios common on Genesis figures), repeated capture/apply
  cycles kept inflating that bone's rotation the same way the earlier fix
  addressed for morphs/props. `capture()`/`apply()`/`apply_full()` now
  feature-detect raw value support on bone rotation controls too.
- **`DazViewport.capture()` left state unrestored if the viewport
  disappeared mid-wait** — the finish script's `if (!vp) return null;` guard
  ran before *any* of the overlay/selection/Tonemapper restore lines, so if
  the active viewport became unavailable (closed/changed) during the real
  wall-clock `convergence_wait` sleep between the prepare and finish scripts,
  restoration was skipped entirely -- a state the old atomic single-script
  capture could never leave the viewport in. Scene-level restoration
  (primary selection, Tonemapper/Environment node visibility) no longer
  depends on `vp` and always runs; only the viewport-specific properties and
  the capture itself are skipped (returning no image) if `vp` is gone.
- **`DazViewport.capture()` couldn't restore a bone selection** — the
  two-pass capture's primary-selection restore serialises only the selected
  node's name across the prepare/finish round trip and re-resolves it via
  `Scene.findNode()`, which resolves top-level scene nodes but not bones or
  other non-node selectable items (e.g. a bone selected via the Joint
  Editor), so the original selection was silently lost after `capture()`.
  Now also captures the owning skeleton's name for bone selections
  (`isBoneSelectingNode()`/`getSkeleton()`) and falls back to
  `skeleton.findBone(name)` when the direct `findNode()` lookup misses.
- **`DazPose.apply_full()` didn't zero absent node properties** — the
  node-property loop only called `setValue`/`setRawValue` `if (v !==
  undefined)`, with no else-zero branch, unlike the bones loop (explicit
  `else setValue(0)`) and morphs loop (`_v = v !== undefined ? v : 0`) right
  above it in the same function. This broke the documented contract that
  `apply_full()` drives every channel absent from the pose to zero, and also
  affected `DazSceneState.apply()`'s "clean baseline" restore, which relies
  on `apply_full()`. Now matches the bones/morphs pattern.
- **`DazSceneState.apply()` didn't isolate `apply_full()` errors per
  skeleton** — the per-skeleton try/except only wrapped
  `scene.find_skeleton()`; a following `pose.apply_full(skel)` failure
  (transient HTTP/DazScript error, stale skeleton reference) propagated
  uncaught and aborted restoration of all remaining skeletons, cameras, and
  lights, contradicting the docstring's promise that failures are reported
  in `errors` rather than raising. Now `apply_full()` is wrapped in its own
  try/except so a single skeleton's failure is recorded and the loop
  continues.
- **`build_hug_recipe()` swapped far-shoulder targets between actors** — with
  mismatched anchors (e.g. `a_anchor="r_hand"`, `b_anchor="l_hand"`),
  actor_a's hand target used the far shoulder derived from actor_b's anchor
  side instead of actor_a's own, producing an anatomically wrong or
  self-intersecting embrace. Invisible with the default `r_hand`/`r_hand`
  anchors (both sides happen to compute the same far shoulder), which is all
  the prior test covered. Now each actor's far shoulder is derived from its
  own anchor's side.
- **`DazRenderSettings.render()` / `.render_and_wait()` broke truthiness
  callers** — these switched from returning `bool` to a `RenderOutcome`
  dataclass with no `__bool__`, so existing code written against the old
  contract (`if rs.render():`, including downstream projects like
  `vangard-daz-mcp`) always evaluated truthy and silently treated failed
  renders as successful. `RenderOutcome.__bool__` now reflects `success`, so
  `if rs.render():` behaves the same as before; use `.success`/`.output_path`
  directly if you need the full outcome.
- **`DazViewport.capture(..., backdrop_color=...)` raised `ReferenceError`
  restoring the background** — the two-pass capture's finish script
  referenced the JS variable `prevBg`, but `prevBg` was only declared in the
  separate prepare-script `execute()` call (a different HTTP round trip with
  no shared JS scope), so restoring the background always threw. `prevBg` is
  now round-tripped through Python (returned from the prepare script as
  plain JSON, alongside `axesOn`/`selectionName`/etc.) and substituted
  directly into the finish script.

- **`DazPose.capture()` / `.apply()` / `.apply_full()` inflate ERC-driven
  properties on every round trip** — node-level properties captured via
  `getValue()` (e.g. a "Scale" dial fed by dozens of `DzERCLink`-linked
  morphs) return the post-ERC computed total, but `apply()`/`apply_full()`
  wrote that total back via `setValue()`, which sets the property's raw
  slot — so the ERC links add their contribution again on top. Each
  capture/apply cycle compounded the drift (observed inflating a custom
  character's Scale dial from 100% to 270% over a handful of cycles in
  `daz-mcp-server`'s test suite, via its use of `daz_save_pose`/
  `daz_load_pose`). Now uses `getRawValue()`/`setRawValue()` (see
  `DazProperty.raw_value` above) for props and morphs, which round-trip
  correctly regardless of ERC links.

- **`/render` camera selection** — the native render endpoint called
  `App.getViewportMgr()` when a `cameraName` was supplied, which is undefined
  in this DAZ Studio version and made every camera-targeted render fail
  immediately with a `TypeError`. Switched to `MainWindow.getViewportMgr()`,
  matching the pattern already used by `dazpy`'s own render/viewport helpers.
- **`/render` black output with `cameraName`** — after the above fix, renders
  submitted with an explicit camera completed without error but produced a
  black image, because the render camera actually read by `doRender()` comes
  from `opts.camera`, not the viewport's active camera. The endpoint only
  updated the viewport (`setActiveCamera`) and never set `opts.camera`, so
  the renderer used a stale/null camera. Now sets both, matching
  `dazpy/_render.py` and this repo's own camera-preset scripts. Affects both
  `/render` and `/render/batch` (they share `buildRenderScript()`).
- **`DazClient.status()` / `.health()` / `.metrics()` misreported auth
  failures** — these called the internal `_get()` helper directly without
  the 401/403 check `execute()`/`render_submit()`/etc. already had, so a 401
  with no response body surfaced as a raw JSON-decode error instead of
  `AuthenticationError`.
- **`ScriptError` dropped captured output on failure** — callers building
  diagnostics from a failed script (e.g. `daz-mcp-server`'s `daz_execute`)
  lost the `print()` output that led up to the error. `ScriptError`/
  `ScriptRuntimeError`/`ScriptSyntaxError` now accept and surface an
  optional `output` list via `.diagnostic`.
- **Dropped the unsupported `3delight` render engine option** — DAZ Studio
  no longer ships 3Delight; removed it from the engine allow-list and docs
  so a render request naming it fails fast with a clear error instead of
  silently mapping to a renderer that isn't there.

## [2.6.0] - 2026-06-27

### Added

- **DAZ Studio 6 (Qt6) plugin** — new build target (`--sdk-version 6`) linking
  against the DS6 SDK and the matching Qt6 devkit. At runtime the plugin resolves
  Qt6 symbols against DAZ Studio 6's own bundled DLLs; the devkit is only needed
  at link time. See `CLAUDE.md` for `aqtinstall`-based setup.
- **Multi-platform release artifacts** — DS4 and DS6 plugins for Windows,
  macOS Intel, and macOS Apple Silicon are now included in the standard release
  (previously nightly-only). Six artifacts per release:
  `DazScriptServer-ds{4,6}-{windows,macos-Intel,macos-AppleSilicon}.{dll,dylib}`.
- **`POST /scene/save-copy`** — save the current scene to a new path without
  changing the scene's internal filename pointer or dirty flag. Uses
  `QFile::copy()` for clean scenes (byte-identical file, zero state change) and
  a serialise-then-restore approach for dirty scenes. Response includes a
  `method` field (`"copy"`, `"serialize"`, or `"serialize+restore"`).
- **`DazScene.save_copy(path)`** — Python wrapper around the new endpoint.
  See `docs/examples/fundamentals/scene_save_copy.py` for `--compare` /
  `--dry-run` usage.
- **`DazViewport`** — new dazpy class for capturing the DAZ Studio viewport
  programmatically: `capture(path)`, `capture(path, backdrop_color=(R,G,B))`,
  `capture_sprite(path)` (alpha-matted via u2net), `get_size()`, `set_size(w,h)`,
  `is_available()`.
- **`examples/capture_viewport.py`** — CLI for all three capture modes
  (`raw` / `clean` / `sprite`) with `--mode`, `--output`, `--backdrop`,
  `--no-alpha-matting`, `--daz-url`, and `--dry-run` flags.
- **ComfyUI enhancement pipeline** (`examples/comfyui_enhance/`) — end-to-end
  DAZ Studio → ComfyUI img2img pipeline: captures the viewport, uploads to
  ComfyUI, queues an SDXL img2img workflow, streams progress, and saves the
  enhanced result. Includes `--checkpoint`, `--dry-run`, and `--no-watch` flags.
- **Body measurements — 19 new measurements** in
  `docs/examples/body_measurements.py` for G8, G8.1, and G9 figures:
  - *9 vertical lengths:* total height, inseam, torso length, arm length,
    thigh, shin, forearm, upper arm, head height.
  - *10 circumferences:* neck, chest, underbust, waist, high hip, hip, thigh,
    knee, calf, ankle.
  - *2 breadths:* shoulder width, across-back and across-chest.
  - Pass `--figure-type G9F` (or `G8F`, `G9M`, etc.) to force calibration when
    the scene label lacks a gender keyword.
- **Jupyter notebook** (`notebooks/dazpy_intro.ipynb`) — interactive dazpy
  exploration against a live DAZ Studio instance. Launch with `./notebook.sh`
  (macOS/Linux) or `.\notebook.ps1` (Windows). Sections: Quick Connect → Scene
  Info → Move/Rotate Nodes → Render → API Browser → Jupyter Introspection →
  ipywidgets Bone Rotator → Morph/Property Explorer → Scene Tree Pretty-Printer.
- **PyPI publishing** — `dazpy` is now published to PyPI automatically on each
  tagged release via OIDC (no stored API keys).

### Fixed

- Fixed hang on server stop: listener thread is now joined before the
  `httplib::Server` object is destroyed, preventing a crash/deadlock when
  toggling the server off while requests are in flight.
- Fixed body measurement bone name mismatches for G8.1 waist/underbust anchors,
  G9 neck circumference anchor, and G9 shoulder-width bones.
- Fixed 3D sleeve length calculation (was using a 2D projection, underestimating
  sleeve length on posed figures).
- Fixed high-bust anchor placed above the bust peak rather than at the shoulder
  on some G9 figures.

## [2.5.0] - 2026-06-11

### Added

- **Interaction posing (dazpy):** places two figures together (seated,
  touching, kissing, combat stances). `build_sit_recipe`, `build_touch_recipe`,
  `build_kiss_recipe` and `build_fight_recipe` take two figure labels and
  return a JSON-serialisable `InteractionRecipe`, applied with
  `DazScene.apply_interaction_recipe()`.
- **IK limb alignment (dazpy):** `align_hand_target()` / `align_foot_target()`
  move a hand or foot to a world-space target with an iterative Jacobian
  solver and report `converged` and `final_error`.
- **Bulk scene snapshot (dazpy):** `DazScene.scene_snapshot()` returns every
  skeleton's bone world positions in one HTTP call;
  `build_rig_profiles_from_snapshot()` builds rig data from it.

### Fixed

- Body measurements: torso loop selection is centroid-weighted, so arm
  cross-sections no longer inflate A-pose chest measurements (~70 cm
  overestimate). The fallback for unlabelled figures rejects outlier slices,
  and `--figure-type G9F` (or `G9M`, `G8F`, ...) forces a calibration entry.

## [2.4.0] - 2026-05-25

### Added

- **`POST /render`** — submit a DAZ Studio render job and receive a `request_id`
  for async tracking. Accepts `width`, `height`, `output_path`, and optional
  per-figure morph overrides (`figure_morphs`).
- **`GET /render/:id/progress`** — Server-Sent Events stream that delivers
  real-time render progress for a job: `stage`, `progress` (0–1), `elapsed_ms`,
  and `output_path` on completion.
- **`POST /render/batch`** — submit multiple render variants in a single request.
  Each variant can override morphs and output path; renders execute sequentially
  on the DAZ Studio main thread.
- **Plugin route registration interface** — companion plugins can register their
  own HTTP routes into the running server via a `DzScriptServerPane` pointer
  published on `qApp`. Supports path parameters (e.g. `/export/:id/status`).
- **`POST /render/:id/cancel`** — cancel a queued or running render job by its
  `request_id`. Returns 400 if the ID belongs to a non-render request, so callers
  get a clear error rather than silently cancelling the wrong job.
- **`dazpy` render API** — `render()`, `render_variants()`, `RenderVariant`, and
  `FigureMorphs` — high-level Python wrappers around the new render endpoints with
  SSE progress streaming and result polling.
- **`RenderResult.request_id`** — the `request_id` is now populated on the result
  returned by `render(..., wait=False)`, enabling cancellation via
  `client.cancel_render(result.request_id)`.
- **`DazClient.cancel_render(request_id)`** — cancel a render job by ID.
- **`DazScene.find_camera_by_label(label)`** and
  **`DazScene.find_light_by_label(label)`** — look up a camera or light by its
  Scene-panel label. `find_camera_by_label` returns the same label string accepted
  by the `camera` parameter of `render()`.
- **`DazScene.undo_last()`** and **`DazScene.redo_last()`** — step the DAZ Studio
  undo stack programmatically (equivalent to Ctrl+Z / Ctrl+Y). Distinct from the
  existing `scene.undo()` context manager, which groups changes into a single step.
- **`docs/examples/vn_render_workflow.py`** — four visual-novel render patterns
  (basic, batch morphs, interleaved scene setup, multi-figure) with full inline
  documentation.
- **`docs/examples/README.md`** — index and usage guide for all example scripts.

### Fixed

- CRT heap mismatch crash when the catch-all route dispatcher forwarded to a
  companion plugin compiled against a different MSVC runtime (`msvcr100` vs
  `ucrtbase`). Route data now flows through `QByteArray`/`QMap<QString,QString>`
  instead of `std::string`.
- Companion plugin routes were silently dropped when the route was registered
  after the server had already started listening.
- Data race in the catch-all dispatcher under concurrent requests.
- Increased job-completion poll timeout to 300 s for long-running export jobs.

## [2.3.0] - 2026-05-21

### Added

- **`GET /scene/events`** — Server-Sent Events stream that delivers real-time
  DAZ Studio scene-change notifications to connected clients.  Supported event
  categories: `node`, `skeleton`, `light`, `camera`, `selection`, `scene`,
  `time`, `render`.  Use the optional `?filter=` query parameter to subscribe
  to a subset of categories.
- **`SceneEventBroker`** — internal Qt class that connects to all `DzScene`
  signals and dispatches JSON-serialized events to per-client queues.
  High-frequency signals (`timeChanging`, `nodeSelectionListChanged`) are
  debounced (150 ms / 50 ms) to prevent flooding during playback or
  multi-select operations.
- **Keepalive comments** — a `:keepalive` SSE comment is sent every 3 seconds
  of idle time so clients can reliably detect disconnects.

## [2.2.0] - 2026-05-20

### Added

- **`dazpy._pose` — `DazPose`** — snapshot and restore full skeleton poses in
  one call.  Supports named save slots, linear interpolation between poses, and
  local/world-space round-tripping.
- **`dazpy._animation` — `DazAnimation`** — read and write keyframe animation
  data.  Covers per-bone rotation/translation tracks, timeline range queries,
  frame stepping, and baking sampled poses to keyframes.
- **`dazpy.math3` — `Vec3`, `Quat`, `BoundingBox`** — lightweight value types
  for 3-D math returned by the SDK (bone positions, bounding volumes, rotations).
- **`DazGeometry.vertex_positions_posed()`** and
  **`DazGeometry.vertex_positions_posed_all()`** — fetch world-space deformed
  vertex positions from the object's cached geometry pipeline (skinning + morphs
  already applied).
- **`docs/examples/scene_to_usd.py`** — export a live DAZ Studio scene to
  Pixar USD.  Captures fully posed mesh vertices, cameras, lights, PBR materials,
  and strand hair as `UsdGeom.BasisCurves`.  Optional `--morphs` flag writes
  blend shapes as `UsdSkel` targets.
- **`docs/examples/bvh_import.py`** — parse a BVH motion-capture file and apply
  each frame to a DAZ skeleton, with automatic bone-name mapping.
- **`docs/examples/bvh_discover.py`** — inspect a loaded DAZ figure and print
  its bone hierarchy to help build BVH-to-DAZ bone maps.
- **`docs/examples/bvh_bone_maps.py`** — canonical BVH ↔ DAZ bone-name tables
  for Genesis 8 / Genesis 9; importable by other scripts.
- **`docs/examples/animation_mixing.py`** — blend two stored poses at a
  configurable weight and apply the result to a live figure.
- **`docs/examples/batch_operations.py`** — run a sequence of scene mutations
  (morph dials, material swaps, camera moves) as a single batched HTTP request.
- **`docs/examples/geometry_analysis.py`** — query mesh vertex count, bounding
  box, and posed vertex positions for a named figure.
- **`docs/examples/keyframe_baking.py`** — sample a figure's pose at every frame
  and write explicit rotation keyframes, replacing any procedural animation.
- **API docs** — new Sphinx pages for `DazPose`, `DazAnimation`, `Vec3`, `Quat`,
  and `BoundingBox`; updated `docs/api/index.rst` toctree.
- **Test suite** — `tests_dazpy.py` (unit) and `tests_dazpy_integration.py`
  (integration, requires a live DAZ Studio instance).
- **`__main__` guards and `--help`** — every script in `docs/examples/` now has
  an `if __name__ == "__main__":` guard and an argparse `--help` entry, making
  the examples safe to import as modules and self-documenting at the command line.

---

## [2.1.0] - 2026-05-15

### Added

- **`webcam_expression_mirror.py`** — live webcam expression mirroring example.
  Streams MediaPipe face landmarks to a Genesis 9 figure's FACS morph controls
  at up to 10 fps.  Features EMA smoothing, a live AU bar chart overlay,
  headless (`--no-preview`) mode, and automatic morph reset on exit.
- **`include/JsonStd.h`** — header-only `JsonStd` namespace consolidating all
  `std::string` JSON helpers (`escape`, `variantToJson`, `msecToIso`,
  `currentTime`, `qstrToStd`).  Eliminates five copies of identical helper
  functions spread across `AsyncRequestManager`, `DzScriptServerPane`,
  `RequestHandlers`, `IPWhitelistService`, and `RequestValidator`.

### Fixed

- **`dazpy.__version__`** was hardcoded to `"0.1.0"` regardless of the
  installed package version.  Now correctly returns `"2.1.0"`.

---

## [2.0.0] - 2026-05-14

### Summary

v2.0 is a complete internal rewrite of the plugin. The external HTTP API is
fully backward-compatible with v1.x; only the plugin internals were overhauled.

### Architecture

- **Extracted `AuthenticationService`** — token load, validation, and
  regeneration moved out of the main pane class
- **Extracted `RateLimiterService`** — per-IP sliding-window rate limiting as
  a standalone, thread-safe component
- **Extracted `IPWhitelistService`** — exact-match IP filtering with
  mutex-protected state
- **Extracted `MetricsCollector`** — uptime, counters, and success rate in one
  place
- **`AsyncRequestManager` subsystem** — dedicated class for the full async
  request lifecycle (queue, status, result, cancellation, TTL cleanup)
- **Request handler architecture** — `RequestContext`, `RequestValidator`, and
  `RequestProcessor` replace the monolithic dispatch code in `DzScriptServerPane`
- **Settings management** — `ServerSettings` / `ServerConfig` centralise all
  defaults, ranges, and QSettings keys; eliminates magic numbers throughout

### Fixed

- **Active-request race condition** — `m_nActiveRequests` is now atomically
  incremented/decremented under `QMutex`; concurrent HTTP threads could
  previously bypass the concurrency limit
- **DzScript memory safety** — `DzScript` objects are now destroyed on the
  main Qt thread via `Qt::BlockingQueuedConnection`; previously raw
  `delete` could be called from HTTP threads, violating Qt object-tree rules
- **`killRender()` threading** — cancel signal now routes through the main
  thread instead of being called directly from an HTTP thread
- **Signal/slot leak on error paths** — `onMessagePosted` connections are
  always disconnected even when early-return paths fire

### Testing

- 72-test Python integration suite (`tests.py`)
- Performance benchmark suite (`test-performance.py`) with `--quick` mode
  for CI
- Windows/macOS cross-compilation verified in CI

---

## [1.3.0] - 2026-02-10

### Added

- **Async execution** — `POST /execute/async`, `POST /scripts/:id/async`,
  `GET /requests/:id/status`, `GET /requests/:id/result`, `DELETE /requests/:id`,
  `GET /requests`
- Long-poll support via `GET /requests/:id/result?wait=true`
- Automatic TTL cleanup: completed/failed/cancelled requests purged after 1 hour

---

## [1.2.0] - 2025-11-20

### Added

- **IP Whitelist** — exact-match per-IP access control (HTTP 403 on block)
- **Per-IP rate limiting** — sliding window algorithm; configurable max
  requests and time window (HTTP 429 on violation)
- **Script Registry** — `POST /scripts/register`, `GET /scripts`,
  `POST /scripts/:id/execute`, `DELETE /scripts/:id`; in-memory, session-scoped
- Active request counter in UI ("Active Requests: X / Y")
- Auto-start option: start server when pane opens
- Configurable concurrent request limit, body size limit, script length limit
- All settings persisted via QSettings

### Changed

- Improved error messages with actionable guidance
- JavaScript/Node.js and PowerShell client examples added

---

## [1.1.0] - 2025-09-05

### Added

- **`GET /metrics`** — total requests, success/failure counts, success rate,
  uptime; counters persist across restarts via QSettings
- **`GET /health`** — structured health check for load balancers and uptime
  monitors
- Request IDs (8-character UUID) included in every response and log entry

---

## [1.0.0] - 2025-06-01

### Added

- Initial release
- `POST /execute` — inline script (`script`) and file-based (`scriptFile`)
  execution with optional `args`
- `GET /status` — liveness check
- Token-based authentication (`X-API-Token` / `Authorization: Bearer`)
- Token auto-generated via OS crypto APIs; stored at
  `~/.daz3d/dazscriptserver_token.txt` with `chmod 600` on Unix/macOS
- Configurable host, port, and execution timeout
- Output capture (`print()` → `output[]` array)
- Request log with timestamps, IP, status, duration, and request ID
- Windows (`CryptoAPI`) and macOS/Linux (`/dev/urandom`) secure RNG
- `JsonBuilder` — type-safe JSON construction with auto-escaping
