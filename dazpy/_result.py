from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ExecutionResult:
    """The result of a synchronous or asynchronous DazScript execution.

    Attributes:
        value: The return value of the script (JSON-decoded).  May be ``None``,
            a ``bool``, ``int``, ``float``, ``str``, ``list``, or ``dict``.
        output: Lines written to the DAZ Studio message log during execution.
        request_id: The server-assigned request ID (empty for sync executions).
        success: ``True`` if the script completed without error.
        error: Error message returned by the server (empty when successful).
        duration_ms: Wall-clock execution time in milliseconds as measured by
            the server.
        queue_wait_ms: Milliseconds from the HTTP request's arrival (for an
            async job, its submit request) until Studio's main thread started
            the script: time spent waiting behind other work. ``None`` when the server did not
            report it (an older server).
        exec_ms: Milliseconds the script itself ran on the main thread.  A
            large ``queue_wait_ms`` with a small ``exec_ms`` means contention,
            not a slow script.  ``None`` when the server did not report it.
    """

    # Any (not object): JSON-decoded, same contract as json.loads().
    value: Any
    output: list[str] = field(default_factory=list)
    request_id: str = ""
    success: bool = True
    error: str = ""
    duration_ms: float = 0.0
    queue_wait_ms: int | None = None
    exec_ms: int | None = None


def timing_ms(data: dict, key: str) -> int | None:
    """An optional server timing field (``queue_wait_ms``/``exec_ms``) as int."""
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
