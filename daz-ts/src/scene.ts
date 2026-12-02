import { DazCamera } from "./camera.js";
import { DazClient } from "./client.js";
import { NodeNotFoundError, ScriptRuntimeError } from "./exceptions.js";
import { DazLight } from "./light.js";
import { DazNode, type NodeIdentifier } from "./node.js";
import { applyInteractionRecipeToScene, type ApplyInteractionRecipeOptions, type InteractionRecipe, type PreparedInteractionResult } from "./interactionPlan.js";
import { executeLong } from "./polling.js";
import { ScriptBuilder } from "./scriptBuilder.js";
import { DazSkeleton } from "./skeleton.js";
import { stepUndoStack, type UndoStatus, withUndo } from "./undo.js";
import { sleep } from "./sleep.js";

const LIGHT_TYPE_CLASSES: Record<string, string> = {
  spot: "DzSpotLight",
  point: "DzPointLight",
  distant: "DzDistantLight",
};

/**
 * High-level proxy for the active DAZ Studio scene (`Scene` global) — the
 * primary entry point for inspecting and manipulating the scene.
 *
 * This file covers node/camera/light/skeleton factories and selection
 * (Phase 2 Task 12); later tasks (13-14) add bulk scene snapshots and
 * I/O/playback/undo/dForce methods to this same class.
 */
// simulate()/customSimulate() return a DzError object: truthy even on success
// (code 0, "No error"), and String() of it is "[object Object]". Read the code.
// Same scripts as dazpy/_scene.py (keep them in step).
const DZ_ERROR_RESULT_JS = `
    function dzErrorResult(e) {
        var code = (e && typeof e.valueOf === "function") ? e.valueOf() : (e || 0);
        if (!code) return {"error": null, "code": 0};
        var msg = (typeof getErrorMessage === "function") ? getErrorMessage(e) : "error";
        return {"error": msg + " (code " + code + ")", "code": code};
    }
`;

// True when any node carries a dForce modifier (cloth, or strand-hair
// generation/follow). Guards calls that pop a modal on an empty simulation.
const HAS_DFORCE_JS = `
    function hasDForceNodes() {
        for (var i = 0; i < Scene.getNumNodes(); i++) {
            var o = Scene.getNode(i).getObject();
            if (!o || typeof o.getNumModifiers !== "function") continue;
            for (var m = 0; m < o.getNumModifiers(); m++) {
                var md = o.getModifier(m);
                if (md && /DForce/.test(md.className())) return true;
            }
        }
        return false;
    }
`;

export class DazScene {
  private readonly client: DazClient;

  constructor(client?: DazClient) {
    this.client = client ?? new DazClient();
  }

  /**
   * The underlying {@link DazClient}, for domain-helper modules
   * (`sceneState.ts`, `lighting.ts`, `cinematics.ts`, ...) that need to
   * issue their own custom scripts. Mirrors dazpy's soft-private `_client`
   * attribute, which sibling modules access directly.
   */
  getClient(): DazClient {
    return this.client;
  }

  // ---------------------------------------------------------------------
  // Node factories
  // ---------------------------------------------------------------------

  /** All top-level and child nodes in the scene, typed via `inherits()` (DazSkeleton/DazCamera/DazLight/DazNode), scene-panel order. */
  async nodes(): Promise<DazNode[]> {
    const script = ScriptBuilder.iife(`
            var result = [];
            for (var i = 0; i < Scene.getNumNodes(); i++) {
                var n = Scene.getNode(i);
                var nodeType = "DzNode";
                if (n.inherits("DzSkeleton")) { nodeType = "DzSkeleton"; }
                else if (n.inherits("DzCamera")) { nodeType = "DzCamera"; }
                else if (n.inherits("DzLight")) { nodeType = "DzLight"; }
                result.push({name: n.getName(), className: nodeType});
            }
            return result;
        `);
    const items = ((await this.client.execute(script)).value as Array<{ name: string; className: string }>) ?? [];
    return items.map((item) => {
      const identifier: NodeIdentifier = { value: item.name, kind: "name" };
      if (item.className === "DzSkeleton") return new DazSkeleton(this.client, identifier);
      if (item.className === "DzCamera") return new DazCamera(this.client, identifier);
      if (item.className === "DzLight") return new DazLight(this.client, identifier);
      return new DazNode(this.client, identifier);
    });
  }

