import { afterEach, describe, expect, it, vi } from "vitest";
import { DazClient } from "../../src/client.js";
import { ModalBlockedError, ServerResponseError } from "../../src/exceptions.js";
import { jsonResponse } from "../helpers.js";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stub(body: unknown, status = 200) {
  const fetchMock = vi.fn().mockImplementation(async () => jsonResponse(body, status));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("job submission identity headers", () => {
  const ident = { idempotencyKey: "k-1", correlationId: "cor-1" };

  it.each([
    ["executeAsyncSubmit", "/execute/async", (c: DazClient) => c.executeAsyncSubmit("1;", undefined, ident)],
    ["executeFileAsyncSubmit", "/execute/async", (c: DazClient) => c.executeFileAsyncSubmit("C:\\a.dsa", undefined, ident)],
    ["renderSubmit", "/render", (c: DazClient) => c.renderSubmit("C:\\o.png", ident)],
    ["renderBatchSubmit", "/render/batch", (c: DazClient) => c.renderBatchSubmit([{ output_path: "a" }], undefined, ident)],
    ["renderAnimationSubmit", "/render/animation", (c: DazClient) => c.renderAnimationSubmit("C:\\o", 0, 3, ident)],
  ])("%s sends Idempotency-Key and X-Correlation-Id", async (_n, path, call) => {
    const fetchMock = stub({ request_id: "r1" });
    await call(new DazClient({ token: "t" }));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`http://127.0.0.1:18811${path}`);
    expect(init.headers["Idempotency-Key"]).toBe("k-1");
    expect(init.headers["X-Correlation-Id"]).toBe("cor-1");
    expect(init.headers["X-API-Token"]).toBe("t");
  });

  it("omits the headers when no identity is given", async () => {
    const fetchMock = stub({ request_id: "r1" });
    await new DazClient({ token: "" }).executeAsyncSubmit("1;");
    const headers = fetchMock.mock.calls[0][1].headers;
    expect(headers).not.toHaveProperty("Idempotency-Key");
    expect(headers).not.toHaveProperty("X-Correlation-Id");
  });

  it.each([
    ["IDEMPOTENCY_KEY_REUSED", 422],
    ["IDEMPOTENCY_KEY_IN_FLIGHT", 409],
  ])("%s throws ServerResponseError instead of an empty id", async (code, status) => {
    stub({ success: false, error_code: code, error: "nope", retryable: code.endsWith("IN_FLIGHT") }, status);
    const c = new DazClient({ token: "" });
    for (const call of [() => c.executeAsyncSubmit("1;", undefined, ident), () => c.renderSubmit("C:\\o.png", ident)]) {
      const err = await call().catch((e) => e);
      expect(err).toBeInstanceOf(ServerResponseError);
      expect(err.errorCode).toBe(code);
      expect(err.statusCode).toBe(status);
    }
  });
});

