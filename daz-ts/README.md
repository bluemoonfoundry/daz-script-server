# daz-ts

TypeScript SDK for [DazScriptServer](../README.md), the HTTP server plugin
that embeds an HTTP API inside DAZ Studio for remotely executing DazScript
code. `daz-ts` is the Node.js/TypeScript counterpart to
[`dazpy`](../dazpy), the mature Python SDK — same wire protocol, same
server, a single `DazClient` class (no sync/async split; `async`/`await`
covers both). It covers the client core (`execute`, async jobs, batching,
render submission, SSE streams), scene-graph proxies, rendering,
capture/restore and domain helpers, shots and the shot library, and
multi-figure interaction posing with IK. The phase sections below describe
each layer.

## Server API support

Both SDKs call every one of the server's documented operations (CI's
`openapi-parity` job reports it: `python scripts/check_openapi_parity.py
--sdk-report -`). Calls whose path a helper builds are declared with a
`sdk-route: METHOD /path` comment so they count.

| Area | daz-ts | Notes |
|---|---|---|
| Sync / async execute, status, result, cancel | yes | `idempotencyKey` / `correlationId` on async submits |
| Render submit / batch / animation, progress SSE | yes | same identity options |
| Registered scripts (`registerScript`, `listScripts`, `deleteScript`, `executeRegistered`, `executeRegisteredAsyncSubmit`) | yes | session-only registry; names 1-64 of `A-Za-z0-9_-`, checked client-side |
| Modal dialogs (`dialog`, `respondToDialog`, rules) | yes | 423 raises `ModalBlockedError`; 409s raise `ServerResponseError` |
| Artifacts, capabilities, scene events, geometry frames | yes | |

`executeRegistered` is not retry-safe (it reruns the script); use
`executeRegisteredAsyncSubmit` with an `idempotencyKey` when a retry may
happen. `respondToDialog` is not retry-safe either: pass `title`.

## Install

```bash
npm install @bluemoonfoundry/daz-ts
```