  /** Find a scene node by internal name. */
  async findNode(name: string): Promise<DazNode> {
    const exists = ScriptBuilder.iife(`return !!Scene.findNode(${ScriptBuilder.escapeString(name)});`);
    if (!(await this.client.execute(exists)).value) {
      throw new NodeNotFoundError(`Node not found: ${JSON.stringify(name)}`);
    }
    return new DazNode(this.client, { value: name, kind: "name" });
  }

  /** Find a scene node by its user-visible label. Anchored to the internal *name*, so it stays stable if the label later changes. */
  async findNodeByLabel(label: string): Promise<DazNode> {
    const exists = ScriptBuilder.iife(`return !!Scene.findNodeByLabel(${ScriptBuilder.escapeString(label)});`);
    if (!(await this.client.execute(exists)).value) {
      throw new NodeNotFoundError(`Node with label not found: ${JSON.stringify(label)}`);
    }
    return new DazNode(this.client, { value: label, kind: "label" });
  }

  async numNodes(): Promise<number> {
    return ((await this.client.execute(ScriptBuilder.iife("return Scene.getNumNodes();"))).value as number) ?? 0;
  }

  // ---------------------------------------------------------------------
  // Camera factories
  // ---------------------------------------------------------------------

  async cameras(): Promise<DazCamera[]> {
    const script = ScriptBuilder.iife(
      "var names = []; for (var i = 0; i < Scene.getNumCameras(); i++) { names.push(Scene.getCamera(i).getName()); } return names;",
    );
    const names = ((await this.client.execute(script)).value as string[]) ?? [];
    return names.map((n) => new DazCamera(this.client, { value: n, kind: "name" }));
  }

  /** Find a camera by its user-visible label (same value accepted by `render()`'s `camera` parameter in Phase 3). */
  async findCameraByLabel(label: string): Promise<DazCamera> {
    const exists = ScriptBuilder.iife(`return !!Scene.findCameraByLabel(${ScriptBuilder.escapeString(label)});`);
    if (!(await this.client.execute(exists)).value) {
      throw new NodeNotFoundError(`Camera with label not found: ${JSON.stringify(label)}`);
    }
    return new DazCamera(this.client, { value: label, kind: "label" });
  }

  /** Create a new basic camera node and add it to the scene. `name` omitted → DAZ Studio assigns its default (de-duplicated) name. */
  async createCamera(name?: string): Promise<DazCamera> {
    const nameExpr = name !== undefined ? ScriptBuilder.escapeString(name) : "null";
    const script = ScriptBuilder.iife(`
            var cam = new DzBasicCamera();
            if (${nameExpr} !== null) cam.setName(${nameExpr});
            Scene.addNode(cam);
            return cam.getName();
        `);
    const createdName = (await this.client.execute(script)).value as string;
    return new DazCamera(this.client, { value: createdName, kind: "name" });
  }

  // ---------------------------------------------------------------------
  // Light factories
  // ---------------------------------------------------------------------

  async lights(): Promise<DazLight[]> {
    const script = ScriptBuilder.iife(
      "var names = []; for (var i = 0; i < Scene.getNumLights(); i++) { names.push(Scene.getLight(i).getName()); } return names;",
    );
    const names = ((await this.client.execute(script)).value as string[]) ?? [];
    return names.map((n) => new DazLight(this.client, { value: n, kind: "name" }));
  }

  /** Create a new light node (`"spot"`/`"point"`/`"distant"`) and add it to the scene. */
  async createLight(lightType: "spot" | "point" | "distant", name?: string): Promise<DazLight> {
    const className = LIGHT_TYPE_CLASSES[lightType];
    if (className === undefined) {
      throw new Error(`Unknown light_type ${JSON.stringify(lightType)}; expected one of ${JSON.stringify(Object.keys(LIGHT_TYPE_CLASSES).sort())}`);
    }
    const nameExpr = name !== undefined ? ScriptBuilder.escapeString(name) : "null";
    const script = ScriptBuilder.iife(`
            var light = new ${className}();
            if (${nameExpr} !== null) light.setName(${nameExpr});
            Scene.addNode(light);
            return light.getName();
        `);
    const createdName = (await this.client.execute(script)).value as string;
    return new DazLight(this.client, { value: createdName, kind: "name" });
  }

