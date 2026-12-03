import type { DazClient, RetryOptions } from "./client.js";
import type { ExecutionResult } from "./result.js";
import { ScriptBuilder } from "./scriptBuilder.js";

/**
 * Steps the global undo stack (`redo`: forward) up to `steps` times and
 * reports the captions it stepped over plus the stack afterwards. Stops
 * early when the stack runs out. `undo()`/`redo()` return false on failure
 * in current builds but nothing in older ones, so only an explicit false
 * stops. getNumUndoItems/getNumRedoItems are missing from older builds
 * (null then). Same script as dazpy's `UNDO_STEP_JS`.
 */
export const UNDO_STEP_JS = `
var a = getArguments()[0] || {};
var st = UndoStack;
function count(fn) { return typeof st[fn] === "function" ? st[fn]() : null; }
var done = [];
for (var i = 0; i < a.steps; i++) {
    if (a.redo ? !st.canRedo() : !st.canUndo()) break;
    var caption = String(a.redo ? st.getRedoCaption() : st.getUndoCaption());
    if ((a.redo ? st.redo() : st.undo()) === false) break;
    done.push(caption);
}
return {
    done: done,
    can_undo: st.canUndo(), can_redo: st.canRedo(),
    undo_caption: String(st.getUndoCaption()), redo_caption: String(st.getRedoCaption()),
    undo_steps: count("getNumUndoItems"), redo_steps: count("getNumRedoItems")
};
`;

/** DAZ Studio's global undo stack, from {@link DazScene.undoStatus}. */
export interface UndoStatus {
  /** `true` when Edit > Undo is available. */
  canUndo: boolean;
  /** `true` when Edit > Redo is available. */
  canRedo: boolean;
  /** Caption of the step Edit > Undo would revert (`null` when there is none). */
  undoCaption: string | null;
  /** Caption of the step Edit > Redo would reapply (`null` when there is none). */
  redoCaption: string | null;
  /** Steps that can be undone (`null` on builds without `getNumUndoItems`). */
  undoSteps: number | null;
  /** Steps that can be redone (`null` on builds without `getNumRedoItems`). */
  redoSteps: number | null;
}

/**
 * Run {@link UNDO_STEP_JS}; resolve to the captions stepped over and the
 * stack after (`status` is `null` when the script returned no object, i.e.
 * it was queued inside an {@link UndoGroup}).
 */
export async function stepUndoStack(
  client: DazClient,
  steps: number,
  redo: boolean,
): Promise<{ done: string[]; status: UndoStatus | null }> {
  if (!Number.isInteger(steps) || steps < 0) {
    throw new Error(`steps must be a non-negative integer; got ${String(steps)}`);
  }
  const data = (await client.execute(ScriptBuilder.iife(UNDO_STEP_JS), { steps, redo })).value;
  if (!data || typeof data !== "object" || Array.isArray(data)) return { done: [], status: null };
  const d = data as Record<string, unknown>;
  const count = (v: unknown): number | null => (v === null || v === undefined ? null : Number(v));
  return {
    done: Array.isArray(d.done) ? d.done.map(String) : [],
    status: {
      canUndo: Boolean(d.can_undo),
      canRedo: Boolean(d.can_redo),
      undoCaption: typeof d.undo_caption === "string" && d.undo_caption ? d.undo_caption : null,
      redoCaption: typeof d.redo_caption === "string" && d.redo_caption ? d.redo_caption : null,
      undoSteps: count(d.undo_steps),
      redoSteps: count(d.redo_steps),
    },
  };
}

interface QueuedCall {
  script: string;
  args: unknown;
  placeholder: ExecutionResult;
}

/**
 * Groups DAZ Studio operations into a single undo step.
 *
 * DAZ Studio 4 drops an undo group that is still open when a script ends,
 * so the group cannot be opened and closed in separate requests. Instead,
 * every {@link DazClient.execute} call made while the group is open is
 * queued rather than sent. {@link commit} sends the queued scripts to
 * Studio as one request, wrapped in `UndoStack.beginHold()` …
 * `UndoStack.accept(label)`. (Studio 6's global `beginUndo()` /
 * `acceptUndo()` record nothing when run through the server, so `UndoStack`
 * is called directly.)
 *
 * What this means for code inside the group:
 *
 * - `execute()` resolves straight away to an {@link ExecutionResult} whose
 *   `value` is `null`. It is filled in after {@link commit} returns, so
 *   read values *after* the group, or do reads that later code depends on
 *   *before* opening it. Helpers that act on a returned value straight away
 *   (for example, throwing when a lookup comes back empty, or returning a
 *   parsed value) do not work inside a group.
 * - Every `execute()` on this client is queued while the group is open,
 *   including calls from other async tasks running at the same time.
 * - Only `execute()` is queued. Other client calls (`executeFile()`, async
 *   submission, renders) run straight away, outside the group.
 * - If a queued script throws, `UndoStack.cancel()` runs, which reverts the
 *   changes made by the earlier scripts in the group, and {@link commit}
 *   rejects with the script error.
 * - {@link cancel} discards the queued scripts. They were never sent, so
 *   nothing in the scene changes.
 * - A group begun while another group is open on the same client joins the
 *   outer one: its calls go into the outer request under the outer label,
 *   and its own `commit()`/`cancel()` do nothing.
 *
 * TypeScript has no `with` statement, so this is not a context manager
 * (unlike dazpy's `UndoGroup`). Prefer {@link withUndo} / `DazScene.undo()`,
 * which begin, commit and cancel around a callback for you.
 */
