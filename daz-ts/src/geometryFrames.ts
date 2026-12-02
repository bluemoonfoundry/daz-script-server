/**
 * Request builder and parser for the binary DZGF payload of
 * `POST /geometry/frames` (see openapi.yaml). Mirrors dazpy's
 * `_geometry_frames.py`.
 */
import { DazError } from "./exceptions.js";

export type Point = [number, number, number];

/**
 * One override channel: a float property on a bone, a scene node or the
 * figure itself, or a morph on the figure. Names match first, then labels.
 */
export type GeometryChannel =
  | { morph: string }
  | { property: string }
  | { bone: string; property: string }
  | { node: string; property: string };

export interface GeometryFramesOptions {
  /** Figure name or label. Default: the first figure. */
  node?: string;
  /** Vertex subset to return. */
  indices?: number[];
  /** Surface names whose vertices are added to the subset. */
  surfaces?: string[];
  /** Bones whose world-space origins are returned per frame. */
  bones?: string[];
  /** `"base"` (default) or `"current"`. */
  resolution?: "base" | "current";
  /** `false` skips the final Scene update. Default `true`. */
  sceneUpdate?: boolean;
  /** Override channels; requires `values`. */
  channels?: GeometryChannel[];
  /**
   * Override sets, one row per set with one number per channel. Each frame
   * is evaluated once per set and every channel is restored afterwards; the
   * result is then per set (`result.sets[i]`).
   */
  values?: number[][];
  /**
   * `false` returns bone origins only and skips the mesh deformation, for
   * pure bone IK. Needs `bones`; not with `indices`/`surfaces`. Default `true`.
   */
  vertices?: boolean;
  /** HTTP timeout for this call in ms; defaults to the client's. */
  timeoutMs?: number;
}

export interface GeometryFrames {
  /** Frame numbers, in evaluation order. */
  frames: number[];
  /** `vertices[f][v]`: vertex v at frames[f]. Empty when `sets` is set. */
  vertices: Point[][];
  /** `bones[f][b]`: world-space origin of boneNames[b] at frames[f]. Empty when `sets` is set. */
  bones: Point[][];
  boneNames: string[];
  /** Mesh vertex index of each returned vertex when a subset was requested. */
  indices: number[] | null;
  /**
   * With channel overrides (DZGF v2): one GeometryFrames per override set,
   * in `values` row order. Undefined otherwise.
   */
  sets?: GeometryFrames[];
  /** With channel overrides: restores the server couldn't verify. Should be 0. */
  restoreMismatches: number;
}

const HEADER_BYTES = 32;
const FLAG_INDICES = 0x1;
const FLAG_SETS = 0x2;

function badPayload(msg: string): DazError {
  return new DazError(`Invalid DZGF payload: ${msg}`);
}

function isChannel(c: unknown): c is GeometryChannel {
  if (typeof c !== "object" || c === null || Array.isArray(c)) return false;
  const keys = Object.keys(c).sort().join(",");
  if (!["morph", "property", "bone,property", "node,property"].includes(keys)) return false;
  return Object.values(c).every((v) => typeof v === "string" && v !== "");
}

/** Request body for `POST /geometry/frames`; throws on invalid arguments. */
export function buildGeometryFramesPayload(frames: number[], opts: GeometryFramesOptions = {}): Record<string, unknown> {
  const fr = frames.map((f) => Math.trunc(Number(f)));
  if (fr.length === 0) throw new Error("frames must contain at least one frame number");
  const resolution = opts.resolution ?? "base";
  if (resolution !== "base" && resolution !== "current") {
    throw new Error(`resolution must be 'base' or 'current', got ${String(resolution)}`);
  }
  const payload: Record<string, unknown> = { frames: fr };
  if (opts.node !== undefined) payload.node = opts.node;
  if (opts.indices !== undefined) payload.indices = opts.indices.map((i) => Math.trunc(Number(i)));
  if (opts.surfaces !== undefined) payload.surfaces = [...opts.surfaces];
  if (opts.bones !== undefined) payload.bones = [...opts.bones];
  if (resolution !== "base") payload.resolution = resolution;
  if (opts.sceneUpdate === false) payload.sceneUpdate = false;
  if (opts.vertices === false) {
    if (!opts.bones || opts.bones.length === 0) throw new Error("vertices: false needs bones");
    if (opts.indices !== undefined || opts.surfaces !== undefined) {
      throw new Error("indices/surfaces need vertices: true");
    }
    payload.vertices = false;
  }
  if ((opts.channels === undefined) !== (opts.values === undefined)) {
    throw new Error("channels and values must be given together");
  }
  if (opts.channels !== undefined && opts.values !== undefined) {
    if (opts.channels.length === 0 || opts.values.length === 0) {
      throw new Error("channels and values must not be empty");
    }
    for (const c of opts.channels) {
      if (!isChannel(c)) {
        throw new Error(
          `channel must be {morph}, {property}, {bone, property} or {node, property} with non-empty strings, got ${JSON.stringify(c)}`,
        );
      }
    }
    opts.values.forEach((row, i) => {
      if (row.length !== opts.channels!.length) {
        throw new Error(`values[${i}] has ${row.length} entries, expected ${opts.channels!.length}`);
      }
      if (!row.every((v) => typeof v === "number" && Number.isFinite(v))) {
        throw new Error(`values[${i}]: not a finite number`);
      }
    });
    payload.channels = opts.channels.map((c) => ({ ...c }));
    payload.values = opts.values.map((row) => [...row]);
  }
  return payload;
}