  async findLightByLabel(label: string): Promise<DazLight> {
    const exists = ScriptBuilder.iife(`return !!Scene.findLightByLabel(${ScriptBuilder.escapeString(label)});`);
    if (!(await this.client.execute(exists)).value) {
      throw new NodeNotFoundError(`Light with label not found: ${JSON.stringify(label)}`);
    }
    return new DazLight(this.client, { value: label, kind: "label" });
  }

  // ---------------------------------------------------------------------
  // Skeleton factories
  // ---------------------------------------------------------------------

  async skeletons(): Promise<DazSkeleton[]> {
    const script = ScriptBuilder.iife(
      "var names = []; var skels = Scene.getSkeletonList(); for (var i = 0; i < skels.length; i++) { names.push(skels[i].getName()); } return names;",
    );
    const names = ((await this.client.execute(script)).value as string[]) ?? [];
    return names.map((n) => new DazSkeleton(this.client, { value: n, kind: "name" }));
  }

  /**
   * Find a skeleton by internal name, retrying `Scene.getSkeletonList()` up
   * to `retryAttempts` times (default 3, `retryDelay * attemptNumber`
   * seconds apart, default base 0.15s) — `getSkeletonList()` has been
   * observed to transiently omit a present skeleton under main-thread load
   * (daz-script-server-xtkd); a momentary miss is retried rather than
   * immediately raised. Pass `retryAttempts: 1` to disable retrying.
   */
  async findSkeleton(name: string, opts: { retryAttempts?: number; retryDelay?: number } = {}): Promise<DazSkeleton> {
    const { retryAttempts = 3, retryDelay = 0.15 } = opts;
    const lookup = ScriptBuilder.iife(`
            var skels = Scene.getSkeletonList();
            for (var i = 0; i < skels.length; i++) {
                if (skels[i].getName() === ${ScriptBuilder.escapeString(name)}) return true;
            }
            return false;
        `);
    let found = false;
    for (let attempt = 0; attempt < retryAttempts; attempt++) {
      if ((await this.client.execute(lookup)).value) {
        found = true;
        break;
      }
      if (attempt < retryAttempts - 1) {
        await sleep(retryDelay * (attempt + 1) * 1000);
      }
    }
    if (!found) {
      const hint = ScriptBuilder.iife(`
                var info = [];
                var skels = Scene.getSkeletonList();
                for (var i = 0; i < skels.length; i++) {
                    info.push(skels[i].getName() + "|" + skels[i].getLabel());
                }
                return info;
            `);
      const pairs = ((await this.client.execute(hint)).value as string[]) ?? [];
      if (pairs.length > 0) {
        const available = pairs
          .map((entry) => {
            const [n, l] = entry.split("|");
            return `${JSON.stringify(n)} (label: ${JSON.stringify(l)})`;
          })
          .join(", ");
        throw new NodeNotFoundError(
          `Skeleton not found: ${JSON.stringify(name)}. Available skeletons: ${available}. ` +
            `Tip: use findSkeletonByLabel() to search by the Scene-panel label.`,
        );
      }
      throw new NodeNotFoundError(`Skeleton not found: ${JSON.stringify(name)} (no skeletons in scene).`);
    }
    return new DazSkeleton(this.client, { value: name, kind: "name" });
  }

  /** Find a skeleton by its user-visible label. Kept as `kind: "label"` — same-asset figures share an internal name, so name-based lookup would collapse distinct figures into one. */
  async findSkeletonByLabel(label: string): Promise<DazSkeleton> {
    const exists = ScriptBuilder.iife(`return !!Scene.findSkeletonByLabel(${ScriptBuilder.escapeString(label)});`);
    if (!(await this.client.execute(exists)).value) {
      throw new NodeNotFoundError(`Skeleton with label not found: ${JSON.stringify(label)}`);
    }
    return new DazSkeleton(this.client, { value: label, kind: "label" });
  }

  async numSkeletons(): Promise<number> {
    return ((await this.client.execute(ScriptBuilder.iife("return Scene.getNumSkeletons();"))).value as number) ?? 0;
  }

  // ---------------------------------------------------------------------
  // Selection
  // ---------------------------------------------------------------------

