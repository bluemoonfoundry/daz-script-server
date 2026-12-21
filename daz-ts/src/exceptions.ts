/** Base class for all daz-ts exceptions. */
export class DazError extends Error {
  constructor(message: string) {
    super(message);
    this.name = new.target.name;
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

/** Raised when the SDK cannot reach the DAZ Studio Script Server. */
export class ConnectionError extends DazError {}

/**
 * Raised on HTTP 401 or 403 (bad or missing API token, or IP blocked).
 *
 * Carries the server's `ErrorResponse` fields when the body had them
 * (e.g. `errorCode` `"AUTH_INVALID_TOKEN"` or `"IP_NOT_WHITELISTED"`).
 */
export class AuthenticationError extends DazError {
  /** HTTP status code (401 or 403). */
  readonly statusCode: number;
  /** The server's `error_code`, or `""` when the body had none. */
  readonly errorCode: string;
  /** Optional structured detail from the server response. */
  readonly detail: string;
  /** True when the server says an identical retry may succeed. */
  readonly retryable: boolean;

  constructor(message: string, statusCode = 401, errorCode = "", detail = "", retryable = false) {
    super(message);
    this.statusCode = statusCode;
    this.errorCode = errorCode;
    this.detail = detail;
    this.retryable = retryable;
  }
}

/**
 * Base class for transient "DAZ Studio is busy, please retry" conditions.
 */
export class DazBusyError extends DazError {
  /** Human-readable explanation of why the server is busy. */
  readonly reason: string;
  /** Server-suggested seconds to wait before retrying. */
  readonly retryAfter: number;

  constructor(message: string, reason = "", retryAfter = 2.0) {
    super(message);
    this.reason = reason;
    this.retryAfter = retryAfter;
  }
}

/**
 * Raised on HTTP 503 STUDIO_BUSY: DAZ Studio's main thread is occupied
 * with a scene load, save, clear, or render and cannot service the request.
 */
export class StudioBusyError extends DazBusyError {}

/**
 * Raised on HTTP 429 CONCURRENT_LIMIT_EXCEEDED: too many requests are
 * already in flight against the server.
 */
export class ConcurrencyLimitError extends DazBusyError {}

/** Base class for errors that originate inside a DazScript execution. */
export class ScriptError extends DazError {
  /** The DazScript source that was submitted (may be empty for file-based executions). */
  readonly script: string;
  /** The server-assigned request ID, useful for log correlation. */
  readonly requestId: string;
  /** Lines written to the DAZ Studio message log before the error. */
  readonly output: string[];

  constructor(message: string, script = "", requestId = "", output: string[] = []) {
    super(message);
    this.script = script;
    this.requestId = requestId;
    this.output = output;
  }

  /** A formatted string with line-numbered source and error details. */
  get diagnostic(): string {
    const lines: string[] = [];
    if (this.script) {
      const numbered = this.script
        .split("\n")
        .map((line, i) => `${String(i + 1).padStart(4, " ")}: ${line}`)
        .join("\n");
      lines.push(numbered);
    }
    lines.push(this.message);
    if (this.output.length > 0) {
      lines.push("\nCaptured output:\n" + this.output.join("\n"));
    }
    if (this.requestId) {
      lines.push(`request_id: ${this.requestId}`);
    }
    return lines.join("\n");
  }
}

/** Raised when the DazScript engine reports a parse / syntax error. */
export class ScriptSyntaxError extends ScriptError {}

/** Raised when a DazScript execution fails at runtime (TypeError, ReferenceError, etc.). */
export class ScriptRuntimeError extends ScriptError {}

/**
 * Raised when an HTTP request or async poll exceeds its timeout.
 *
 * Named `DazTimeoutError` (not `TimeoutError`) to avoid shadowing the
 * platform's built-in exception name.
 */
export class DazTimeoutError extends DazError {}

/** Raised when a requested scene node, bone, or skeleton cannot be found. */
export class NodeNotFoundError extends DazError {}

/**
 * Raised when an async request fails, is cancelled, or times out while polling.
 */
export class AsyncExecutionError extends DazError {
  /** The server-assigned request ID of the failed async job. */
  readonly requestId: string;

  constructor(message: string, requestId = "") {
    super(message);
    this.requestId = requestId;
  }
}

/** Raised when a render job fails on the DAZ Studio side. */
export class RenderError extends DazError {
  /** The server-assigned render request ID. */
  readonly requestId: string;

  constructor(message: string, requestId = "") {
    super(message);
    this.requestId = requestId;
  }
}

/**
 * Raised by {@link Batch.execute} (or `addOperation`, for the operation-count
 * limit) when a batch would exceed its configured operation-count or
 * generated-script-length limit.
 *
 * Raised client-side before any HTTP call, so an oversized batch never
 * reaches Studio's main thread.
 */
export class BatchLimitExceededError extends DazError {}

/**
 * Raised when an Iray material/surface-property operation fails.
 *
 * Covers a missing material, a channel label that doesn't resolve to a
 * property on the live material, or a failed `setValue()`/`setMap()`.
 */
export class MaterialError extends DazError {
  /** Request ID of the failing server call, or `""` when not known. */
  readonly requestId: string;

  constructor(message: string, requestId = "") {
    super(message);
    this.requestId = requestId;
  }
}

/**
 * Raised by the artifact download helpers when the server rejects the
 * request: `ARTIFACT_NOT_FOUND` (404, the job declared no such artifact),
 * `ARTIFACT_UNAVAILABLE` (410, the declared file is gone), `REQUEST_NOT_FOUND`
 * (404, unknown or expired job), `INVALID_FIELD` (400) or HTTP 416 for a byte
 * range outside the file.
 */
export class ArtifactError extends DazError {
  /** HTTP status code of the rejection. */
  readonly statusCode: number;
  /** The server's `error_code`, or `""` when the body had none (e.g. 416). */
  readonly errorCode: string;

  constructor(message: string, statusCode: number, errorCode = "") {
    super(message);
    this.statusCode = statusCode;
    this.errorCode = errorCode;
  }
}

/**
 * A server `ErrorResponse` with no more specific class (for example the 409
 * answers of `/dialog/respond`: `NO_MODAL_DIALOG`, `DIALOG_CHANGED`,
 * `DIALOG_BUTTON_UNAVAILABLE`, or `IDEMPOTENCY_KEY_REUSED` on a job submit).
 */
export class ServerResponseError extends DazError {
  /** HTTP status code of the rejection. */
  readonly statusCode: number;
  /** The server's `error_code`, or `""` when the body had none. */
  readonly errorCode: string;
  /** Optional structured detail from the server response. */
  readonly detail: string;
  /** True when the server says an identical retry may succeed. */
  readonly retryable: boolean;

  constructor(message: string, statusCode: number, errorCode = "", detail = "", retryable = false) {
    super(message);
    this.statusCode = statusCode;
    this.errorCode = errorCode;
    this.detail = detail;
    this.retryable = retryable;
  }
}

/**
 * Raised on HTTP 423 `MODAL_BLOCKED`: DAZ Studio is waiting on a modal dialog,
 * so nothing that needs its main thread can run until it is answered. Read the
 * dialog from {@link ModalBlockedError.modal} and answer it with
 * `DazClient.respondToDialog`.
 */
export class ModalBlockedError extends ServerResponseError {
  /** Dialog snapshot (`class_name`, `title`, `message`, `buttons`, `duration_ms`), or `{}` if the server sent none. */
  readonly modal: Record<string, unknown>;

  constructor(message: string, modal: unknown = undefined, detail = "") {
    super(message, 423, "MODAL_BLOCKED", detail);
    this.modal = typeof modal === "object" && modal !== null && !Array.isArray(modal) ? { ...(modal as Record<string, unknown>) } : {};
  }

  /** The dialog's window title ("" if unknown). */
  get title(): string {
    const t = this.modal.title;
    return typeof t === "string" ? t : "";
  }

  /** The dialog's button labels, as `respondToDialog` accepts them. */
  get buttons(): string[] {
    const b = this.modal.buttons;
    return Array.isArray(b) ? b.map(String) : [];
  }
}
