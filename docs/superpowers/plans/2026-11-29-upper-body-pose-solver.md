# Upper-Body Pose Solver Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pose a Genesis 9 figure's upper body (spine, neck, head, shoulders, arms, hands and finger dials) to hand, elbow and head targets by solving in Python and writing the result to DAZ Studio once, exposed to the model as one MCP tool, `daz_pose_upper_body`.

**Architecture:** dazpy reads the chain once (`read_pose_rig`, one `execute`). Python forward kinematics, verified exact against Studio, drives a damped-least-squares solver with joint limits. Goal helpers turn named goals ("fold_arms") or free-form targets into solver targets. One script then writes the changed channels and hand dials inside one undo group and reads back the result. The MCP server adds a thin tool and a `posing` guide.

**Tech Stack:** Python 3.10+, dazpy (`math3.Quat`/`Vec3`, `DazSkeleton`, `DazScene`, `UndoGroup`), pytest/unittest, FastMCP 3.0.1, DazScript (DS4 Qt4 script and DS6 QJSEngine).

**Spec:** `docs/superpowers/specs/2026-11-29-upper-body-pose-solver-design.md`

**Repos:**
- Tasks 1–6: `Y:/working/BlueMoonFoundry/daz-script-server` (dazpy). Run its tests with `python tests.py unit`, or `python -m pytest tests/<file> -q`.
- Tasks 7–8: `Y:/working/BlueMoonFoundry/daz-mcp-server`. Run with `uv run pytest -q`.

## Global Constraints