  async selectedNodes(): Promise<DazNode[]> {
    const script = ScriptBuilder.iife(`
            var nodes = Scene.getSelectedNodeList();
            var names = [];
            for (var i = 0; i < nodes.length; i++) {
                names.push(nodes[i].getName());
            }
            return names;
        `);
    const names = ((await this.client.execute(script)).value as string[]) ?? [];
    return names.map((n) => new DazNode(this.client, { value: n, kind: "name" }));
  }

  async primarySelection(): Promise<DazNode | null> {
    const name = (await this.client.execute(ScriptBuilder.iife("var n = Scene.getPrimarySelection(); return n ? n.getName() : null;")))
      .value as string | null;
    if (name === null) return null;
    return new DazNode(this.client, { value: name, kind: "name" });
  }

  async setPrimarySelection(node: DazNode): Promise<void> {
    const findExpr = ScriptBuilder.findNodeExpr(node.identifier);
    await this.client.execute(ScriptBuilder.iife(`Scene.setPrimarySelection(${findExpr});`));
  }

  async selectAll(on = true): Promise<void> {
    await this.client.execute(ScriptBuilder.iife(`Scene.selectAllNodes(${ScriptBuilder.serializeArg(on)});`));
  }

  // ---------------------------------------------------------------------
  // Bulk scene snapshots
  /**
   * Prepare and apply a multi-figure interaction recipe (e.g. from
   * `buildHugRecipe`) to this scene: rig profiles come from one
   * `sceneSnapshot()` call unless `opts.rigProfiles` is given, figures are
   * staged toward their contact points, and `opts.alignLimbTargets` runs the
   * IK pass. See `applyInteractionRecipeToScene`.
   */
  async applyInteractionRecipe(recipe: InteractionRecipe, opts: ApplyInteractionRecipeOptions = {}): Promise<PreparedInteractionResult> {
    return applyInteractionRecipeToScene(this, recipe, opts);
  }

  // ---------------------------------------------------------------------

  /**
   * Full skeleton and bone metadata for the scene in one HTTP call. Each
   * entry has `name`, `label`, `position` (the figure node's world position)
   * and `bones`.
   * @param skeletonLabels Optional subset of skeleton names/labels to include; omit to return every skeleton.
   */
  async sceneSnapshot(skeletonLabels?: string[]): Promise<Array<Record<string, unknown>>> {
    const filterJs = skeletonLabels !== undefined ? ScriptBuilder.serializeArg(skeletonLabels) : "null";
    const script = ScriptBuilder.iife(`
            var _filter = ${filterJs};
            var _skels = Scene.getSkeletonList();
            var _result = [];
            for (var _s = 0; _s < _skels.length; _s++) {
                var _skel = _skels[_s];
                if (_filter !== null) {
                    var _found = false;
                    for (var _f = 0; _f < _filter.length; _f++) {
                        if (_filter[_f] === _skel.getName() || _filter[_f] === _skel.getLabel()) {
                            _found = true; break;
                        }
                    }
                    if (!_found) continue;
                }
                var _bones = _skel.getAllBones();
                var _boneList = [];
                for (var _i = 0; _i < _bones.length; _i++) {
                    var _b = _bones[_i];
                    var _parent = _b.getNodeParent();
                    var _parentName = null;
                    if (_parent && _parent.className && _parent.className() === "DzBone") {
                        _parentName = _parent.getName();
                    }
                    var _lpos = _b.getLocalPos();
                    var _wpos = _b.getWSPos();
                    _boneList.push({
                        name: _b.getName(),
                        label: _b.getLabel(),
                        parent_name: _parentName,
                        rotation_order: _b.getRotationOrder(),
                        local_position: {x: _lpos.x, y: _lpos.y, z: _lpos.z},
                        world_position: {x: _wpos.x, y: _wpos.y, z: _wpos.z},
                        local_euler: {
                            x: _b.getXRotControl().getValue(),
                            y: _b.getYRotControl().getValue(),
                            z: _b.getZRotControl().getValue()
                        }
                    });
                }
                var _spos = _skel.getWSPos();
                _result.push({
                    name: _skel.getName(),
                    label: _skel.getLabel(),
                    position: {x: _spos.x, y: _spos.y, z: _spos.z},
                    bones: _boneList
                });
            }
            return _result;
        `);
    return ((await this.client.execute(script)).value as Array<Record<string, unknown>>) ?? [];
  }