For offline installs, each `daz-ts-v*` [GitHub release](https://github.com/bluemoonfoundry/daz-script-server/releases)
also carries the `bluemoonfoundry-daz-ts-*.tgz` tarball:

```bash
npm install ./bluemoonfoundry-daz-ts-0.4.1.tgz
```

Requires Node.js >= 18 (for built-in `fetch`/`AbortController`).

## Auth

Same convention as `dazpy`: requests carry an `X-API-Token` header. By
default, `DazClient` auto-loads the token from
`~/.daz3d/dazscriptserver_token.txt` (the file DazScriptServer writes on
first run). You can also pass a token explicitly, or pass `token: ""` to
disable authentication (only if the server has auth disabled too):

```ts
import { DazClient } from "@bluemoonfoundry/daz-ts";

const client = new DazClient(); // auto-loads token from ~/.daz3d/...
const explicit = new DazClient({ token: "your-token-here" });
const noAuth = new DazClient({ token: "" });
```

`DazClientOptions` also accepts `host` (default `"127.0.0.1"`), `port`
(default `18811`), and `timeoutMs` (default `30000`).

## Usage

### `DazClient.execute()`

Run a DazScript string synchronously and get back its result, captured
console output, and timing:

```ts
import { DazClient } from "@bluemoonfoundry/daz-ts";

const client = new DazClient();

const result = await client.execute("2 + 2;");
console.log(result.value); // 4
console.log(result.output); // string[] of captured log lines
console.log(result.durationMs);
```

Pass a JSON-serializable `args` value as the script's `getArguments()[0]`:

```ts
await client.execute("var n = getArguments()[0].count; n * 2;", { count: 21 });
```

Script errors and busy/authentication failures throw typed exceptions
(`ScriptSyntaxError`, `ScriptRuntimeError`, `StudioBusyError`,
`ConcurrencyLimitError`, `AuthenticationError`, `ConnectionError`,
`DazTimeoutError`, ...) — see `src/exceptions.ts` for the full hierarchy.
Any method that accepts a trailing `{ retryOnBusy, maxWait }` option
(`RetryOptions`) will transparently retry with linear backoff on
`StudioBusyError`/`ConcurrencyLimitError` instead of throwing immediately:

```ts
await client.execute("doSomethingSlow();", undefined, { retryOnBusy: true, maxWait: 30 });
```

### `Batch`

Collect multiple operations and run them as a single HTTP round-trip
(one script, one `/execute` call). Execution is **serial**, with **no
parallelism** and **no transactionality** — a failing operation fails the
whole call, and earlier mutations already applied to the live scene are
**not** rolled back:

```ts
import { Batch, DazClient } from "@bluemoonfoundry/daz-ts";

const client = new DazClient();
const batch = new Batch(client); // options: { maxOperations, maxScriptLength }

const nameFuture = batch.addOperation(["var n = Scene.findNode('Genesis9');"], "n.getLabel()");
const posFuture = batch.addOperation(
  ["var n = Scene.findNode('Genesis9');", "var p = n.getWSPos();"],
  "[p.x, p.y, p.z]",
);

await batch.execute(); // one HTTP call resolves every future

console.log(nameFuture.value, posFuture.value);
```

`addPrelude(preludeKey, lines)` registers a shared setup block emitted once
per unique key, useful when several operations depend on the same lookup.
`DazClient.executeBatchAsync(operations, args?)` submits the same
single-script batch shape to the async endpoint (`/execute/async`) for
long-running batches — poll it like any other async request.

### `executeLong()`

Run a potentially long-running script via the async endpoint, with polling
handled for you:

```ts
import { executeLong } from "@bluemoonfoundry/daz-ts";

const result = await executeLong(client, "renderEverything();", undefined, {
  timeoutMs: 300_000, // default 120000
  pollIntervalMs: 500, // default 500
});
```

It submits the script with `executeAsyncSubmit`, then long-polls
`/requests/{id}/result` until the script completes, fails, is cancelled, or
`timeoutMs` elapses (throwing `AsyncExecutionError` or `DazTimeoutError`
respectively).

A running script can't be interrupted, so cancelling it only moves it to
`cancel_requested`; `executeLong` keeps waiting, and resolves with the result
if the job ends `completed_after_cancel_request`. A job running past the
server's Stuck Job Timeout becomes `stale`, which ends the wait with
`AsyncExecutionError` (the script may still finish later, as
`completed_after_stale`). The `RequestStatus` type and
`FINAL_REQUEST_STATUSES` list every status, and
`client.cancelRequestDetail(id)` returns the server's cancel response
(`status` is `cancelled`, `cancel_requested` or `stale`).

### `DazClient.checkServerVersion()`

daz-ts needs DazScriptServer plugin 2.11 or newer (`MIN_SERVER_VERSION`).
Unlike dazpy, it never checks the plugin version on its own. Call
`checkServerVersion()` once after connecting if you want to warn about an
old plugin:

```ts
const check = await client.checkServerVersion(); // GET /status
if (check.compatible === false) console.warn(check.message);
```

`compatible` is `null` when the plugin reports no parseable version.
`evaluateServerVersion(url, statusBody)` and `parseVersion()` are exported
for callers that fetch `/status` themselves.

### `DazClient.capabilities()`

Ask the server what it supports instead of hard-coding versions (requires a
DazScriptServer with `GET /capabilities`; older servers throw `DazError` on
404):

```ts
const caps = await client.capabilities();
if (caps.render_engines.selectable.includes("iray")) {
  await client.renderSubmit("C:\\out.png", { engine: "iray" });
}
caps.limits.max_batch_variants; // current server limit
caps.compatibility_hash;        // changes only when routes/features change
```

`render_engines.source` is `"snapshot"` when Studio was busy and the server
answered from its last cached document.

### Artifacts: downloading job outputs

Fetch the files a job declared without sharing DAZ Studio's filesystem
(requires a DazScriptServer with `GET /artifacts`). A job's artifacts are its
`reportFile` outputs plus the image(s) a render wrote:

```ts
const sub = await client.renderSubmit("C:/renders/shot.png", { engine: "iray" });
const request_id = sub.request_id as string;
await client.getRequestResult(request_id, true, 600);

const list = await client.listArtifacts(request_id);   // size, content_type, available
const png = await client.downloadArtifact(request_id, 0);               // Buffer
await client.downloadArtifact(request_id, 0, "./shot.png");             // stream to file
const head = await client.downloadArtifact(request_id, 0, { range: [0, 1023] });
await client.downloadArtifacts(request_id, "./out");                    // all available
```

Rejections throw `ArtifactError` with `statusCode` and `errorCode`
(`ARTIFACT_NOT_FOUND` 404, `ARTIFACT_UNAVAILABLE` 410, `REQUEST_NOT_FOUND`
404, or 416 for a range outside the file).

## What else is here

- `math3.ts` — dependency-free `Vec3`, `Quat`, `BoundingBox`, `AxisRemap`
  math utilities (no HTTP coupling).
  `Quat.fromDz()` / `toDz()` and `fromDzEuler()` / `toDzEuler()` convert
  Studio's `DzQuat` (the conjugate of the math3 quaternion for the same
  rotation) and its rotation-order strings (the reverse of math3's `order`).
- `ScriptBuilder` — the injection-safety helpers (`escapeString`, `iife`,
  `serializeArg`) used internally to build generated DazScript source; every
  injected string goes through `JSON.stringify`.
- Render submission methods (`renderSubmit`, `renderBatchSubmit`,
  `renderAnimationSubmit`, ...) and SSE streaming helpers
  (`streamRenderProgress`, `streamSceneEvents`, `parseSseStream`) on
  `DazClient` — see `src/client.ts` for full signatures. The stream methods
  take `{ timeoutMs, signal }`: `timeoutMs` caps the stream's whole lifetime
  (reads throw `DazTimeoutError` when it elapses) and `signal` lets you
  cancel it. They throw `ConnectionError`/`AuthenticationError` rather than
  returning `null`; `null` means the server answered with another status
  (e.g. 404).

The client's `timeoutMs` covers the whole request, including reading the
response body. Long-polls (`getRequestResult(id, true, waitTimeout)`) get
`waitTimeout` plus 10 seconds instead, and artifact downloads are streamed,
so only their time to first byte is bounded.

## Phase 2: Scene Graph Proxies

Phase 2 adds a scene-graph proxy layer on top of the Phase 1 client core —
typed, promise-based wrappers around DAZ Studio's `DzNode`/`DzElement`
object model, ported from `dazpy`'s equivalent classes. Every property
getter/setter is an async method pair (`foo()`/`setFoo()`) rather than a TS
accessor, since accessors can't be `async`.

- `DazElement` — base proxy for any `DzElement`-derived object (locator
  resolution and property get/set by label).
- `DazProperty` — a single node/material property (`value()`, `setValue()`,
  keyframe helpers, and the `rawValue`/`setDoubleValue`/`getNumKeys` gotchas
  ported from dazpy).
- `DazNode`, `NodeIdentifier` — the general scene-node proxy (transforms,
  visibility, selection, parenting, `findProperty()`) and the `{value, kind}`
  shape used to resolve nodes by name or label.
- `DazScene` — the primary entry point: node/camera/light/skeleton
  factories, selection, bulk scene snapshots (`overview()`,
  `sceneSnapshot()`, `allNodeTransforms()`, `nodeTree()`,
  `nodeHierarchy()`), scene I/O (`load()`, `save()`, `exportFbx()`,
  `exportObj()`), playback/frame range, dForce simulation,
  `undo()`/`UndoGroup` integration, and the global undo stack
  (`undoStatus()`, `undoLast(steps)` / `redoLast(steps)` returning the
  captions stepped over).
- `DazSkeleton` — figure proxy: bones, pose/morph values, bone-rotation
  bake, IK-free pose evaluation.
- `DazBone` — a single skeleton bone (rotation, local/world position).
- `DazCamera` — camera-specific node proxy (focal length, FOV, DOF).
- `DazLight` — light-specific node proxy (intensity, color, shadow
  settings).
- `DazMaterial` — a single surface's material properties.
- `DazModifier`, `DazMorph`, `DazDForce` — modifier-stack proxies: general
  modifiers, ERC morphs, and dForce simulation modifiers.
- `DazGeometry` — a node's resolved mesh geometry (vertex positions,
  bounding box, posed vs. unposed).