export class UndoGroup {
  private readonly client: DazClient;
  private readonly label: string;
  private queue: QueuedCall[] = [];
  private retryOnBusy = false;
  private maxWait: number | undefined;
  private state: "idle" | "open" | "nested" | "closed" = "idle";

  constructor(client: DazClient, label: string) {
    this.client = client;
    this.label = label;
  }

  /** Open the group: from now until {@link commit} or {@link cancel}, `client.execute()` calls are queued. */
  async begin(): Promise<void> {
    if (this.state !== "idle") {
      throw new Error("UndoGroup.begin() called twice");
    }
    if (this.client.activeUndoGroup) {
      this.state = "nested"; // execute() already queues into the outer group
      return;
    }
    this.client.activeUndoGroup = this;
    this.state = "open";
  }

  /**
   * Queue one `execute()` call. Called by {@link DazClient.execute} while
   * this group is open; not meant to be called directly.
   * @internal
   */
  defer(script: string, args: unknown, opts: RetryOptions): Promise<ExecutionResult> {
    const placeholder: ExecutionResult = {
      value: null,
      output: [],
      requestId: "",
      success: true,
      error: "",
      durationMs: 0,
    };
    this.queue.push({ script, args, placeholder });
    this.retryOnBusy = this.retryOnBusy || (opts.retryOnBusy ?? false);
    if (opts.maxWait !== undefined) {
      this.maxWait = this.maxWait === undefined ? opts.maxWait : Math.max(this.maxWait, opts.maxWait);
    }
    return Promise.resolve(placeholder);
  }

  /**
   * Send the queued scripts as one request that records a single undo step
   * labeled per the constructor, then fill in each queued call's result.
   * Sends nothing when nothing was queued.
   *
   * @throws ScriptRuntimeError if a queued script throws. The changes made
   *   by the scripts before it are reverted and no undo step is recorded.
   */
  async commit(): Promise<void> {
    if (!this.close()) return;
    const queue = this.queue;
    this.queue = [];
    if (queue.length === 0) return;
    const result = await this.client.execute(this.buildScript(queue), undefined, {
      retryOnBusy: this.retryOnBusy,
      ...(this.maxWait !== undefined ? { maxWait: this.maxWait } : {}),
    });
    const values = Array.isArray(result.value) ? (result.value as unknown[]) : [];
    queue.forEach(({ placeholder }, i) => {
      placeholder.value = i < values.length ? (values[i] ?? null) : null;
      placeholder.output = result.output;
      placeholder.requestId = result.requestId;
      placeholder.durationMs = result.durationMs;
    });
  }

  /** Close the group and discard the queued scripts. Nothing was sent, so nothing in the scene changes. */
  async cancel(): Promise<void> {
    if (!this.close()) return;
    this.queue = [];
  }

  /** Stop queueing. Returns `false` when there is nothing for this group to send (nested or already closed). */
  private close(): boolean {
    if (this.state !== "open") {
      if (this.state === "nested") this.state = "closed";
      return false;
    }
    this.state = "closed";
    if (this.client.activeUndoGroup === this) {
      this.client.activeUndoGroup = null;
    }
    return true;
  }

  private buildScript(queue: QueuedCall[]): string {
    const lines = ["var __dazts_undo = [];", "UndoStack.beginHold();", "try {"];
    for (const { script, args } of queue) {
      const shim =
        args === undefined ? "" : `function getArguments(){ return [${ScriptBuilder.serializeArg(args)}]; } `;
      lines.push(`__dazts_undo.push((function(){ ${shim}return eval(${ScriptBuilder.escapeString(script)}); })());`);
    }
    lines.push(
      "} catch (e) { UndoStack.cancel(); throw e; }",
      `UndoStack.accept(${ScriptBuilder.escapeString(this.label)});`,
      "return __dazts_undo;",
    );
    return ScriptBuilder.iife(lines.join("\n"));
  }
}

/**
 * Run `fn` inside an {@link UndoGroup}: `begin()`, then `fn()`, then
 * `commit()` on success, or `cancel()` (then rethrow) if `fn` throws — the
 * TS equivalent of dazpy's `with scene.undo(label): ...`.
 *
 * The `execute()` calls `fn` makes are queued and sent as one script once
 * `fn` returns, so their results are `null` inside `fn` (see
 * {@link UndoGroup}). If `fn` throws, the queued scripts are never sent.
 */
export async function withUndo<T>(client: DazClient, label: string, fn: () => Promise<T>): Promise<T> {
  const group = new UndoGroup(client, label);
  await group.begin();
  let result: T;
  try {
    result = await fn();
  } catch (err) {
    await group.cancel();
    throw err;
  }
  await group.commit();
  return result;
}
