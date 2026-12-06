"""dazpy unit tests: queue_wait_ms / exec_ms on execution and render results (dhu.3).

The server reports how long a request waited for Studio's main thread
(queue_wait_ms) apart from how long the script ran (exec_ms). Older servers
send neither, which dazpy reports as None. Mock-based; no server required.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy._polling import execute_long
from dazpy._render_api import render
from dazpy._result import ExecutionResult, timing_ms
from dazpy_fakes import sync_client


def _post_returning(client, body):
    response = MagicMock(status_code=200, headers={})
    response.json.return_value = body
    client._session.post.return_value = response


class TestTimingMs(unittest.TestCase):
    def test_reads_integers(self):
        self.assertEqual(timing_ms({"exec_ms": 12}, "exec_ms"), 12)

    def test_missing_null_or_garbage_is_none(self):
        self.assertIsNone(timing_ms({}, "exec_ms"))
        self.assertIsNone(timing_ms({"exec_ms": None}, "exec_ms"))
        self.assertIsNone(timing_ms({"exec_ms": "soon"}, "exec_ms"))
        self.assertIsNone(timing_ms({"exec_ms": True}, "exec_ms"))

    def test_defaults_on_a_bare_result(self):
        result = ExecutionResult(value=None)
        self.assertIsNone(result.queue_wait_ms)
        self.assertIsNone(result.exec_ms)


class TestSyncExecuteTiming(unittest.TestCase):
    def test_execute_exposes_both_fields(self):
        client, _ = sync_client()
        _post_returning(client, {"success": True, "result": 1, "output": [],
                                 "request_id": "a1", "queue_wait_ms": 2400, "exec_ms": 35})
        result = client.execute("1;")
        self.assertEqual(result.queue_wait_ms, 2400)
        self.assertEqual(result.exec_ms, 35)

    def test_registered_script_exposes_both_fields(self):
        client, _ = sync_client()
        _post_returning(client, {"success": True, "result": 1, "output": [],
                                 "request_id": "a2", "queue_wait_ms": 0, "exec_ms": 7})
        result = client.execute_registered("probe")
        self.assertEqual(result.queue_wait_ms, 0)
        self.assertEqual(result.exec_ms, 7)

    def test_older_server_without_fields_gives_none(self):
        client, _ = sync_client()
        _post_returning(client, {"success": True, "result": 1, "output": []})
        result = client.execute("1;")
        self.assertIsNone(result.queue_wait_ms)
        self.assertIsNone(result.exec_ms)


class TestAsyncExecuteTiming(unittest.TestCase):
    def test_execute_long_exposes_both_fields(self):
        client = MagicMock()
        client.execute_async_submit.return_value = "execute-1"
        client.get_request_result.return_value = {
            "request_id": "execute-1", "status": "completed", "success": True,
            "result": 3, "output": [], "duration_ms": 900,
            "queue_wait_ms": 15000, "exec_ms": 900,
        }
        result = execute_long(client, "3;", timeout=5)
        self.assertEqual(result.queue_wait_ms, 15000)
        self.assertEqual(result.exec_ms, 900)


class TestRenderTiming(unittest.TestCase):
    def test_sse_complete_event_exposes_both_fields(self):
        client = MagicMock()
        client.render_submit.return_value = {"request_id": "rnd-1"}
        resp = MagicMock()
        resp.iter_lines.return_value = [
            b'event: complete',
            b'data: {"output_path": "C:/out.png", "duration_ms": 9800,'
            b' "queue_wait_ms": 40, "exec_ms": 9800}',
            b'',
        ]
        client.stream_render_progress.return_value = resp
        result = render(client, "C:/out.png")
        self.assertEqual(result.queue_wait_ms, 40)
        self.assertEqual(result.exec_ms, 9800)

    def test_polling_fallback_exposes_both_fields(self):
        client = MagicMock()
        client.render_submit.return_value = {"request_id": "rnd-2"}
        client.stream_render_progress.return_value = None
        client.get_request_result.return_value = {
            "success": True, "result": {"output_path": "C:/out.png"},
            "duration_ms": 500, "queue_wait_ms": 3, "exec_ms": 500,
        }
        result = render(client, "C:/out.png")
        self.assertEqual(result.queue_wait_ms, 3)
        self.assertEqual(result.exec_ms, 500)


class TestAsyncRenderTiming(unittest.IsolatedAsyncioTestCase):
    async def test_aio_polling_fallback_exposes_both_fields(self):
        from dazpy._render_api_aio import _wait_render_sse_async

        async def no_stream(*_args, **_kwargs):
            raise RuntimeError("SSE unavailable")
            yield  # pragma: no cover  (makes this an async generator)

        async def result(*_args, **_kwargs):
            return {"success": True, "result": {"output_path": "C:/out.png"},
                    "duration_ms": 500, "queue_wait_ms": 8, "exec_ms": 500}

        client = MagicMock()
        client.stream_render_progress = no_stream
        client.get_request_result = result
        rendered = await _wait_render_sse_async(client, "rnd-3", timeout=5)
        self.assertEqual(rendered.queue_wait_ms, 8)
        self.assertEqual(rendered.exec_ms, 500)
        self.assertEqual(rendered.request_id, "rnd-3")


if __name__ == "__main__":
    unittest.main()
