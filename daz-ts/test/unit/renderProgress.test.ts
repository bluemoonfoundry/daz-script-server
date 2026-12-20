import { afterEach, describe, expect, it, vi } from "vitest";
import { DazClient } from "../../src/client.js";
import { render } from "../../src/renderApi.js";
import type { RenderProgress } from "../../src/index.js";
import { jsonResponse } from "../helpers.js";

function sseBodyStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

afterEach(() => vi.unstubAllGlobals());

async function run(events: string[], onProgress: (d: RenderProgress) => void): Promise<void> {
  const fetchMock = vi.fn();
  fetchMock.mockResolvedValueOnce(jsonResponse({ request_id: "r1", status: "queued" }));
  fetchMock.mockResolvedValueOnce(
    new Response(
      sseBodyStream([...events, 'event: complete\ndata: {"output_path":"o.png","file_size_bytes":1,"duration_ms":1}\n\n']),
      { status: 200 },
    ),
  );
  vi.stubGlobal("fetch", fetchMock);
  await render(new DazClient({ token: "" }), "o.png", { onProgress });
}

describe("RenderProgress typing", () => {
  it("delivers the Iray fields typed", async () => {
    const got: RenderProgress[] = [];
    await run(
      ['event: progress\ndata: {"request_id":"r1","percent":55,"phase":"rendering","iteration":110,"elapsed_s":12.5,"converged_percent":40}\n\n'],
      (d) => {
        const it: number | undefined = d.iteration;
        const ph: string | undefined = d.phase;
        expect(it).toBe(110);
        expect(ph).toBe("rendering");
        got.push(d);
      },
    );
    expect(got).toHaveLength(1);
    expect(got[0].elapsed_s).toBe(12.5);
    expect(got[0].converged_percent).toBe(40);
  });

  it("still delivers events without the new fields", async () => {
    const got: RenderProgress[] = [];
    await run(['event: progress\ndata: {"request_id":"r1","percent":0}\n\n'], (d) => got.push(d));
    expect(got).toEqual([{ request_id: "r1", percent: 0 }]);
    expect(got[0].iteration).toBeUndefined();
  });

  it("accepts a Record<string, unknown> callback", async () => {
    const cb = (_d: Record<string, unknown>): void => {};
    await run(['event: progress\ndata: {"request_id":"r1","percent":0}\n\n'], cb);
  });
});
