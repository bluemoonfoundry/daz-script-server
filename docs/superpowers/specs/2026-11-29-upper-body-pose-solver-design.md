# Upper-body pose solver (solve in Python, apply once)

Status: draft for approval (builder check done) · Issue: `daz-mcp-server-8hq` · Repos: dazpy (this
repo) and daz-mcp-server

## Why

An outside tester and our own live runs (2026-11-28/29, Claude Desktop, G9
figure "Bob" seated in a chair) show the same failure: when Claude poses a
figure, **the hands don't end up where Claude intended**. The rest of the
figure looks right. Claude is good at deciding *where* hands and elbows should
go (its own solver scripts chose sensible targets) and bad at the joint math
that gets them there.

It is also slow. With no posing tool in the model-facing profiles, Claude
writes its own trial-and-error solvers in DazScript. Measured on Bob:

| Operation (live, DS4, G9) | Cost |
|---|---|
| Bone rotation `setValue()` | **~10.5 ms** (G9 corrective morphs re-evaluate) |
| Bone translation `setValue()` | 0.045 ms |
| `getWSPos()` read | 0.007 ms |

A model-written coordinate-descent arm solver made ~3,200 rotation changes:
34 s and 21 s per run, plus ~43 s of model time writing it. A variant froze
Studio for ~4 minutes the day before. dazpy's existing solver
(`hand_to_target`, exposed as `daz_reach_toward`) builds its Jacobian by
perturbing bones inside Studio, so it pays the same ~10 ms per perturbation,
targets only the hand, and is hidden from the compact and desktop profiles.

**Key finding:** Python forward kinematics reproduces Studio exactly. Reading
the chain once (`getOrigin`, `getOrientation`, `getRotationOrder`, rotation
and translation channel values) and composing with dazpy's `math3`
conventions (`Quat.from_dz`, `Quat.from_dz_euler`: Studio's DzQuat is the
conjugate; its order string is reversed relative to math3) matched Studio's
`getWSPos`/`getWSRot` for every bone of both arm chains, with test angles on
shoulder, upper arm, forearm and hand: **0.0000 cm, 0.0000°** (live, Bob,
character morphs loaded). So the whole solve can run in Python: one read, one
write.

## Goals

1. Place hands where asked: position, palm direction, and a finger pose
   (grip, flat, relaxed, cupped) via Genesis 9's hand pose dials.
2. Support elbow targets (a planted elbow, e.g. on a tabletop) and elbow
   direction hints (elbow out and up for a hand behind the neck).
3. Move the spine, neck and head as well as the arms when the targets need it.
   The solver must not assume the body is already leaned into place.
4. Keep hips, legs and the figure's root fixed: a seated figure stays on its
   chair with its feet planted.
5. Be fast: one bulk read, a Python solve, one bulk write. Target under 1 s
   end to end for a two-arm pose with spine (the write is ~12–25 rotation
   sets at ~10 ms each).
6. Be generic underneath, with thin task helpers on top. The core knows bone
   chains, targets and limits, never chairs or folded arms. Helpers read the
   scene and produce targets.
7. Be visible to the model in the **compact and desktop** profiles.

### First-version tasks (from the user)

These define "working" for version 1:

| Task | What it exercises |
|---|---|
| **Fold arms** (the chair test) | Each hand on the opposite upper arm, palm against it, fingers gripping; forearms crossed in front of the chest |
| **Hands covering face** | Both hands to the face, palms in, fingers flat or slightly curled |
| **Hand on back of neck** | Target behind the body near the reach limit; elbow out and up; may need the shoulder (clavicle) to lift |
| **Chin in hands, leaning on elbows on a tabletop** | Elbows planted on the table top, hands cupped under the chin, chin resting in the hands: spine and neck lean forward to bring the head down |
| Hand flat on a table | Palm flat on an object's top surface |

## Non-goals

- **Exactness.** The user said: "I don't need it to be exact and the solver
  shouldn't waste resources on making it exact." The user does any final
  refinement by hand. Stop once a hand is visibly in place.
- Legs, feet, hips, and moving the figure (later work, same core).
- Per-finger contact solving against the mesh. Fingers use the hand pose
  dials only.
- Mesh collision avoidance. Hands passing through the body was not the
  reported problem.