- `DazViewport` — the active 3D viewport (draw style, size, `capture()`).
- `DazTimeline` — the global timeline (current frame, frame range,
  play/pause).
- `UndoGroup`, `withUndo` — group a series of changes into a single undo
  step; `withUndo(client, label, fn)` is the TS equivalent of dazpy's
  `with scene.undo(label): ...` context manager (TS has no `with`
  statement).

`capture_sprite()` (dazpy's `rembg`-based background removal) is out of
scope. dazpy's `DazSkeleton.hand_to_target`/`foot_to_target` are standalone
functions in daz-ts — `alignHandTarget(skeleton, point)` /
`alignFootTarget(skeleton, point)` from the Phase 5 IK solver
(`interactionSolve.ts`); see Phase 5 below for `DazScene.applyInteractionRecipe`.

See `test/integration/proxies.integration.test.ts` for a live-server
integration suite covering these classes (gated on `DAZ_SERVER_URL`, same
pattern as Phase 1's `client.integration.test.ts`; run with
`DAZ_SERVER_URL=http://127.0.0.1:18811 npm run test:integration`).

See `docs/superpowers/specs/2026-09-06-daz-ts-design.md` (in the repo root)
for the full design spec and phased roadmap.

## Phase 3: Rendering

Phase 3 adds live Render Settings control and high-level render helpers on
top of Phase 1's raw job-queue client methods, ported from `dazpy`'s
`_render.py` and `_render_api(_aio).py`.

- `DazRenderSettings` — talks directly to DAZ Studio's render manager
  (`App.getRenderMgr()`) via `DazClient.execute()`: engine selection
  (`activeEngine()`/`setActiveEngine()`, plus the stricter
  `renderEngineState()`/`setRenderEngine()` pair that requires an exact live
  readback before reporting success), resolution, output path, gamma,
  double-sided rendering, Iray quality (`maxSamples`, `maxTimeSecs`,
  `quality`, `setQualityPreset()`), Iray Canvases (`listCanvases()`,
  `addCanvas()`, `removeCanvas()`, `canvasOutputPaths()`), and `render()` /
  `renderAndWait()`, which drive `DzRenderMgr.doRender()` synchronously and
  resolve from its `renderFinished(bool)` signal rather than trusting
  `doRender()`'s own (undocumented, unreliable-on-cancel) return value.
- `Canvas`, `RenderOutcome` — plain result types for the above. Unlike
  dazpy's `RenderOutcome` (which overrides `__bool__`), TS callers must
  check `.success` explicitly.
- `render()`, `renderVariants()` (in `renderApi.ts`) — high-level helpers
  over the HTTP `/render` and `/render/batch` job-queue endpoints already on
  `DazClient` (`renderSubmit`, `renderBatchSubmit`, `streamRenderProgress`).
  Both wait for completion via the SSE progress stream
  (`GET /render/{id}/progress`), falling back to long-poll on
  `/requests/{id}/result` if the stream is unavailable or ends without a
  `complete`/`error` event. `renderVariants()` submits every variant in one
  batch request, then awaits each in order, recording a failed variant's
  error without aborting the rest.
  The `onProgress` callback receives each `progress` event as a
  `RenderProgress`: `request_id` and `percent`, plus optional `phase`,
  `iteration`, `elapsed_s` and `converged_percent` while a single-frame Iray
  render runs (Studio 4.24 and 6.26; omitted when Daz's progress dialog or
  log can't be read), and `frame` / `total_frames` for animations.

`DazRenderSettings`'s environment-map/property methods
(`getEnvironmentProperty`, `setEnvironmentProperty`,
`setEnvironmentPropertyFromString`, `setEnvironmentMap`) are exposed
primarily for the Phase 4 `lighting.ts` domain helper, mirroring dazpy's
`lighting.py` usage of `_render.py`'s equivalent internal methods.

## Phase 4: Capture/Restore and Domain Helpers

Phase 4 ports dazpy's checkpoint/restore primitives and its higher-level
domain-helper modules, which apply typed configuration objects to the Phase
2/3 proxies rather than wrapping them in new classes ("typed data +
`apply()` function", matching dazpy's own module-function style for these).

- `DazPose` (`pose.ts`, from `_pose.py`) — a figure's complete pose
  (sparse bone rotations, morphs, node properties), captured/applied via
  each channel's *raw* (pre-ERC) value so repeated capture/apply cycles stay
  idempotent even on `DzERCLink`-driven dials. `capture()`/`apply()`/
  `applyFull()` are async (one HTTP call each); `lerp()`/`toDict()`/
  `fromDict()`/`save()`/`load()` are pure/local.
- `DazSceneState` (`sceneState.ts`, from `_scene_state.py`) — a pose
  checkpoint, not a full scene snapshot: every skeleton's `DazPose`, plus
  camera/light transforms and a few extra light properties, restored in a
  small fixed number of HTTP calls. Materials, render settings and deleted
  nodes are not covered; `capture(scene, { backupPath })` first writes a
  full-scene backup via `saveCopy()` for that. `apply()` returns a report:
  `restored`, `skipped` (nodes deleted since capture, each also listed in
  `errors`), `errors`, `complete` and `backup`. `apply()` independently verifies each skeleton restore with a
  fresh `DazPose.capture()` read-back (retrying up to `maxVerifyRetries`
  times on mismatch) since a 200 response can reflect a restore DAZ
  Studio's main thread only partially executed under contention, and
  restores each skeleton's conform/fit-to relationship via the real
  `followTarget()`/`fitTo()`/`unfit()` API rather than trusting
  `DazPose.applyFull()`'s generic property write-back.
- `DazAnimation` (`animation.ts`, from `_animation.py`) — a captured
  timeline clip (parallel-list bone rotations + optional varying-morph
  detection per frame). `capture()`/`apply()` are async; `clip()`/`blend()`/
  `asPose()`/`append()` are pure.
- `shotGeometry.ts` (from `_shot_geometry.py`) — pure camera/light placement
  math (`sphericalOffset`, `lookAtEuler`, `resolveTarget`) shared by
  `lighting.ts` and `cinematics.ts`. `resolveTarget` is async in TS (unlike
  Python's synchronous property access) since resolving a `DazNode` target
  requires an HTTP round-trip via `position()`.
- `poses.ts` (from `poses.py`) — `applyPose`, `resetTransforms`,
  `zeroFigure` convenience wrappers over `DazPose`/`DazNode`/`DazSkeleton`.
- `materials.ts` (from `materials.py`) — `IrayMaterial`/`TextureMap`/
  `SurfaceProperty` typed specs plus `applyIrayMaterial`/`applyTextureMap`/
  `getSurfaceProperty`/`setSurfaceProperty` over `DazMaterial`. Texture
  paths are validated (absolute + exists on disk) before any DazScript call
  is made, since an invalid path passed to the underlying `setMap()` can
  hang or crash DAZ Studio via a blocking file-not-found dialog.
- `lighting.ts` (from `lighting.py`) — `applyThreePointLightSetup` (key/
  fill/rim rig via `shotGeometry`) and `applyHdriEnvironment` (drives
  `DazRenderSettings`'s environment-holder methods, verifying the apply via
  an "Environment Intensity" readback).
- `cinematics.ts` (from `cinematics.py`) — `applyStaticShot`,
  `applyOrbitCamera` (a per-frame sweep via `scene.setFrame()`, **not** real
  keyframes — widens the scene's animation range as a documented side
  effect), `applyFrameSubject` (shot-distance presets), and
  `applyAnimatedShot` (real DAZ Studio keyframes via
  `setPositionAtFrame`/`setRotationAtFrame`, letting DAZ Studio interpolate).
- `shots.ts` (from `shots.py`) — typed, immutable shot models (`Shot`,
  `Framing`, `Placement`, `Lens`, `Orbit`, `Keyframed`, `FocusPull`,
  `Sequence`, `CoveragePlan`, ...) and `applyShot`. `toDict()`/`fromDict()`
  use **dazpy's wire format** (snake_case keys, `[x, y, z]` vectors), so a
  plan saved by either SDK loads in the other. Static shots convert to and
  from scene-recipe cameras (`Shot.toRecipe`, `CoveragePlan.mergeIntoRecipe`).
  Namespaced as `shots` (`shots.CameraKeyframe` is the model class; the flat
  `CameraKeyframe` stays cinematics' interface); core types are also flat.
  Camera moves can be eased: `new shots.Keyframed({ keyframes, easing:
  "ease_in" })` takes `"linear"`, `"smooth"`, `"ease_in"` or `"ease_out"`,
  and each `shots.CameraKeyframe` can set `interpolation` (`"linear"`,
  `"constant"`, `"smooth"`) for the segment after it. `applyAnimatedShot`
  takes `easing` too, and `DazNode.setTransformKeyInterpolation()` sets the
  interpolation of chosen keys directly (since 0.3.0).
- `shotLibrary.ts` (from `shot_library.py`), namespaced as `shotLibrary` —
  pure shot builders (`establishing`, `master`, `twoShot`, `single`,
  `overTheShoulder`, `shotReverseShot`, `pov`, `insert`), the 180-degree
  `LineOfAction` with `checkAxis`/`checkThirtyDegree`/`checkPlan`, camera
  moves (`pushIn`/`pullOut`, `arc`, `cameraMove`), `rackFocus`/
  `withRackFocus`, coverage (`subjectCoverage`, `dialogueCoverage`,
  `conversation`), `shotName`, and `applyCoverage`. Keyword arguments become
  an options object (`single(line, "bob", { size: "close_up" })`). Two
  differences: the pure helpers take key/`Vec3` targets only (a live node's
  position is an HTTP round trip here), and `cameraMove("handheld")` uses
  its own seeded PRNG, so its jitter is repeatable per seed but differs from
  dazpy's. Live check: `test/integration/shots.integration.test.ts` (twin of
  dazpy's `tests/test_shots_live.py`, same scenarios) applies each kind of
  shot and reads the camera back at its keyed frames; it leaves the open
  scene as it found it.
- `sceneEvents.ts` (from `_scene_events.py`) — `watchSceneEvents`/
  `waitForSceneEvent`, typed SSE parsing over `GET /scene/events`, reusing
  `client.ts`'s `parseSseStream`/`streamSceneEvents` already added in
  Phase 3 for the render-progress stream.

Client-side input validation (file existence, path shape) happens in every
domain helper that touches user-supplied filesystem paths (`materials.ts`,
`lighting.ts`'s `applyHdriEnvironment`), matching dazpy's
blocking-dialog-avoidance pattern — a bad path reaching DAZ Studio's
underlying `setMap()`/environment-map call can hang or crash the app via a
modal file-not-found dialog rather than raising a script error.

dazpy's `_interaction*.py` modules (multi-figure IK posing) are Phase 5, below.

## Phase 5: Interaction / IK (multi-figure posing)

Phase 5 ports dazpy's `_interaction_*.py` modules (profile, solver, facing, recipes): stage two figures relative to each
other and pull their hands/feet onto contact points with a
damped-least-squares IK pass.

```ts
import { DazScene, buildHugRecipe } from "daz-ts";

const scene = new DazScene();
const result = await scene.applyInteractionRecipe(buildHugRecipe("Genesis 9", "Genesis 9 (2)"), {
  alignLimbTargets: true, // run the IK pass after staging
});
if (!result.prepared.isValid) console.warn(result.prepared.validationIssues.map((i) => i.message));
for (const r of result.alignmentResults) console.log(r.effectorBone, r.converged, r.finalError);
```

- **Recipe builders** (`interactionPlan.ts`) — `buildSitRecipe`,
  `buildTouchRecipe`, `buildKissRecipe`, `buildHandshakeRecipe`,
  `buildHugRecipe`, `buildFaceEachOtherRecipe`, `buildFightRecipe`. Each
  returns an `InteractionRecipe` whose constraints match dazpy's
  `build_*_recipe` for the same inputs (options are camelCase:
  `{ seatPoint, supportPoints, aAnchor, strikeAnchor, ... }`). dazpy's
  `build_kiss_recipe` `b_anchor` argument is always overwritten, so
  `buildKissRecipe` doesn't take one. The hug's hand targets set
  `wrap: true`: each arm passes waypoints around the partner's side (under
  its arm) to the upper back, the hand turns to lie across it, and the
  partner stands at embrace distance (`WRAP_SEPARATION`). Set `wrap` on
  your own `HandTarget` (aimed at a shoulder anchor) for the same reach.
- **Applying** — `DazScene.applyInteractionRecipe(recipe, opts)` /
  `applyInteractionRecipeToScene(scene, recipe, opts)`: one `sceneSnapshot()`
  call builds every figure's rig profile (pass `opts.rigProfiles` to skip
  it), the recipe is validated and resolved, figures are staged toward their
  contact points, and `opts.alignLimbTargets` runs the IK pass
  (`maxIterations`, `stepDegrees`, `damping`, `tolerance`). Unknown
  figures/anchors come back as `result.prepared.validationIssues`, not
  exceptions.
- **Lower-level pieces** — `prepareInteractionRecipe()` /
  `PreparedInteractionRecipe` (validate, resolve, `buildPosePatch()`,
  `apply()`), `InteractionPlan` and the constraint classes (`HandTarget`,
  `FootTarget`, `LookAtTarget`, `BalanceTarget`, `ContactTarget`,
  `PoseTarget`) for custom recipes; `buildRigProfile()` /
  `FigureRigProfile` (`rigProfile.ts`) for rig-family detection, bone
  chains and anchors; `alignHandTarget()` / `alignFootTarget()` /
  `alignSingleLimbTarget()` (`interactionSolve.ts`) for one-off IK.

Unlike dazpy, the IK solver is batch-only (every `DazSkeleton` has
`evaluatePoseJacobian()`), so dazpy's per-bone-perturbation fallback path
isn't ported. See
`docs/superpowers/specs/2026-09-07-daz-ts-phase5-interaction-design.md`.
