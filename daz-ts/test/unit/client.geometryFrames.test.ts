import { afterEach, describe, expect, it, vi } from "vitest";
import { DazClient } from "../../src/client.js";
import { DazError } from "../../src/exceptions.js";
import { buildGeometryFramesPayload, parseGeometryFrames } from "../../src/geometryFrames.js";
import { jsonResponse } from "../helpers.js";

afterEach(() => vi.unstubAllGlobals());

type P = [number, number, number];

/** DZGF bytes; with numSets, verts[f]/bones[f] hold numSets * n points, set-major. */
function dzgf(
  frames: number[],
  verts: P[][],
  bones: P[][],
  o: { indices?: number[]; version?: number; numSets?: number; mismatches?: number; flags?: number } = {},
): Uint8Array {
  const evals = o.numSets || 1;
  const nVerts = verts.length ? verts[0].length / evals : 0;
  const nBones = bones.length ? bones[0].length / evals : 0;
  const flags = o.flags ?? ((o.indices ? 1 : 0) | (o.numSets ? 2 : 0));
  const pts = [...verts.flat(), ...bones.flat()];
  const size = 32 + 4 * frames.length + 4 * (o.indices?.length ?? 0) + 12 * pts.length;
  const buf = new ArrayBuffer(size);
  const v = new DataView(buf);
  [..."DZGF"].forEach((c, i) => v.setUint8(i, c.charCodeAt(0)));
  [o.version ?? 1, frames.length, nVerts, nBones, flags, o.numSets ?? 0, o.mismatches ?? 0].forEach((x, i) =>
    v.setUint32(4 + 4 * i, x, true),
  );
  let off = 32;
  for (const f of frames) (v.setInt32(off, f, true), (off += 4));
  for (const i of o.indices ?? []) (v.setUint32(off, i, true), (off += 4));
  for (const p of pts) for (const c of p) (v.setFloat32(off, c, true), (off += 4));
  return new Uint8Array(buf);
}

function binaryResponse(bytes: Uint8Array): Response {
  return new Response(bytes, { status: 200, headers: { "Content-Type": "application/octet-stream" } });
}

describe("DazClient.exportGeometryFrames", () => {
  it("posts a minimal payload and parses a v1 payload", async () => {
    const body = dzgf([0, 10], [[[0, 1, 2]], [[3, 4, 5]]], [[[10, 20, 30]], [[11, 21, 31]]]);
    const fetchMock = vi.fn().mockResolvedValue(binaryResponse(body));
    vi.stubGlobal("fetch", fetchMock);
    const gf = await new DazClient({ token: "" }).exportGeometryFrames([0, 10], { bones: ["lHand"] });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://127.0.0.1:18811/geometry/frames");
    expect(JSON.parse(init.body as string)).toEqual({ frames: [0, 10], bones: ["lHand"] });
    expect(gf.frames).toEqual([0, 10]);
    expect(gf.vertices[1]).toEqual([[3, 4, 5]]);
    expect(gf.bones[0]).toEqual([[10, 20, 30]]);
    expect(gf.indices).toBeNull();
    expect(gf.sets).toBeUndefined();
  });

  it("sends channel overrides and parses v2 per set", async () => {
    // 2 frames x 2 sets, 1 vertex, 1 bone.
    const body = dzgf(
      [0, 10],
      [[[0, 0, 0], [1, 1, 1]], [[2, 2, 2], [3, 3, 3]]],
      [[[10, 0, 0], [11, 0, 0]], [[12, 0, 0], [13, 0, 0]]],
      { version: 2, numSets: 2 },
    );
    const fetchMock = vi.fn().mockResolvedValue(binaryResponse(body));
    vi.stubGlobal("fetch", fetchMock);
    const channels = [{ bone: "lIndex2", property: "XRotate" }, { morph: "Smile" }];
    const gf = await new DazClient({ token: "" }).exportGeometryFrames([0, 10], {
      bones: ["lHand"],
      channels,
      values: [[0, 0.5], [45, 1]],
    });
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      frames: [0, 10],
      bones: ["lHand"],
      channels,
      values: [[0, 0.5], [45, 1]],
    });
    expect(gf.vertices).toEqual([]);
    expect(gf.sets).toHaveLength(2);
    expect(gf.sets![0].vertices).toEqual([[[0, 0, 0]], [[2, 2, 2]]]);
    expect(gf.sets![1].bones).toEqual([[[11, 0, 0]], [[13, 0, 0]]]);
    expect(gf.restoreMismatches).toBe(0);
  });

  it("sends vertices: false and parses a bones-only payload", async () => {
    const body = dzgf([0, 10], [[], []], [[[10, 20, 30]], [[11, 21, 31]]]);
    const fetchMock = vi.fn().mockResolvedValue(binaryResponse(body));
    vi.stubGlobal("fetch", fetchMock);
    const gf = await new DazClient({ token: "" }).exportGeometryFrames([0, 10], { bones: ["lHand"], vertices: false });
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      frames: [0, 10],
      bones: ["lHand"],
      vertices: false,
    });
    expect(gf.vertices).toEqual([[], []]);
    expect(gf.bones[1]).toEqual([[11, 21, 31]]);
  });

  it("throws DazError with the server message on HTTP 400", async () => {
    const err = { success: false, error_code: "INVALID_FIELD", error: "Invalid field", detail: "channels[0]: morph not found: X", retryable: false };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(err, 400)));
    const e = await new DazClient({ token: "" })
      .exportGeometryFrames([0], { channels: [{ morph: "X" }], values: [[1]] })
      .catch((x) => x);
    expect(e).toBeInstanceOf(DazError);
    expect(e.message).toContain("morph not found");
  });
});