- Animation and keyframes. This poses the current frame only.
- **Genesis 8 / 8.1 / 3 and non-Genesis rigs in version 1.** The user approved
  Genesis 9 only. Keep the rig specifics (chain bone names, twist handling,
  hand dial names) in one per-generation mapping so Genesis 8, with its
  separate bend and twist bones and different dials, can be added later
  without touching the solver.
- Hand on a chair armrest. Locating an armrest generically needs sub-node or
  "surface under a point" queries; later work.

## Anti-goals (a failure even if it technically works)

- A solve that sets rotations inside Studio while searching. Any per-iteration
  rotation change in Studio brings back the 10 ms × thousands cost.
- Moving the hips, legs or figure root, or changing bones not involved in the
  targets.
- Joint angles outside the figure's limits. Studio would clamp them, the
  predicted pose would silently differ from the applied one, and the user
  would get a broken pose they then have to fix.
- An unnatural lean: all the bend on one spine joint, or a twisted neck,
  when it could be spread over several joints.
- A result that takes many Ctrl+Z presses to undo.
- Blocking Studio's main thread for more than about a second.

## Constraints

- **Rotation cost:** every rotation `setValue()` costs ~10 ms on G9, so the
  final write sets each changed channel once, in one script.
- **Figure-specific geometry:** joint positions shift with character morphs
  (Bob carries many). Always read the live figure; never use textbook G9
  proportions.
- **Joint limits** (live, Bob) are tight in places, e.g. spine1 x[-20,35],
  spine4 x[-15,15], neck1 x[-25,40], forearm z locked [0,0], hand x[-10,10].
  Rotation orders differ per bone (spine/neck/head YZX, shoulder/upper
  arm/hand XYZ, forearm XZY).
- **Chains** (G9 names): `hip > spine1 > spine2 > spine3 > spine4 >
  {l,r}_shoulder > {l,r}_upperarm > {l,r}_forearm > {l,r}_hand`, and
  `spine4 > neck1 > neck2 > head`. Twist is on the bend bones' X channel
  (no separate twist bones on G9). Each hand has a `{l,r}_hand_anchor` child
  at the palm.
- **Hand pose dials** (G9, per side): `body_ctrl_{l,r}HandFist`, `HandGrasp`,
  `HandRelax`, `HandSpread`, `HandChop`, `FingersGrasp`, `FingersFist`,
  `FingersInOut`, `ThumbGrasp`, `ThumbFist`, `ThumbBend`, `ThumbInOut`, and
  per-finger `IndexBend`/`MidBend`/`RingBend`/`PinkyBend`.
- **Model-facing context budget:** the compact profile has ~540 characters of
  headroom (17,462 of 18,000) and desktop ~5 (33,995 of 34,000)
  (`tests/test_profile_budget.py`). A new tool needs a terse description,
  with detail in a guide resource. Any budget raise is deliberate and stated.
- **Both SDKs:** pure Python plus DazScript that runs on DS4 (Qt4 script) and
  DS6 (QJSEngine).
- **Studio busy:** solve off the main thread (Python). Only the bulk read and
  write cross it.

## Decisions made

From the conversation:

- One generic solver with thin task helpers on top (agreed).
- Arms were the problem; version 1 targets the upper body.
- Accuracy: close enough to refine by hand. Stop early.
- Hand angle and fingers matter, not just hand position.
- The solver may bend the spine and neck; it must not assume the body is
  already leaned.
- Hips, legs and the figure position stay fixed.
- The five first-version tasks above.
- Genesis 9 only for version 1.
- **Unreachable targets:** apply the best attempt within joint limits and
  report the remaining gap per target. Never refuse and write nothing. The
  model can then adjust the scene (move the chair, say) and call again.

Mine (marked so the user can check them):

- **[my call] Where it lives:** the solver core and helpers go in dazpy
  (`dazpy/_pose_solver.py` or similar) so any dazpy client gets them; the MCP
  server adds one thin model-facing tool. They build on `math3`,
  `bone_metadata`, `FigureRigProfile`, `ANCHOR_SURFACE_RADIUS` and
  `UndoGroup`. The current DLS solver and `evaluate_pose_jacobian` stay for
  compatibility; `daz_reach_toward` should move onto the new core.