  /** World-space transforms (`name`/`label`/`position`/`rotation`/`visible`) for every node, in one HTTP call. */
  async allNodeTransforms(): Promise<Array<Record<string, unknown>>> {
    const script = ScriptBuilder.iife(`
            var result = [];
            for (var i = 0; i < Scene.getNumNodes(); i++) {
                var n = Scene.getNode(i);
                var pos = n.getWSPos();
                var rot = n.getWSRot();
                result.push({
                    name: n.getName(),
                    label: n.getLabel(),
                    position: [pos.x, pos.y, pos.z],
                    rotation: [rot.x, rot.y, rot.z],
                    visible: n.isVisible()
                });
            }
            return result;
        `);
    return ((await this.client.execute(script)).value as Array<Record<string, unknown>>) ?? [];
  }

  /** Full scene hierarchy as nested `{name, label, children}` dicts, one entry per root-level node. */
  async nodeTree(): Promise<Array<Record<string, unknown>>> {
    const script = ScriptBuilder.iife(`
            function nodeToDict(n) {
                var children = [];
                for (var i = 0; i < n.getNumNodeChildren(); i++) {
                    children.push(nodeToDict(n.getNodeChild(i)));
                }
                return {name: n.getName(), label: n.getLabel(), children: children};
            }
            var roots = [];
            for (var i = 0; i < Scene.getNumNodes(); i++) {
                var n = Scene.getNode(i);
                if (!n.getNodeParent()) roots.push(nodeToDict(n));
            }
            return roots;
        `);
    return ((await this.client.execute(script)).value as Array<Record<string, unknown>>) ?? [];
  }

  /**
   * Descendant tree rooted at a single node (searched by label first, then internal name), with an optional recursion-depth limit.
   * @throws NodeNotFoundError if `root` cannot be found.
   */
  async nodeHierarchy(opts: { root?: string; maxDepth?: number } = {}): Promise<{
    node: string;
    hierarchy: Record<string, unknown> | null;
    totalDescendants: number;
  }> {
    const rootJson = opts.root !== undefined ? ScriptBuilder.escapeString(opts.root) : "null";
    const depthJs = opts.maxDepth ? ScriptBuilder.serializeArg(Math.trunc(opts.maxDepth)) : "0";
    const script = ScriptBuilder.iife(`
            var _rootLabel = ${rootJson};
            var _node = Scene.findNodeByLabel(_rootLabel);
            if (!_node) _node = Scene.findNode(_rootLabel);
            if (!_node) return null;

            var _maxDepth = ${depthJs};
            var _totalDescendants = 0;

            function _build(n, depth) {
                if (_maxDepth > 0 && depth >= _maxDepth) return null;
                var info = {label: n.getLabel(), name: n.getName(), type: n.className()};
                var children = [];
                for (var i = 0; i < n.getNumNodeChildren(); i++) {
                    _totalDescendants++;
                    var childInfo = _build(n.getNodeChild(i), depth + 1);
                    if (childInfo) children.push(childInfo);
                }
                if (children.length > 0) info.children = children;
                return info;
            }

            var hierarchy = _build(_node, 0);
            return {node: _node.getLabel(), hierarchy: hierarchy, total_descendants: _totalDescendants};
        `);
    const result = (await this.client.execute(script)).value as
      | { node: string; hierarchy: Record<string, unknown> | null; total_descendants: number }
      | null;
    if (result === null) {
      throw new NodeNotFoundError(`Node not found: ${JSON.stringify(opts.root)}`);
    }
    return { node: result.node, hierarchy: result.hierarchy, totalDescendants: result.total_descendants };
  }