describe("modal dialog recovery", () => {
  const modal = { class_name: "DzMessageBox", title: "Missing file", message: "m", buttons: ["OK", "Cancel"] };

  it("maps 423 MODAL_BLOCKED to ModalBlockedError with the snapshot", async () => {
    stub({ success: false, error_code: "MODAL_BLOCKED", error: "blocked", modal }, 423);
    const err = await new DazClient({ token: "" }).execute("1;").catch((e) => e);
    expect(err).toBeInstanceOf(ModalBlockedError);
    expect(err.statusCode).toBe(423);
    expect(err.title).toBe("Missing file");
    expect(err.buttons).toEqual(["OK", "Cancel"]);
  });

  it("dialog() GETs /dialog", async () => {
    const fetchMock = stub({ active: false });
    expect(await new DazClient({ token: "" }).dialog()).toEqual({ active: false });
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:18811/dialog");
  });

  it("respondToDialog posts button and title", async () => {
    const fetchMock = stub({ success: true, clicked: "OK", click_returned: true, modal: { active: false } });
    const r = await new DazClient({ token: "" }).respondToDialog("OK", { title: "Missing file" });
    expect(r.clicked).toBe("OK");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://127.0.0.1:18811/dialog/respond");
    expect(JSON.parse(init.body)).toEqual({ button: "OK", title: "Missing file" });
  });

  it("respondToDialog throws ServerResponseError on 409", async () => {
    stub({ success: false, error_code: "DIALOG_CHANGED", error: "changed", detail: "title differs", retryable: false }, 409);
    const err = await new DazClient({ token: "" }).respondToDialog("OK").catch((e) => e);
    expect(err).toBeInstanceOf(ServerResponseError);
    expect(err.errorCode).toBe("DIALOG_CHANGED");
    expect(err.statusCode).toBe(409);
    expect(err.detail).toBe("title differs");
  });

  it("respondToDialog rejects an empty button without a request", async () => {
    const fetchMock = stub({});
    await expect(new DazClient({ token: "" }).respondToDialog("  ")).rejects.toThrow(TypeError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rules: list, add (trimmed), remove (url-encoded)", async () => {
    const fetchMock = stub({ success: true });
    const c = new DazClient({ token: "" });
    await c.dialogRules();
    await c.addDialogRule(" Title ", " OK ");
    await c.removeDialogRule("A & B");
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:18811/dialog/rules");
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ title: "Title", button: "OK" });
    expect(fetchMock.mock.calls[2][0]).toBe("http://127.0.0.1:18811/dialog/rules?title=A%20%26%20B");
    expect(fetchMock.mock.calls[2][1].method).toBe("DELETE");
  });
});

describe("script registry", () => {
  it("registerScript/listScripts/deleteScript hit the registry routes", async () => {
    const fetchMock = stub({ success: true, scripts: [{ name: "a" }] });
    const c = new DazClient({ token: "" });
    await c.registerScript("a", "1;", "d");
    expect(await c.listScripts()).toEqual([{ name: "a" }]);
    expect(await c.deleteScript("a")).toBe(true);
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:18811/scripts/register");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ name: "a", description: "d", script: "1;" });
    expect(fetchMock.mock.calls[1][0]).toBe("http://127.0.0.1:18811/scripts");
    expect(fetchMock.mock.calls[2][1].method).toBe("DELETE");
  });

  it("deleteScript: 404 throws SCRIPT_NOT_FOUND unless missingOk", async () => {
    stub({ success: false, error_code: "SCRIPT_NOT_FOUND", error: "no" }, 404);
    const c = new DazClient({ token: "" });
    const err = await c.deleteScript("a").catch((e) => e);
    expect(err).toBeInstanceOf(ServerResponseError);
    expect(err.errorCode).toBe("SCRIPT_NOT_FOUND");
    expect(await c.deleteScript("a", { missingOk: true })).toBe(false);
  });

  it("executeRegistered returns the result; unknown script throws ServerResponseError", async () => {
    stub({ success: true, result: 3, request_id: "r" });
    const r = await new DazClient({ token: "" }).executeRegistered("a", { x: 1 });
    expect(r.value).toBe(3);
    stub({ success: false, error_code: "SCRIPT_NOT_FOUND", error: "no" }, 404);
    await expect(new DazClient({ token: "" }).executeRegistered("a")).rejects.toBeInstanceOf(ServerResponseError);
  });

  it("executeRegisteredAsyncSubmit sends identity headers", async () => {
    const fetchMock = stub({ request_id: "r9" });
    const id = await new DazClient({ token: "" }).executeRegisteredAsyncSubmit("a", undefined, { idempotencyKey: "k" });
    expect(id).toBe("r9");
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:18811/scripts/a/async");
    expect(fetchMock.mock.calls[0][1].headers["Idempotency-Key"]).toBe("k");
  });

  it("rejects names that could escape the path without a request", async () => {
    const fetchMock = stub({});
    const c = new DazClient({ token: "" });
    await expect(c.executeRegistered("../x")).rejects.toThrow(TypeError);
    await expect(c.deleteScript("a/b")).rejects.toThrow(TypeError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("executeBatchAsync forwards identity options", async () => {
    const fetchMock = stub({ request_id: "b" });
    await new DazClient({ token: "" }).executeBatchAsync([{ bodyLines: [], resultExpression: "1" }], undefined, { correlationId: "c" });
    expect(fetchMock.mock.calls[0][1].headers["X-Correlation-Id"]).toBe("c");
  });
});
