/**
 * UndoGroup batches the execute() calls made while it is open into one script.
 *
 * DAZ Studio 4 drops an undo group left open when a script ends, so a group
 * opened and closed in separate requests records nothing. On Studio 6 the
 * global beginUndo()/acceptUndo() record nothing even inside one script.
 * UndoGroup therefore defers every execute() and sends them as one script
 * wrapped in UndoStack.beginHold() ... UndoStack.accept() (bd n4yp, port of
 * dazpy dj0n). The vm-backed tests run the generated script with stub
 * UndoStack functions.
 */
import * as vm from "node:vm";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DazClient } from "../../src/client.js";
import { UNDO_STEP_JS, UndoGroup, withUndo } from "../../src/undo.js";
import { jsonResponse } from "../helpers.js";

afterEach(() => vi.unstubAllGlobals());

function stub(result: unknown = null) {
  const fetchMock = vi
    .fn()
    .mockImplementation(() =>
      Promise.resolve(jsonResponse({ success: true, result, output: ["log"], request_id: "r1", duration_ms: 7 })),
    );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function scripts(fetchMock: ReturnType<typeof stub>): string[] {
  return fetchMock.mock.calls.map((c) => JSON.parse(c[1].body as string).script as string);
}

/** Evaluate `script` the way the server does (its completion value), with logging UndoStack stubs. */
function runScript(script: string): { calls: string[]; result?: unknown; error?: string } {
  const calls: string[] = [];
  const context = vm.createContext({
    calls,
    UndoStack: {
      beginHold: () => calls.push("begin"),
      accept: (label: string) => calls.push(`accept:${label}`),
      cancel: () => calls.push("cancel"),
    },
    getArguments: () => ["outer"],
  });
  try {
    return { calls, result: JSON.parse(JSON.stringify(vm.runInContext(script, context))) };
  } catch (e) {
    return { calls, error: e instanceof Error || (e && typeof e === "object") ? String((e as Error).message) : String(e) };
  }
}

/** The single script sent for a group that queues `calls`. */
async function groupScript(calls: Array<[string, unknown?]>, label = "Move"): Promise<string> {
  const fetchMock = stub();
  const client = new DazClient({ token: "" });
  await withUndo(client, label, async () => {
    for (const [script, args] of calls) {
      await client.execute(script, args);
    }
  });
  expect(fetchMock).toHaveBeenCalledTimes(1);
  return scripts(fetchMock)[0];
}

describe("UndoGroup batching", () => {
  it("sends the calls made inside the group as one request", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    await withUndo(client, "Move", async () => {
      await client.execute("a();");
      await client.execute("b();");
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends nothing until the group commits", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    const group = new UndoGroup(client, "Move");
    await group.begin();
    await client.execute("a();");
    expect(fetchMock).not.toHaveBeenCalled();
    await group.commit();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends nothing for an empty group", async () => {
    const fetchMock = stub();
    await withUndo(new DazClient({ token: "" }), "Move", async () => undefined);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("discards the queued calls and rethrows when fn throws", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    await expect(
      withUndo(client, "Move", async () => {
        await client.execute("a();");
        throw new Error("boom");
      }),
    ).rejects.toThrow("boom");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("cancel() discards the queued calls", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    const group = new UndoGroup(client, "Move");
    await group.begin();
    await client.execute("a();");
    await group.cancel();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("execute() sends straight away again after the group closes", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    await withUndo(client, "Move", async () => undefined);
    await client.execute("after();");
    expect(scripts(fetchMock)).toEqual(["after();"]);
    expect(client.activeUndoGroup).toBeNull();
  });

  it("execute() sends straight away again after the group is cancelled", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    await withUndo(client, "Move", async () => {
      throw new Error("boom");
    }).catch(() => undefined);
    await client.execute("after();");
    expect(scripts(fetchMock)).toEqual(["after();"]);
  });

  it("returns fn's result", async () => {
    stub();
    expect(await withUndo(new DazClient({ token: "" }), "Move", async () => 42)).toBe(42);
  });

  it("fills in the queued results after the commit", async () => {
    stub([1, "two"]);
    const client = new DazClient({ token: "" });
    let first, second;
    await withUndo(client, "Move", async () => {
      first = await client.execute("1;");
      second = await client.execute("'two';");
      expect(first.value).toBeNull();
    });
    expect(first!.value).toBe(1);
    expect(second!.value).toBe("two");
    expect(first!.requestId).toBe("r1");
    expect(first!.output).toEqual(["log"]);
    expect(first!.durationMs).toBe(7);
  });

  it("a nested group joins the outer request under the outer label", async () => {
    const fetchMock = stub();
    const client = new DazClient({ token: "" });
    await withUndo(client, "Outer", async () => {
      await client.execute("a();");
      await withUndo(client, "Inner", async () => {
        await client.execute("b();");
      });
      await client.execute("c();");
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const script = scripts(fetchMock)[0];
    expect(script).toContain('UndoStack.accept("Outer")');
    expect(script).not.toContain("Inner");
  });

  it("passes retryOnBusy through to the combined request", async () => {
    stub();
    const client = new DazClient({ token: "" });
    const realExecute = vi.spyOn(client, "execute");
    await withUndo(client, "Move", async () => {
      await client.execute("a();", undefined, { retryOnBusy: true, maxWait: 5 });
      await client.execute("b();", undefined, { maxWait: 9 });
    });
    expect(realExecute).toHaveBeenLastCalledWith(expect.any(String), undefined, { retryOnBusy: true, maxWait: 9 });
  });

  it("begin() twice throws", async () => {
    const group = new UndoGroup(new DazClient({ token: "" }), "Move");
    await group.begin();
    await expect(group.begin()).rejects.toThrow("twice");
  });
});

describe("UndoGroup script", () => {
  it("wraps all calls in one UndoStack hold", async () => {
    const out = runScript(await groupScript([["calls.push('a');"], ["calls.push('b');"]]));
    expect(out.calls).toEqual(["begin", "a", "b", "accept:Move"]);
  });

  it("returns each script's completion value", async () => {
    const out = runScript(await groupScript([["1 + 1;"], ["(function(){ return 'x'; })()"]]));
    expect(out.result).toEqual([2, "x"]);
  });

  it("gives each call its own args", async () => {
    const out = runScript(
      await groupScript([
        ["getArguments()[0].n;", { n: 1 }],
        ["getArguments()[0].n;", { n: 2 }],
      ]),
    );
    expect(out.result).toEqual([1, 2]);
  });

  it("a call without args sees the outer getArguments()", async () => {
    const out = runScript(await groupScript([["getArguments()[0];"]]));
    expect(out.result).toEqual(["outer"]);
  });

  it("a failing call cancels the hold and throws", async () => {
    const out = runScript(
      await groupScript([["calls.push('a');"], ["throw new Error('bad');"], ["calls.push('never');"]]),
    );
    expect(out.calls).toEqual(["begin", "a", "cancel"]);
    expect(out.error).toBe("bad");
  });

  it("uses UndoStack, not the global undo functions", async () => {
    // Studio 6's global beginUndo()/acceptUndo() record nothing.
    const script = await groupScript([["1;"]]);
    expect(script).not.toContain("beginUndo");
    expect(script).not.toContain("acceptUndo");
    expect(script).not.toContain("cancelUndo");
  });

  it("escapes the label", async () => {
    const out = runScript(await groupScript([["1;"]], 'say "hi"'));
    expect(out.calls.at(-1)).toBe('accept:say "hi"');
  });

  it("escapes the queued script", async () => {
    const out = runScript(await groupScript([['"a\\"b\\n" + "</script>";']]));
    expect(out.result).toEqual(['a"b\n</script>']);
  });
});

describe("UNDO_STEP_JS", () => {
  /** Run the step script against a fake stack of `undo` captions (oldest first) and `redo` captions (next redo last). */
  function step(
    stack: { undo: string[]; redo: string[] },
    args: { steps: number; redo: boolean },
    opts: { undoReturns?: unknown; noCounts?: boolean } = {},
  ) {
    const st: Record<string, unknown> = {
      canUndo: () => stack.undo.length > 0,
      canRedo: () => stack.redo.length > 0,
      getUndoCaption: () => stack.undo[stack.undo.length - 1] ?? "",
      getRedoCaption: () => stack.redo[stack.redo.length - 1] ?? "",
      undo: () => {
        if (opts.undoReturns === false) return false;
        stack.redo.push(stack.undo.pop()!);
        return opts.undoReturns;
      },
      redo: () => {
        stack.undo.push(stack.redo.pop()!);
        return true;
      },
    };
    if (!opts.noCounts) {
      st.getNumUndoItems = () => stack.undo.length;
      st.getNumRedoItems = () => stack.redo.length;
    }
    const context = vm.createContext({ UndoStack: st, getArguments: () => [args] });
    return JSON.parse(JSON.stringify(vm.runInContext(`(function(){${UNDO_STEP_JS}})()`, context)));
  }

  it("undoes most recent first and stops when the stack runs out", () => {
    const out = step({ undo: ["A", "B"], redo: [] }, { steps: 5, redo: false }, { undoReturns: true });
    expect(out).toEqual({
      done: ["B", "A"], can_undo: false, can_redo: true, undo_caption: "", redo_caption: "A",
      undo_steps: 0, redo_steps: 2,
    });
  });

  it("redoes in order and reports the stack after", () => {
    const out = step({ undo: ["A"], redo: ["C", "B"] }, { steps: 1, redo: true });
    expect(out.done).toEqual(["B"]);
    expect(out.undo_caption).toBe("B");
    expect(out.redo_caption).toBe("C");
  });

  it("treats an undefined undo() return (older builds) as success, only explicit false as failure", () => {
    expect(step({ undo: ["A"], redo: [] }, { steps: 1, redo: false }, { undoReturns: undefined }).done).toEqual(["A"]);
    expect(step({ undo: ["A"], redo: [] }, { steps: 1, redo: false }, { undoReturns: false }).done).toEqual([]);
  });

  it("steps 0 only reports; counts are null on builds without getNumUndoItems", () => {
    const out = step({ undo: ["A"], redo: [] }, { steps: 0, redo: false }, { noCounts: true });
    expect(out).toEqual({
      done: [], can_undo: true, can_redo: false, undo_caption: "A", redo_caption: "",
      undo_steps: null, redo_steps: null,
    });
  });
});