  /** Lightweight top-level snapshot: root-level figures, cameras, lights, scene file, and primary selection. Follower figures (parented under another figure) are excluded from `figures`. */
  async overview(): Promise<Record<string, unknown>> {
    const script = ScriptBuilder.iife(`
            var figures = [];
            for (var i = 0; i < Scene.getNumSkeletons(); i++) {
                var s = Scene.getSkeleton(i);
                var parent = s.getNodeParent();
                if (parent && parent.inherits("DzFigure")) continue;
                figures.push({name: s.getName(), label: s.getLabel(), type: s.className()});
            }
            var cameras = [];
            for (var i = 0; i < Scene.getNumCameras(); i++) {
                var c = Scene.getCamera(i);
                cameras.push({name: c.getName(), label: c.getLabel()});
            }
            var lights = [];
            for (var i = 0; i < Scene.getNumLights(); i++) {
                var l = Scene.getLight(i);
                lights.push({name: l.getName(), label: l.getLabel(), type: l.className()});
            }
            var sel = Scene.getPrimarySelection();
            return {
                scene_file: Scene.getFilename(),
                selected_node: sel ? sel.getLabel() : null,
                figures: figures,
                cameras: cameras,
                lights: lights,
                total_nodes: Scene.getNumNodes()
            };
        `);
    return (
      (await this.client.execute(script)).value as Record<string, unknown> | null
    ) ?? { scene_file: "", selected_node: null, figures: [], cameras: [], lights: [], total_nodes: 0 };
  }

  // ---------------------------------------------------------------------
  // I/O, playback, undo, dForce
  // ---------------------------------------------------------------------

  private async exportViaNativeExporter(exporterClass: string, path: string, overrides: Record<string, unknown>): Promise<void> {
    const settingsCalls: string[] = [];
    for (const [key, value] of Object.entries(overrides)) {
      const jsKey = ScriptBuilder.escapeString(key);
      if (typeof value === "boolean") {
        settingsCalls.push(`settings.setBoolValue(${jsKey}, ${ScriptBuilder.serializeArg(value)});`);
      } else if (Number.isInteger(value)) {
        settingsCalls.push(`settings.setIntValue(${jsKey}, ${ScriptBuilder.serializeArg(value)});`);
      } else if (typeof value === "number") {
        settingsCalls.push(`settings.setFloatValue(${jsKey}, ${ScriptBuilder.serializeArg(value)});`);
      } else {
        settingsCalls.push(`settings.setStringValue(${jsKey}, ${ScriptBuilder.escapeString(String(value))});`);
      }
    }
    const script = ScriptBuilder.iife(`
            var mgr = App.getExportMgr();
            var exp = mgr.findExporterByClassName(${ScriptBuilder.escapeString(exporterClass)});
            if (!exp) return;
            var settings = new DzFileIOSettings();
            exp.getDefaultOptions(settings);
            ${settingsCalls.join(" ")}
            exp.writeFile(${ScriptBuilder.escapeString(path)}, settings);
        `);
    await this.client.execute(script);
  }

  /** Load a scene file (merge mode — does not clear the existing scene). `path` is an absolute path on the server host. */
  async load(path: string): Promise<void> {
    await this.client.execute(ScriptBuilder.iife(`Scene.loadScene(${ScriptBuilder.escapeString(path)}, 0);`));
  }

  /** Save the scene to `path` (absolute path on the server host). */
  async save(path: string): Promise<void> {
    await this.client.execute(ScriptBuilder.iife(`Scene.saveScene(${ScriptBuilder.escapeString(path)});`));
  }

  /** Save a copy of the scene without changing its current file or dirty state. See `DazClient.sceneSaveCopy` for the copy-vs-serialize tradeoff. */
  async saveCopy(path: string): Promise<Record<string, unknown>> {
    return this.client.sceneSaveCopy(path);
  }

  /** Export the scene to FBX via DAZ Studio's built-in `DzFbxExporter` (synchronous — no async job to poll). */
  async exportFbx(
    path: string,
    opts: {
      selectedOnly?: boolean;
      includeFigures?: boolean;
      includeProps?: boolean;
      includeLights?: boolean;
      includeCameras?: boolean;
      includeAnimations?: boolean;
      embedTextures?: boolean;
      options?: Record<string, unknown>;
    } = {},
  ): Promise<void> {
    const overrides: Record<string, unknown> = {
      IncludeSelectedOnly: opts.selectedOnly ?? false,
      IncludeFigures: opts.includeFigures ?? true,
      IncludeProps: opts.includeProps ?? false,
      IncludeLights: opts.includeLights ?? false,
      IncludeCameras: opts.includeCameras ?? false,
      IncludeAnimations: opts.includeAnimations ?? false,
      EmbedTextures: opts.embedTextures ?? true,
      ...opts.options,
      RunSilent: 1,
    };
    await this.exportViaNativeExporter("DzFbxExporter", path, overrides);
  }