/** Decode a DZGF payload (v1, or v2 with override sets). */
export function parseGeometryFrames(data: ArrayBuffer | Uint8Array, boneNames?: string[]): GeometryFrames {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  if (bytes.byteLength < HEADER_BYTES) {
    throw badPayload(`${bytes.byteLength} bytes is shorter than the ${HEADER_BYTES}-byte header`);
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const magic = String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3]);
  if (magic !== "DZGF") throw badPayload(`magic ${JSON.stringify(magic)}, expected "DZGF"`);
  const u32 = (off: number) => view.getUint32(off, true);
  const version = u32(4);
  const nFrames = u32(8);
  const nVerts = u32(12);
  const nBones = u32(16);
  const flags = u32(20);
  const nSets = u32(24);
  const mismatches = u32(28);
  if (version !== 1 && version !== 2) throw badPayload(`unsupported version ${version}`);
  const hasSets = (flags & FLAG_SETS) !== 0;
  if ((version === 2) !== hasSets || (hasSets && nSets < 1)) {
    throw badPayload(`version ${version} with flags 0x${flags.toString(16)} and ${nSets} sets`);
  }
  const evals = hasSets ? nSets : 1;
  const hasIndices = (flags & FLAG_INDICES) !== 0;
  const expected =
    HEADER_BYTES + 4 * nFrames + (hasIndices ? 4 * nVerts : 0) + 12 * nFrames * evals * (nVerts + nBones);
  if (bytes.byteLength !== expected) throw badPayload(`${bytes.byteLength} bytes, header implies ${expected}`);
  if (boneNames !== undefined && boneNames.length !== nBones) {
    throw badPayload(`${nBones} bones in payload, ${boneNames.length} requested`);
  }

  let off = HEADER_BYTES;
  const frames: number[] = [];
  for (let i = 0; i < nFrames; i++, off += 4) frames.push(view.getInt32(off, true));
  let indices: number[] | null = null;
  if (hasIndices) {
    indices = [];
    for (let i = 0; i < nVerts; i++, off += 4) indices.push(u32(off));
  }
  const points = (count: number): Point[] => {
    const out: Point[] = [];
    for (let i = 0; i < count; i++, off += 12) {
      out.push([view.getFloat32(off, true), view.getFloat32(off + 4, true), view.getFloat32(off + 8, true)]);
    }
    return out;
  };
  // Frame-major: verts[frame][set][vert], then bones likewise.
  const vertices: Point[][][] = Array.from({ length: evals }, () => []);
  for (let f = 0; f < nFrames; f++) for (let s = 0; s < evals; s++) vertices[s].push(points(nVerts));
  const bones: Point[][][] = Array.from({ length: evals }, () => []);
  for (let f = 0; f < nFrames; f++) for (let s = 0; s < evals; s++) bones[s].push(points(nBones));

  const names = boneNames ? [...boneNames] : [];
  if (!hasSets) {
    return { frames, vertices: vertices[0], bones: bones[0], boneNames: names, indices, restoreMismatches: 0 };
  }
  return {
    frames,
    vertices: [],
    bones: [],
    boneNames: names,
    indices,
    sets: vertices.map((v, s) => ({ frames, vertices: v, bones: bones[s], boneNames: names, indices, restoreMismatches: 0 })),
    restoreMismatches: mismatches,
  };
}
