"""Render waiters honor an absolute deadline across comment-only SSE streams."""

import asyncio
import os
import sys
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from dazpy._render_api import _wait_render_sse
from dazpy._render_api_aio import _wait_render_sse_async
from dazpy.exceptions import TimeoutError as DazTimeoutError

TIMEOUT = 0.05
TICK = 0.01
# Generous slack for CI; the bug let a finite 250 ms stream run to EOF.
LIMIT = 0.2


def _comment_lines(total=1.0):
    end = time.monotonic() + total
    while time.monotonic() < end:
        time.sleep(TICK)
        yield b": keepalive"


def test_sync_wait_stops_on_comment_only_stream():
    client = MagicMock()
    resp = MagicMock()
    resp.iter_lines.return_value = _comment_lines()
    client.stream_render_progress.return_value = resp
    client.get_request_result.return_value = {"status": "running"}

    start = time.monotonic()
    with pytest.raises(DazTimeoutError):
        _wait_render_sse(client, "rnd-1", TIMEOUT)
    assert time.monotonic() - start < LIMIT
    resp.close.assert_called()


@pytest.mark.asyncio
async def test_async_wait_stops_on_comment_only_stream():
    closed = False

    async def stream(*_a, **_k):
        nonlocal closed
        try:
            end = time.monotonic() + 1.0
            while time.monotonic() < end:
                await asyncio.sleep(TICK)  # comments parse to no event; nothing yielded
        finally:
            closed = True
        yield ("progress", {})

    client = MagicMock()
    client.stream_render_progress = stream
    client.get_request_result = AsyncMock(return_value={"status": "running"})

    start = time.monotonic()
    with pytest.raises(DazTimeoutError):
        await _wait_render_sse_async(client, "rnd-1", TIMEOUT)
    assert time.monotonic() - start < LIMIT
    assert closed