  /** Export the scene to OBJ via DAZ Studio's built-in `DzObjExporter` (synchronous, see {@link exportFbx}). */
  async exportObj(
    path: string,
    opts: {
      selectedOnly?: boolean;
      ignoreInvisible?: boolean;
      includeNormals?: boolean;
      collectMaps?: boolean;
      options?: Record<string, unknown>;
    } = {},
  ): Promise<void> {
    const overrides: Record<string, unknown> = {
      SelectedOnly: opts.selectedOnly ?? false,
      IgnoreInvisible: opts.ignoreInvisible ?? true,
      WriteVN: opts.includeNormals ?? false,
      CollectMaps: opts.collectMaps ?? false,
      ...opts.options,
      RunSilent: 1,
    };
    await this.exportViaNativeExporter("DzObjExporter", path, overrides);
  }

  async filename(): Promise<string> {
    return ((await this.client.execute(ScriptBuilder.iife("return Scene.getFilename();"))).value as string) ?? "";
  }

  async needsSave(): Promise<boolean> {
    return Boolean((await this.client.execute(ScriptBuilder.iife("return Scene.needsSave();"))).value);
  }

  /** Playback range as `{start, end}` in frames. */
  async playRange(): Promise<{ start: number; end: number }> {
    const script = ScriptBuilder.iife(
      "var r = Scene.getPlayRange(); var step = Scene.getTimeStep(); return {start: Math.round(r.start / step), end: Math.round(r.end / step)};",
    );
    return ((await this.client.execute(script)).value as { start: number; end: number }) ?? { start: 0, end: 0 };
  }

  async setPlayRange(start: number, end: number): Promise<void> {
    const script = ScriptBuilder.iife(
      `var step = Scene.getTimeStep();Scene.setPlayRange(new DzTimeRange(${ScriptBuilder.serializeArg(
        Math.trunc(start),
      )} * step, ${ScriptBuilder.serializeArg(Math.trunc(end))} * step));`,
    );
    await this.client.execute(script);
  }

  /** Animation range as `{start, end}` in frames. */
  async animRange(): Promise<{ start: number; end: number }> {
    const script = ScriptBuilder.iife(
      "var r = Scene.getAnimRange(); var step = Scene.getTimeStep(); return {start: Math.round(r.start / step), end: Math.round(r.end / step)};",
    );
    return ((await this.client.execute(script)).value as { start: number; end: number }) ?? { start: 0, end: 0 };
  }

  async setAnimRange(start: number, end: number): Promise<void> {
    const script = ScriptBuilder.iife(
      `var step = Scene.getTimeStep();Scene.setAnimRange(new DzTimeRange(${ScriptBuilder.serializeArg(
        Math.trunc(start),
      )} * step, ${ScriptBuilder.serializeArg(Math.trunc(end))} * step));`,
    );
    await this.client.execute(script);
  }

  async isPlaying(): Promise<boolean> {
    return Boolean((await this.client.execute(ScriptBuilder.iife("return Scene.isPlaying();"))).value);
  }

  async loopPlayback(on: boolean): Promise<void> {
    await this.client.execute(ScriptBuilder.iife(`Scene.loopPlayback(${ScriptBuilder.serializeArg(on)});`));
  }

  /**
   * The state of DAZ Studio's global undo stack: whether undo/redo are
   * available, the captions Edit > Undo and Edit > Redo show, and how many
   * steps each way are on the stack. Changes nothing.
   */
  async undoStatus(): Promise<UndoStatus> {
    const { status } = await stepUndoStack(this.client, 0, false);
    return status ?? { canUndo: false, canRedo: false, undoCaption: null, redoCaption: null, undoSteps: null, redoSteps: null };
  }

  /**
   * Step back `steps` levels (default 1) in DAZ Studio's undo stack, as
   * Ctrl+Z / Edit > Undo does; stops early when there is nothing left to
   * undo. This steps the *global* stack — use {@link undo} to group a series
   * of changes instead.
   *
   * @returns The captions of the steps undone, most recent first (fewer than
   *   `steps` when the stack ran out). See {@link undoStatus} for what is left.
   * @throws Error if `steps` is not a non-negative integer.
   */
  async undoLast(steps = 1): Promise<string[]> {
    return (await stepUndoStack(this.client, steps, false)).done;
  }