- **[my call] Solver method:** damped least squares with joint limits over
  all free channels, with the Jacobian computed analytically from Python FK
  (or by finite differences in Python, which is free there). Weighted
  targets: hand position, palm orientation, elbow position or direction,
  head position. A small "stay near the current or rest pose" term, and
  per-joint weights so the spine and neck share a lean instead of one joint
  taking it all.
- **[my call] Stopping:** stop when every target is within its tolerance
  (default about 1.5 cm position, about 15° orientation), on a stall, or at
  an iteration cap. Report the residual per target.
- **[my call] Effector points:** the palm (`hand_anchor`) for palm contact;
  the elbow joint for elbow targets. Targets on the body are offset by
  `ANCHOR_SURFACE_RADIUS` so they land on the skin; targets on objects use
  the top of the object's world bounding box (`DazNode.bounding_box`).
- **[my call] Apply:** one script sets every changed rotation channel and the
  hand dials, inside one `UndoGroup` ("Pose: fold arms"), then reads back the
  effector positions to confirm them against the prediction.
- **[my call] Context budget:** raise `BUDGETS` in
  `tests/test_profile_budget.py` deliberately, by up to 1,500 characters for
  compact and for desktop. State the raise and the reason in the commit.
  Keep both `goal` and `targets` on the tool, with a one-paragraph
  description; examples and target syntax go in `daz://guide/posing`.
- **[my call] Release order:** dazpy ships first (the solver lives there),
  then daz-mcp-server raises its `dazpy` requirement and adds the tool.
- **[my call] Live test scene:** the builder creates and saves a scene
  (Genesis 9 seated in a chair at a table, from stock content) under the
  test fixtures, and records FK fixture data from it, both arms and the
  neck, at the default pose and at a few test angles applied and restored in
  one script.

## Shape of the model-facing tool

One tool, so the profile budget stays small. **[my call]** Working name
`daz_pose_upper_body`:

- `figure`: label or name.
- `goal`: a helper preset, one of `fold_arms`, `cover_face`,
  `hand_behind_neck` (+ `side`), `chin_in_hands` (+ `surface`, the label of
  the table to lean on), `hand_on_surface` (+ `side`, `surface`).
- **or** `targets`: a list for anything else, each
  `{effector: "left_hand"|"right_hand"|"left_elbow"|"right_elbow"|"head",
  at: [x,y,z] | {node: <label>, bone?: <bone>, offset?: [x,y,z]} |
  {surface: <label>}, palm?: direction or "toward_target",
  elbow?: "out"|"down"|"up"|[x,y,z], fingers?: "grip"|"flat"|"relaxed"|"cupped"}`.
- `allow_spine`: default true (the spine and neck move only when targets
  need them).

It always applies its best attempt and returns per-target residuals (cm,
degrees), whether each target was reached within tolerance (with
`unreachable` and the gap when not), the joints changed, and timings (read,
solve, write).

Static detail (target syntax, examples, what each preset does) goes in a
`daz://guide/posing` resource, not the tool description.

## Verification (definition of done)

- **Unit:** FK matches recorded live chain data (fixtures from Bob, both
  arms and the neck); solver convergence and limit-respect tests on fixture
  rigs; helper target generation for each preset.
- **Live (opt-in, `DAZ_LIVE_TESTS=1`), on a G9 seated in a chair with a
  table:** each first-version task applied from the default pose. Pass when:
  - every target is within tolerance per the read-back positions (not just
    the solver's prediction), or, for a deliberately unreachable variant
    (table moved out of reach), the best attempt is applied and the gap
    reported;
  - no channel is outside its limits;
  - hips, legs and root are unchanged (read back);
  - a single undo restores the previous pose;
  - wall time is under 1 s per call (stated as measured, per SDK).
- **Visual:** a viewport preview of each task, judged by the user as
  "close enough to refine by hand". This is the user's bar.
- **End to end:** rerun the chair test in Claude Desktop with
  `daz_get_performance_stats`. Compare against 4m21s / 55 s of solver time.

## Left to the builder

- The exact Jacobian method (analytic or finite difference in Python),
  damping, weights, rest-pose term and iteration caps, within the "close
  enough, fast" bar.
- How presets turn into targets (the geometry of "folded", where the chin
  goes, the elbow spacing on the table), tuned visually against Bob.
- The finger dial values per finger preset.
- Module and function names, and how `daz_reach_toward` / `hand_to_target`
  move onto the new core.
- Whether DS6 needs any DazScript differences for the bulk read and write.