- Genesis 9 only in version 1. Any other rig raises `UnsupportedRigError` before anything is changed.
- No rotation `setValue()` inside a solve. Studio is touched exactly twice per pose: one bulk read, then one bulk write with read-back (plus `UndoGroup`'s begin/accept calls).
- Hips, legs and the figure root never change. Free bones are only `spine1`–`spine4`, `neck1`, `neck2`, `head`, `{l,r}_shoulder`, `{l,r}_upperarm`, `{l,r}_forearm`, `{l,r}_hand`.
- Every written angle is within the bone's `getMin`/`getMax` for that channel. A channel with min == max (e.g. forearm Z [0,0]) is never changed.
- Accuracy bar: "close enough to refine by hand". Default tolerances are **1.5 cm** (position) and **15°** (direction); stop as soon as all targets are within them.
- Unreachable targets: apply the best attempt and report the gap (`reached: false`, `error`). Never write nothing for this reason.
- One undo step per call, labelled `"Pose: <goal>"`, or `"Pose: targets"` for free-form targets.
- Performance: under **1 s** end to end per call on the live G9 test (stated as measured).
- Studio conventions: always convert with `Quat.from_dz` and `Quat.from_dz_euler` (a DzQuat is the conjugate; Studio's order string is reversed relative to math3).
- Never store `std::string` across the plugin boundary (not relevant here: no C++ changes).
- Model-facing budget: raise `BUDGETS` in `daz-mcp-server/tests/test_profile_budget.py` to compact **19,500** and desktop **35,500**, stated in the commit.
- Release order: dazpy **2.19.0** first; daz-mcp-server then requires `dazpy>=2.19.0`.

## Review Focus

1. **A non-Genesis 9 figure** (e.g. a Genesis 8 "BobG8") → `UnsupportedRigError` naming the bones that were looked for, and no write. Test: Task 1, `test_detect_mapping_rejects_genesis8`.
2. **A figure moved or turned in the scene** (root translated and rotated 90°) → FK and the solve still hit world targets. Test: Task 1, `test_fk_follows_rotated_root`; Task 2, `test_solve_reaches_with_rotated_root`.
3. **A figure already posed** (non-zero starting angles, e.g. a library sitting pose) → the solve starts from the current angles, and bones outside the free set keep their values. Test: Task 2, `test_solve_starts_from_current_angles`.
4. **A surface or node label that doesn't exist, or matches several nodes** → `NodeNotFoundError` / `AmbiguousNodeError` before any write. Test: Task 4, `test_pose_upper_body_unknown_surface_writes_nothing`.
5. **A G9 figure missing some hand dials** (a product that strips them) → the pose is still applied, fingers are skipped, and a `warnings` entry names the missing dials. Test: Task 4, `test_missing_hand_dials_warn_and_still_pose`.

---

### Task 1: Rig model, live read and forward kinematics

**Files:**
- Create: `dazpy/_pose_rig.py`
- Modify: `dazpy/exceptions.py` (add `UnsupportedRigError(DazError)`)
- Create: `scripts/record_pose_rig_fixture.py` (live, opt-in recorder)
- Create: `tests/fixtures/pose_rig/g9_bob_rest.json`, `tests/fixtures/pose_rig/g9_bob_test_angles.json`
- Test: `tests/test_pose_rig.py`

**Interfaces:**
- Produces:
  - `class UnsupportedRigError(DazError)`
  - `@dataclass(frozen=True) class RigBone: name: str; parent: str | None; rotation_order: str; origin: Vec3; orientation: Quat; euler: tuple[float, float, float]; translation: Vec3; limits: dict[str, tuple[float, float]]` (keys `"x"`, `"y"`, `"z"`; `orientation` is already math3 convention)
  - `@dataclass(frozen=True) class PoseRig: figure_label: str; root_name: str; root_ws_pos: Vec3; root_ws_rot: Quat; root_origin: Vec3; bones: dict[str, RigBone]; dial_names: frozenset[str]` with `to_dict()` / `from_dict(d)`. Bones are ordered parents before children; `root_*` describe the parent of the first chain bone (`hip`).
  - `@dataclass(frozen=True) class RigMapping: generation: str; spine: tuple[str, ...]; neck: tuple[str, ...]; arms: dict[str, tuple[str, str, str, str]]; palm: dict[str, str]; elbow: dict[str, str]; head: str; dial_prefix: dict[str, str]` with `free_bones(allow_spine: bool) -> list[str]` and `read_bones() -> list[str]` (`hip` plus all free bones and the palms)
  - `G9_UPPER_BODY: RigMapping`, with `arms={"left": ("l_shoulder","l_upperarm","l_forearm","l_hand"), "right": (...)}`, `palm={"left": "l_hand_anchor", ...}`, `elbow={"left": "l_forearm", ...}` (the elbow joint is the forearm origin), `head="head"`, `dial_prefix={"left": "body_ctrl_l", "right": "body_ctrl_r"}`
  - `HAND_DIAL_SUFFIXES: tuple[str, ...] = ("HandFist", "HandGrasp", "HandRelax", "HandSpread", "FingersGrasp", "FingersFist", "ThumbGrasp", "ThumbFist", "ThumbBend", "IndexBend", "MidBend", "RingBend", "PinkyBend")`
  - `detect_mapping(bone_names: Iterable[str]) -> RigMapping`
  - `read_pose_rig(skeleton: DazSkeleton, mapping: RigMapping) -> PoseRig` (exactly one `client.execute`)
  - `forward_kinematics(rig: PoseRig, angles: Mapping[str, tuple[float, float, float]] | None = None) -> dict[str, tuple[Vec3, Quat]]` (world position = joint origin, world rotation; `angles` overrides `RigBone.euler` per bone)
  - `world_point(fk: Mapping[str, tuple[Vec3, Quat]], bone: str, local_offset: Vec3) -> Vec3`

- [ ] **Step 1: Write the recorder `scripts/record_pose_rig_fixture.py`.** It takes `--figure` (default `"Bob"`) and `--out-dir` (default `tests/fixtures/pose_rig`). In **one** DazScript call it records, for every bone in `G9_UPPER_BODY.read_bones()` plus `hip`'s parent: name, parent, `getRotationOrder()`, `getOrigin()`, `getOrientation()`, rotation and translation channel values, limits, `getWSPos()`, `getWSRot()`, plus the names of the present `body_ctrl_*` dials on `l_hand`/`r_hand`. It records twice: once at the current pose (`g9_bob_rest.json`), and once with the test angles below applied, then restored before the script returns (`g9_bob_test_angles.json`). It asserts the pose was restored. Test angles: `l_shoulder [5,10,-15]`, `l_upperarm [40,-30,25]`, `l_forearm [15,-70,0]`, `l_hand [5,15,-30]`, `r_upperarm [60,35,-20]`, `r_forearm [0,80,0]`, `spine2 [15,5,-8]`, `neck1 [10,-10,5]`, `head [-12,8,4]`. Each file stores the `PoseRig.to_dict()` input plus `"ws": {bone: {"pos": [...], "rot": {dz quat}}}`.

- [ ] **Step 2: Run the recorder against live Studio with the user's Bob scene** (it leaves the pose unchanged).
Run: `python scripts/record_pose_rig_fixture.py --figure Bob`
Expected: prints `restored: True` and writes both JSON files.

- [ ] **Step 3: Write the failing tests in `tests/test_pose_rig.py`**

```python
def test_fk_matches_studio_at_rest():           # every bone: pos < 0.01 cm, rot < 0.01 deg vs fixture "ws"
def test_fk_matches_studio_at_test_angles():    # same, g9_bob_test_angles.json (arms, spine2, neck1, head)
def test_fk_angles_override_matches_recorded():  # rest rig + angles=test angles == test-angle fixture ws (< 0.01)
def test_fk_follows_rotated_root():             # root_ws_rot = 90 deg about Y, root moved (+50,0,-30): every FK point
                                                # equals the rest FK point rotated/translated the same way (< 1e-6)
def test_world_point_offset_in_bone_frame():    # world_point(fk, "l_hand", Vec3(0,0,5)) == pos + rot.rotate(Vec3(0,0,5))
def test_detect_mapping_accepts_g9():           # bone names from the fixture -> G9_UPPER_BODY
def test_detect_mapping_rejects_genesis8():     # ["hip","abdomenLower","lShldrBend","lForearmBend","lHand"] ->
                                                # UnsupportedRigError whose message names "l_upperarm"
def test_read_pose_rig_single_execute():        # mock_client(return_value=<fixture raw>) -> exactly 1 execute call;
                                                # result.bones["l_forearm"].limits["z"] == (0.0, 0.0)
def test_pose_rig_round_trips_dict():           # PoseRig.from_dict(rig.to_dict()) == rig
```

- [ ] **Step 4: Run the tests to verify they fail**
Run: `python -m pytest tests/test_pose_rig.py -q`
Expected: FAIL (`ModuleNotFoundError: dazpy._pose_rig`).

- [ ] **Step 5: Implement `dazpy/_pose_rig.py` and `UnsupportedRigError`.** The FK recurrence was live-verified exact. For each bone in chain order, starting from the root's world transform:

```python
local = Quat.from_dz_euler(x, y, z, rotation_order=b.rotation_order, orientation=b.orientation)
pos   = parent_pos + parent_rot.rotate(b.origin - parent_origin + b.translation)
rot   = parent_rot.multiply(local)
```

`read_pose_rig` reuses the recorder's DazScript body (put it in one module-level template string), converting quaternions with `Quat.from_dz`.

- [ ] **Step 6: Run the tests to verify they pass**
Run: `python -m pytest tests/test_pose_rig.py -q`
Expected: 9 passed.

- [ ] **Step 7: Commit**

```bash
git add dazpy/_pose_rig.py dazpy/exceptions.py scripts/record_pose_rig_fixture.py tests/fixtures/pose_rig tests/test_pose_rig.py
git commit -m "feat(dazpy): pose rig read + exact Python FK for G9 upper body (8hq)"
```

---

### Task 2: Damped-least-squares solver with joint limits

**Files:**
- Create: `dazpy/_pose_solver.py`
- Test: `tests/test_pose_solver.py`

**Interfaces:**
- Consumes: `PoseRig`, `forward_kinematics`, `world_point`, `G9_UPPER_BODY` (Task 1)
- Produces:
  - `@dataclass(frozen=True) class Effector: bone: str; local_offset: Vec3 = Vec3(0, 0, 0)`
  - `@dataclass(frozen=True) class PositionTarget: name: str; effector: Effector; point: Vec3; weight: float = 1.0; tolerance_cm: float = 1.5`
  - `@dataclass(frozen=True) class DirectionTarget: name: str; bone: str; local_axis: Vec3; world_direction: Vec3; weight: float = 0.5; tolerance_deg: float = 15.0` (rotates the bone so `rot.rotate(local_axis)` points along `world_direction`; used for palm facing)
  - `@dataclass(frozen=True) class SolveOptions: max_iterations: int = 60; damping: float = 0.5; rest_weight: float = 0.02; bone_weights: Mapping[str, float] = field(default_factory=dict)` (a higher weight makes a bone stiffer; the default is 1.0)
  - `@dataclass(frozen=True) class TargetResidual: name: str; kind: Literal["position", "direction"]; error: float; tolerance: float; reached: bool` with `to_dict()`
  - `@dataclass(frozen=True) class PoseSolution: angles: dict[str, tuple[float, float, float]]; residuals: list[TargetResidual]; iterations: int; converged: bool; solve_ms: float`
  - `solve_pose(rig: PoseRig, targets: Sequence[PositionTarget | DirectionTarget], free_bones: Sequence[str], options: SolveOptions = SolveOptions()) -> PoseSolution`
  - `evaluate_residuals(rig: PoseRig, angles: Mapping[str, tuple[float, float, float]], targets: Sequence[...]) -> list[TargetResidual]`
  - `G9_SPINE_WEIGHTS: dict[str, float]`, giving `spine1`–`spine4`, `neck1`, `neck2` and `head` weights that share a lean (equal across `spine1`–`spine3`; `spine4` stiffer to match its ±15° range; the builder tunes them)

- [ ] **Step 1: Write the failing tests in `tests/test_pose_solver.py`** (all on the Task 1 fixtures, with targets generated by FK from known angles, so they're reachable by construction):

```python
def test_reaches_hand_target_within_tolerance():      # l_hand_anchor target from FK of known arm angles:
                                                      # residual < 1.5, converged True
def test_respects_limits():                           # target far outside reach: every angle within limits;
                                                      # forearm z stays exactly 0.0
def test_unreachable_returns_best_attempt():          # target 200 cm away: converged False, reached False,
                                                      # error < starting error, angles non-empty
def test_only_free_bones_change():                    # free_bones = left arm only -> angles keys == those 4 bones
def test_solve_starts_from_current_angles():          # rig with l_upperarm euler (70,-30,20): a target already met
                                                      # -> iterations == 0 and angles == current angles
def test_spine_shares_a_lean():                       # head target 25 cm forward and 20 cm down: spine1..3 x angles each
                                                      # > 3 deg and no single spine bone > 70% of the summed x bend
def test_direction_target_turns_palm():               # DirectionTarget on l_hand_anchor: final angle error < 15 deg
def test_solve_reaches_with_rotated_root():           # rotated-root rig (Task 1 helper) + transformed target -> reached
def test_solve_is_fast():                              # two hand + two elbow + one head target, all upper-body bones
                                                      # free: solve_ms < 300
def test_evaluate_residuals_matches_solution():       # evaluate_residuals(rig, sol.angles, targets) == sol.residuals
```

- [ ] **Step 2: Run the tests to verify they fail**
Run: `python -m pytest tests/test_pose_solver.py -q`
Expected: FAIL (`ModuleNotFoundError: dazpy._pose_solver`).

- [ ] **Step 3: Implement `solve_pose`.** The variables are every non-locked channel of the free bones, in degrees. Each iteration:
  1. compute FK and the stacked residual (position errors in cm × `weight`; direction errors as the 3-vector cross product × `weight` × 50, so 15° is about 1.5 cm);
  2. build the Jacobian by central differences in Python (0.5° steps, FK only, no Studio);
  3. take a DLS step `Δ = (JᵀJ + λ²W)⁻¹ Jᵀe`, where `W` is diagonal from `bone_weights`, plus a `rest_weight` pull toward the starting angles;
  4. clamp to limits, and clamp each step to at most 10° per channel;
  5. stop when every target meets its tolerance, on a stall (improvement < 0.05 cm over 3 iterations), or at `max_iterations`.

  Use plain Python with 3×N lists; don't add numpy (dazpy has no numpy dependency).

- [ ] **Step 4: Run the tests to verify they pass**
Run: `python -m pytest tests/test_pose_solver.py -q`
Expected: 10 passed.

- [ ] **Step 5: Commit**

```bash
git add dazpy/_pose_solver.py tests/test_pose_solver.py
git commit -m "feat(dazpy): DLS upper-body solver with limits, run fully in Python (8hq)"
```

---

### Task 3: Goal helpers and finger presets

**Files:**
- Create: `dazpy/_pose_goals.py`
- Test: `tests/test_pose_goals.py`

**Interfaces:**
- Consumes: Task 1 (`PoseRig`, `RigMapping`, `forward_kinematics`, `world_point`, `HAND_DIAL_SUFFIXES`), Task 2 (`Effector`, `PositionTarget`, `DirectionTarget`), `ANCHOR_SURFACE_RADIUS` from `dazpy._interaction_profile`
- Produces:
  - `@dataclass(frozen=True) class SurfaceBox: label: str; min: Vec3; max: Vec3` with property `top_y -> float`
  - `@dataclass(frozen=True) class GoalPlan: label: str; targets: list[PositionTarget | DirectionTarget]; free_bones: list[str]; fingers: dict[str, float]` (full dial property name → value)
  - `GOALS: tuple[str, ...] = ("fold_arms", "cover_face", "hand_behind_neck", "chin_in_hands", "hand_on_surface")`
  - `FINGER_PRESETS: dict[str, dict[str, float]]`, with keys `"grip"`, `"flat"`, `"relaxed"`, `"cupped"`, each mapping a dial suffix from `HAND_DIAL_SUFFIXES` to a value (the builder tunes visually; leave unlisted suffixes at 0)
  - `PALM_NORMAL_LOCAL: dict[str, Vec3]`, the palm's outward normal in `{l,r}_hand_anchor` local space, derived in Step 1 from the rest fixture
  - `goal_plan(goal: str, rig: PoseRig, mapping: RigMapping, *, side: str | None = None, surface: SurfaceBox | None = None, allow_spine: bool = True) -> GoalPlan`
  - `custom_plan(targets: Sequence[Mapping[str, Any]], rig: PoseRig, mapping: RigMapping, *, resolve: Callable[[Mapping[str, Any]], Vec3], allow_spine: bool = True) -> GoalPlan` (each entry uses the spec's free-form keys: `effector` ∈ {`left_hand`, `right_hand`, `left_elbow`, `right_elbow`, `head`}, `at` (resolved by `resolve`), and optionally `palm`, `elbow` ∈ {`out`, `down`, `up`} or `[x,y,z]`, and `fingers`)

- [ ] **Step 1: Derive `PALM_NORMAL_LOCAL` from the rest fixture.** In the G9 rest pose the palms face world down (`Vec3(0,-1,0)`), so `PALM_NORMAL_LOCAL[side] = rest_rot(hand_anchor).conjugate().rotate(Vec3(0,-1,0))`, rounded to 3 decimals and hard-coded. Confirm visually in Task 6 Step 4; if the palms prove to face another way, change the world vector here only.

- [ ] **Step 2: Write the failing tests in `tests/test_pose_goals.py`**

```python
def test_every_goal_builds_targets():               # each GOALS entry (side/surface where needed) -> non-empty targets
def test_fold_arms_targets_opposite_upper_arms():   # right palm target within 6 cm of the left upper-arm skin point
                                                    # (bone midpoint + ANCHOR_SURFACE_RADIUS["shoulder"]) and vice versa;
                                                    # fingers include both sides' "<prefix>HandGrasp" > 0
def test_chin_in_hands_plants_elbows_on_surface():  # elbow targets at y == surface.top_y + ANCHOR_SURFACE_RADIUS["elbow"]
                                                    # (+-0.5), inside the box in x/z; spine bones in free_bones
def test_hand_behind_neck_points_elbow_out():       # includes a low-weight elbow target lateral (|x| larger) and above
                                                    # the shoulder on that side
def test_allow_spine_false_excludes_spine():        # free_bones has no spine/neck/head
def test_unknown_goal_lists_valid_goals():          # ValueError whose message contains every GOALS name
def test_surface_goal_without_surface_raises():     # chin_in_hands without surface -> ValueError("surface")
def test_custom_plan_maps_effectors_and_resolves(): # {"effector":"left_hand","at":{...},"palm":"down","fingers":"flat"}
                                                    # -> PositionTarget on l_hand_anchor at resolve()'s point,
                                                    # DirectionTarget on l_hand_anchor, flat dials
def test_custom_plan_rejects_bad_effector():        # ValueError naming the five valid effectors
```

- [ ] **Step 3: Run the tests to verify they fail**
Run: `python -m pytest tests/test_pose_goals.py -q`
Expected: FAIL (`ModuleNotFoundError: dazpy._pose_goals`).

- [ ] **Step 4: Implement `dazpy/_pose_goals.py`.** Each goal reads only FK points from the rig (shoulders, upper-arm midpoints, head, neck), plus `surface` where needed:
  - **`fold_arms`:** each palm on the opposite upper arm at about 40% from the shoulder, offset by the skin radius toward the chest; palm facing that arm; fingers `grip`.
  - **`cover_face`:** palms about 4 cm in front of the face on either side of the nose line, facing back toward the head; fingers `flat`.
  - **`hand_behind_neck`:** palm about 6 cm behind the neck; elbow hint lateral and up; fingers `relaxed`.
  - **`chin_in_hands`:** elbows on the surface top at about shoulder width, 15–25 cm in from the near edge; palms together under the chin point (`head` origin + an offset tuned visually); a head target pulling the chin to the palms; spine free; fingers `cupped`.
  - **`hand_on_surface`:** palm on the surface top nearest the shoulder on that side, palm down; fingers `flat`.

- [ ] **Step 5: Run the tests to verify they pass**
Run: `python -m pytest tests/test_pose_goals.py -q`
Expected: 9 passed.

- [ ] **Step 6: Commit**

```bash
git add dazpy/_pose_goals.py tests/test_pose_goals.py
git commit -m "feat(dazpy): pose goals (fold arms, cover face, behind neck, chin in hands, surface) (8hq)"
```

---

### Task 4: Apply once, read back, and `DazSkeleton.pose_upper_body`

**Files:**
- Create: `dazpy/_pose_apply.py`
- Modify: `dazpy/_skeleton.py` (add the `pose_upper_body` method that delegates to `_pose_apply`)
- Test: `tests/test_pose_apply.py`

**Interfaces:**
- Consumes: Tasks 1–3; `DazScene(client).resolve_node(label)` and `DazNode.bounding_box() -> {"min": {...}, "max": {...}} | None`; `UndoGroup(client, label)`
- Produces:
  - `@dataclass(frozen=True) class PoseResult: figure: str; goal: str | None; reached: bool; residuals: list[TargetResidual]; readback: list[TargetResidual]; changed_bones: list[str]; warnings: list[str]; timings_ms: dict[str, float]` (keys `read`, `solve`, `write`, `total`) with `to_dict()`
  - `pose_upper_body(skeleton: DazSkeleton, *, goal: str | None = None, targets: Sequence[Mapping[str, Any]] | None = None, side: str | None = None, surface: str | Mapping[str, Any] | None = None, allow_spine: bool = True) -> PoseResult`. `surface` is a node label, or an explicit box `{"min": [x,y,z], "max": [x,y,z]}`. Exactly one of `goal`/`targets` must be given.
  - `DazSkeleton.pose_upper_body(self, **same kwargs) -> PoseResult`

- [ ] **Step 1: Write the failing tests in `tests/test_pose_apply.py`** (with a `mock_client` whose `execute` side-effect returns the fixture rig for the read, records the write script, and returns read-back positions equal to the predicted ones):

```python
def test_studio_called_read_then_one_write():        # execute calls: read, beginUndo, write+readback, acceptUndo -> 4
def test_write_sets_only_changed_channels():         # write script contains setValue for changed channels only
                                                     # (|delta| > 0.01 deg); no hip/thigh/shin/foot names; no forearm z
def test_write_sets_hand_dials():                    # fold_arms -> script sets "body_ctrl_lHandGrasp" via findProperty
def test_undo_label_names_goal():                    # acceptUndo("Pose: fold_arms"); targets -> "Pose: targets"
def test_unreachable_still_writes_and_reports():     # explicit far box -> write happens, reached False, gap in residuals
def test_readback_mismatch_is_reported():            # readback 5 cm off prediction -> readback residual reached False
def test_pose_upper_body_unknown_surface_writes_nothing():  # resolve_node raises NodeNotFoundError -> propagates;
                                                     # no beginUndo/write call made
def test_missing_hand_dials_warn_and_still_pose():   # rig.dial_names lacks HandGrasp -> write without it; warnings
                                                     # mention "body_ctrl_lHandGrasp"
def test_goal_and_targets_are_exclusive():           # both or neither -> ValueError
def test_non_g9_raises_before_write():               # Genesis 8 bone list -> UnsupportedRigError, 1 execute only
def test_timings_present():                          # timings_ms has read/solve/write/total, all >= 0
```

- [ ] **Step 2: Run the tests to verify they fail**
Run: `python -m pytest tests/test_pose_apply.py -q`
Expected: FAIL (`ModuleNotFoundError: dazpy._pose_apply`).

- [ ] **Step 3: Implement `dazpy/_pose_apply.py`.** Order:
  1. `bone_names()`, then `detect_mapping`;
  2. resolve `surface` to a `SurfaceBox`, before any write;
  3. `read_pose_rig`;
  4. `goal_plan`/`custom_plan`, then `solve_pose`;
  5. inside `UndoGroup(client, label)`, one script sets every changed channel (`getXRotControl().setValue(v)` and so on) and each dial (`hand.findProperty(name).setValue(v)`, skipping missing ones), then returns the read-back world positions of every effector;
  6. compute `readback` residuals from those positions.

  For custom targets, `at` is resolved via `resolve_node` + `bounding_box` (`{surface}`) or the node or bone world position plus `offset` (`{node, bone?, offset?}`), or used directly when it's a 3-list.

- [ ] **Step 4: Run the tests to verify they pass**
Run: `python -m pytest tests/test_pose_apply.py -q`
Expected: 11 passed.

- [ ] **Step 5: Commit**

```bash
git add dazpy/_pose_apply.py dazpy/_skeleton.py tests/test_pose_apply.py
git commit -m "feat(dazpy): pose_upper_body applies a solved pose in one write + readback (8hq)"
```

---

### Task 5: Export, docs and version 2.19.0

**Files:**
- Modify: `dazpy/__init__.py` (export `PoseResult`, `UnsupportedRigError` via `exceptions`, and `GOALS` as `POSE_GOALS`; set `__version__ = "2.19.0"`)
- Modify: `CHANGELOG.md` (an `## [Unreleased]` → dazpy entry: what it does, the 10.5 ms finding, Genesis 9 only)
- Modify: `dazpy/README.md` (one short "Posing the upper body" example)
- Test: existing `tests/test_dazpy_client.py` version and export checks; `tests/test_release_scripts.py`

- [ ] **Step 1: Write the failing test** `tests/test_pose_apply.py::test_public_exports`: `from dazpy import PoseResult, POSE_GOALS`; `POSE_GOALS == ("fold_arms", "cover_face", "hand_behind_neck", "chin_in_hands", "hand_on_surface")`; `dazpy.__version__ == "2.19.0"`.
- [ ] **Step 2: Run it to verify it fails**
Run: `python -m pytest tests/test_pose_apply.py::test_public_exports -q`
Expected: FAIL (ImportError).
- [ ] **Step 3: Make the exports, version, CHANGELOG and README changes.**
- [ ] **Step 4: Run the whole unit suite**
Run: `python tests.py unit`
Expected: all pass (2202 + the new tests).
- [ ] **Step 5: Commit**

```bash
git add dazpy/__init__.py CHANGELOG.md dazpy/README.md tests/test_pose_apply.py
git commit -m "release(dazpy): 2.19.0 exports pose_upper_body (8hq)"
```

---

### Task 6: Live verification on Genesis 9

**Files:**
- Create: `tests/test_pose_solver_live.py`
- Modify: `tests.py` (add it to `LIVE_TEST_FILES`)

**Interfaces:**
- Consumes: `DazSkeleton.pose_upper_body` (Task 4); `live_gate.require_live`, `live_gate.clear_scene`; `DazScene.load("/People/Genesis 9/Genesis 9.duf")`

- [ ] **Step 1: Write the live test file.** `require_live(__name__)` goes at the top. Setup: `clear_scene`, load Genesis 9, then seat it with a fixed leg pose through `set_bone_rotations`. Use `l_thigh`/`r_thigh` x = -90 and `l_shin`/`r_shin` x = 90 (the builder confirms signs by preview), and lower the hip so the thighs sit at seat height 45 cm. The table is an explicit box passed as `surface`: `{"min": [-60, 0, 20], "max": [60, 75, 100]}`, placed in front of the figure (the builder adjusts to the figure's facing). Tests:

```python
def test_live_fold_arms():            # reached; readback residuals within tolerance; < 1000 ms total
def test_live_cover_face():           # same
def test_live_hand_behind_neck():     # side="right"; same
def test_live_chin_in_hands():        # surface=table box; reached; spine bones in changed_bones; hip/legs unchanged
def test_live_hand_on_surface():      # side="left", surface=table box
def test_live_unreachable_reports():  # surface moved to z 300..380: reached False, best attempt written, gap reported
def test_live_limits_and_fixed_bones():  # after each pose: all channels within getMin/getMax;
                                         # hip, legs and root values unchanged
def test_live_single_undo_restores():    # pose, then one undo -> all upper-body angles back to the prior values
```

- [ ] **Step 2: Run against a live DS4 Studio** (the scene will be cleared; save your work first).
Run: `DAZ_LIVE_TESTS=1 DAZ_LIVE_ALLOW_CLEAR=1 python -m pytest tests/test_pose_solver_live.py -q`
Expected: 8 passed. Note the measured `total` ms for each goal.

- [ ] **Step 3: Run the same against DS6 Studio** (the user switches Studio; don't close Studio programmatically).
Expected: 8 passed, or record any DS6 difference as a fix within this task.

- [ ] **Step 4: Visual acceptance with the user.** In the user's Bob + chair + table scene, run each goal through dazpy, then take a `daz_preview`. The user judges each "close enough to refine by hand". Tune `FINGER_PRESETS`, goal offsets and `G9_SPINE_WEIGHTS` until they say yes, committing the tuned values.

- [ ] **Step 5: Commit**

```bash
git add tests/test_pose_solver_live.py tests.py dazpy/_pose_goals.py dazpy/_pose_solver.py
git commit -m "test(dazpy): live G9 verification for pose_upper_body; tuned presets (8hq)"
```

---

### Task 7: MCP tool `daz_pose_upper_body` and posing guide (daz-mcp-server)

**Files:**
- Modify: `pyproject.toml` (`"dazpy>=2.19.0"`), then `uv lock`
- Modify: `src/daz_mcp_server/tools/figure.py` (new tool)
- Create: `src/daz_mcp_server/guides/posing.md`
- Modify: `src/daz_mcp_server/_guides.py` (add `"posing"` to `GUIDE_NAMES`)
- Modify: `src/daz_mcp_server/tools/workflow.py` (the guide resource docstring lists `posing`)
- Modify: `src/daz_mcp_server/guides/daz_studio.md` (posing section: "use `daz_pose_upper_body`"; gotcha text unchanged)
- Modify: `src/daz_mcp_server/tools/utility.py` (`daz_execute` gotcha 6 adds "use daz_pose_upper_body")
- Modify: `tests/test_profile_budget.py` (`compact: 19_500`, `desktop: 35_500`)
- Modify: `tests/test_workflow_profile.py` (`DEFAULT_TOOLS` adds `daz_pose_upper_body`); README tool counts (eleven → twelve); `CHANGELOG.md`; regenerate `docs/tools.md`
- Test: `tests/test_pose_tool.py`

**Interfaces:**
- Consumes: `DazSkeleton.pose_upper_body(...) -> PoseResult` (Task 4); `get_scene().resolve_node`; `run_tool`
- Produces: `@mcp.tool(tags={"default"}, annotations=EDIT) async def daz_pose_upper_body(figure: str, goal: Literal["fold_arms","cover_face","hand_behind_neck","chin_in_hands","hand_on_surface"] | None = None, targets: list[dict[str, Any]] | None = None, side: Literal["left","right"] | None = None, surface: str | None = None, allow_spine: bool = True) -> dict[str, Any]` returning `PoseResult.to_dict()`

- [ ] **Step 1: Write the failing tests in `tests/test_pose_tool.py`**

```python
async def test_tool_calls_pose_upper_body_with_args():   # fake skeleton records kwargs; result == to_dict()
async def test_tool_requires_goal_or_targets():          # neither -> ToolError mentioning "goal" and "targets"
async def test_tool_maps_unsupported_rig_error():        # UnsupportedRigError -> ToolError mentioning "Genesis 9"
async def test_tool_reports_unreachable_without_error(): # reached False -> returns normally with the gap
def test_tool_in_compact_and_desktop():                  # listed in both profile snapshots
def test_posing_guide_lists_every_goal():                # posing.md mentions each POSE_GOALS name and "targets"
```

- [ ] **Step 2: Run them to verify they fail**
Run: `uv run pytest -q tests/test_pose_tool.py`
Expected: FAIL (ImportError: `daz_pose_upper_body`).

- [ ] **Step 3: Implement the tool and the guide.** The tool description is at most about 600 characters: what it does, "Genesis 9", the goal names, "free-form `targets`: see daz://guide/posing", and "always applies the best attempt; check `reached`, then preview". `posing.md` holds the target syntax, one example per goal, and the 10 ms rotation note.

- [ ] **Step 4: Run the full suite and the budget script**
Run: `uv run python scripts/gen_tool_docs.py && uv run python scripts/profile_budget.py && uv run pytest -q`
Expected: all pass; compact ≤ 19,500 and desktop ≤ 35,500.

- [ ] **Step 5: Commit** (the message states the budget raise and why)

```bash
git add -A src tests docs README.md CHANGELOG.md pyproject.toml uv.lock
git commit -m "feat(figure): daz_pose_upper_body in compact/desktop; posing guide (8hq)

Raises the compact budget 18,000 -> 19,500 and desktop 34,000 -> 35,500 for
the posing tool: model-written pose solvers cost 21-34 s per run (and one froze
Studio ~4 min) because G9 rotations cost ~10 ms each."
```

---

### Task 8: Move `daz_reach_toward` onto the new core, and the end-to-end check

**Files:**
- Modify: `src/daz_mcp_server/tools/figure.py` (`daz_reach_toward` → `pose_upper_body(targets=[{"effector": f"{side}_hand", "at": [x,y,z]}], allow_spine=False)` for Genesis 9 figures; the old `hand_to_target` path stays for other rigs)
- Test: `tests/test_pose_tool.py`

**Interfaces:**
- Consumes: `DazSkeleton.pose_upper_body`, `UnsupportedRigError`

- [ ] **Step 1: Write the failing tests:** `test_reach_toward_uses_pose_solver_on_g9` (a fake G9 skeleton gets `pose_upper_body` with one `left_hand` target and `allow_spine=False`; the result keeps the existing keys `success`, `converged`, `finalError`, `bones`) and `test_reach_toward_falls_back_on_other_rigs` (`UnsupportedRigError` → `hand_to_target` is called).
- [ ] **Step 2: Run to verify they fail:** `uv run pytest -q tests/test_pose_tool.py -k reach_toward`. Expected: FAIL.
- [ ] **Step 3: Implement the routing.**
- [ ] **Step 4: Run the full suite:** `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: End-to-end with the user:** in Claude Desktop (restarted), rerun the chair test (fold arms) with `daz_get_performance_stats(reset=true)` before and after. Report total time, number of calls and solver time against the baseline of 4m21s, 30 calls and 55 s of solver runs.
- [ ] **Step 6: Commit**

```bash
git add src/daz_mcp_server/tools/figure.py tests/test_pose_tool.py
git commit -m "refactor(figure): daz_reach_toward on the Python pose solver for G9 (8hq)"
```