  /**
   * Step forward `steps` levels (default 1) in DAZ Studio's undo stack, as
   * Ctrl+Y / Edit > Redo does; stops early when there is nothing left to redo.
   *
   * @returns The captions of the steps redone, in the order redone.
   * @throws Error if `steps` is not a non-negative integer.
   */
  async redoLast(steps = 1): Promise<string[]> {
    return (await stepUndoStack(this.client, steps, true)).done;
  }

  async isSimulating(): Promise<boolean> {
    return Boolean((await this.client.execute(ScriptBuilder.iife("return App.getSimulationMgr().isSimulating();"))).value);
  }

  /**
   * Discard all cached dForce simulation data for the active engine.
   * Returns `false` without touching the engine when no node has a dForce
   * modifier: `clearSimulation()` then pops a modal "No objects to clear"
   * dialog that blocks DAZ Studio until someone clicks OK. `true` after clearing.
   */
  async clearDforceSimulation(): Promise<boolean> {
    const script = ScriptBuilder.iife(
      HAS_DFORCE_JS +
        `
            if (!hasDForceNodes()) return false;
            App.getSimulationMgr().clearSimulation();
            return true;
        `,
    );
    return Boolean((await this.client.execute(script)).value);
  }

  /**
   * Run a dForce simulation. `nodes` omitted simulates the whole scene via
   * `DzSimulationMgr.simulate()` (follows the configured Simulation
   * Settings frame range); `nodes` provided runs `customSimulate()` on
   * that subset via the active engine.
   * @param wait When `true` (default), block (via the async execute-and-poll endpoint, since dForce runs can take minutes) until finished, returning `null`. When `false`, submit and return the `requestId` immediately.
   * @throws ScriptRuntimeError if the simulation engine reports an error (only when `wait` is `true`):
   *   Studio's message and code, or "no dForce-enabled nodes in the scene" for a whole-scene run with none.
   */
  async runDforceSimulation(nodes?: DazNode[], opts: { wait?: boolean; timeout?: number } = {}): Promise<string | null> {
    const { wait = true, timeout = 300.0 } = opts;
    let body: string;
    if (nodes && nodes.length > 0) {
      const nodeExprs = nodes.map((n) => ScriptBuilder.findNodeExpr(n.identifier)).join(",");
      body = `
                var mgr = App.getSimulationMgr();
                var engine = mgr.getActiveSimulationEngine();
                if (!engine) return {"error": "no_active_engine"};
                return dzErrorResult(engine.customSimulate([${nodeExprs}]));
            `;
    } else {
      body = `
                var mgr = App.getSimulationMgr();
                if (!hasDForceNodes()) return {"error": "no dForce-enabled nodes in the scene", "code": -1};
                return dzErrorResult(mgr.simulate());
            `;
    }
    const script = ScriptBuilder.iife(HAS_DFORCE_JS + DZ_ERROR_RESULT_JS + body);

    if (!wait) {
      return this.client.executeAsyncSubmit(script);
    }

    const result = await executeLong(this.client, script, undefined, { timeoutMs: timeout * 1000 });
    const data = (result.value as { error: string | null } | null) ?? { error: null };
    if (data.error) {
      throw new ScriptRuntimeError(`dForce simulation failed: ${data.error}`);
    }
    return null;
  }

  async frame(): Promise<number> {
    return ((await this.client.execute(ScriptBuilder.iife("return Scene.getFrame();"))).value as number) ?? 0;
  }

  async setFrame(frame: number): Promise<void> {
    await this.client.execute(ScriptBuilder.iife(`Scene.setFrame(${ScriptBuilder.serializeArg(Math.trunc(frame))});`));
  }

  /**
   * Run `fn` with all its changes grouped into a single undo step labeled
   * `label` (see {@link withUndo}). TS equivalent of dazpy's
   * `with scene.undo(label): ...` context manager.
   *
   * Changes inside `fn` are queued and sent as one script when `fn`
   * returns, so their results are not available until then. See
   * {@link UndoGroup} for details.
   */
  async undo<T>(label: string, fn: () => Promise<T>): Promise<T> {
    return withUndo(this.client, label, fn);
  }
}