describe("buildGeometryFramesPayload", () => {
  it("rejects bad override and vertices arguments", () => {
    const good = [{ property: "Scale" }];
    const bad = [
      { channels: good },
      { values: [[1]] },
      { channels: [], values: [] },
      { channels: good, values: [[1, 2]] },
      { channels: good, values: [[Number.NaN]] },
      { channels: [{ bone: "lHand" }], values: [[1]] },
      { channels: [{ morph: "" }], values: [[1]] },
      { vertices: false },
      { vertices: false, bones: [] },
      { vertices: false, bones: ["lHand"], indices: [0] },
      { vertices: false, bones: ["lHand"], surfaces: ["Face"] },
    ];
    for (const opts of bad) {
      expect(() => buildGeometryFramesPayload([0], opts as never)).toThrow();
    }
    expect(() => buildGeometryFramesPayload([])).toThrow();
  });
});

describe("parseGeometryFrames", () => {
  it("reports restore mismatches", () => {
    expect(parseGeometryFrames(dzgf([0], [[[0, 0, 0]]], [[]], { version: 2, numSets: 1, mismatches: 3 })).restoreMismatches).toBe(3);
  });

  it("rejects malformed payloads", () => {
    const good = dzgf([0], [[[0, 0, 0]]], [[]]);
    const cases = [
      good.slice(0, 10),
      good.slice(0, good.length - 4),
      dzgf([0], [[[0, 0, 0]]], [[]], { version: 3 }),
      dzgf([0], [[[0, 0, 0]]], [[]], { version: 2 }),
      dzgf([0], [[[0, 0, 0]]], [[]], { flags: 2 }),
      dzgf([0], [[[0, 0, 0]]], [[]], { version: 2, flags: 2 }),
    ];
    for (const c of cases) expect(() => parseGeometryFrames(c)).toThrow(DazError);
    expect(() => parseGeometryFrames(good, ["a"])).toThrow(DazError);
  });

  it("parses a vertex subset", () => {
    const gf = parseGeometryFrames(dzgf([5], [[[1, 2, 3]]], [[]], { indices: [42] }));
    expect(gf.indices).toEqual([42]);
  });
});
