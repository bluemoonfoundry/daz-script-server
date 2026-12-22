"""Unit tests for dazpy.aio.AsyncDazClient — mocked httpx.AsyncClient, no live server."""
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

import pytest
import respx

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx

from dazpy import exceptions
from dazpy._result import ExecutionResult
from dazpy.aio import AsyncDazClient
from dazpy_fakes import async_client


def _client_with_mock_http(token: str = "") -> tuple[AsyncDazClient, MagicMock]:
    return async_client(token=token)


def _mock_resp(status_code: int = 200, json_data: dict | None = None, headers: dict | None = None):
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.text = str(json_data)
    resp.headers = headers or {}
    return resp


class TestAsyncDazClientExecute:
    @pytest.mark.asyncio
    async def test_execute_success(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"success": True, "result": 2, "output": [], "request_id": "abc", "duration_ms": 1.5}
        )
        result = await client.execute("1 + 1;")
        assert isinstance(result, ExecutionResult)
        assert result.value == 2
        assert result.request_id == "abc"
        mock_http.post.assert_awaited_once()
        args, kwargs = mock_http.post.call_args
        assert args[0] == "http://127.0.0.1:18811/execute"
        assert kwargs["json"] == {"script": "1 + 1;"}

    @pytest.mark.asyncio
    async def test_execute_passes_args(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(json_data={"success": True, "result": None, "request_id": "x"})
        await client.execute("f();", args={"a": 1})
        _, kwargs = mock_http.post.call_args
        assert kwargs["json"] == {"script": "f();", "args": {"a": 1}}

    @pytest.mark.asyncio
    async def test_execute_file(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(json_data={"success": True, "result": 1, "request_id": "x"})
        await client.execute_file("C:/scripts/foo.dsa")
        _, kwargs = mock_http.post.call_args
        assert kwargs["json"] == {"scriptFile": "C:/scripts/foo.dsa"}

    @pytest.mark.asyncio
    async def test_execute_file_async_submit(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"request_id": "execute-file-123", "status": "queued"}
        )
        request_id = await client.execute_file_async_submit(
            "C:/scripts/foo.dsa",
            args={"mode": "probe"},
            report_file="C:/runs/probe/job.jsonl",
        )
        assert request_id == "execute-file-123"
        args, kwargs = mock_http.post.call_args
        assert args[0] == "http://127.0.0.1:18811/execute/async"
        assert kwargs["json"] == {
            "scriptFile": "C:/scripts/foo.dsa",
            "args": {"mode": "probe"},
            "reportFile": "C:/runs/probe/job.jsonl",
        }

    @pytest.mark.asyncio
    async def test_registered_script_protocol(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.side_effect = [
            _mock_resp(json_data={"success": True, "id": "scene-info"}),
            _mock_resp(json_data={"success": True, "result": 42, "output": []}),
            _mock_resp(json_data={"request_id": "script-1", "status": "queued"}),
        ]
        registered = await client.register_script("scene-info", "1;", "Scene info")
        executed = await client.execute_registered("scene-info", {"detail": True})
        request_id = await client.execute_registered_async_submit(
            "scene-info", {"detail": True}, report_file="C:/run/job.jsonl"
        )
        assert registered["id"] == "scene-info"
        assert executed.value == 42
        assert request_id == "script-1"
        assert mock_http.post.call_args.kwargs["json"] == {
            "args": {"detail": True}, "reportFile": "C:/run/job.jsonl"
        }

    @pytest.mark.asyncio
    async def test_auth_error_401(self):
        client, mock_http = _client_with_mock_http(token="bad")
        mock_http.post.return_value = _mock_resp(status_code=401, json_data={"error": "Unauthorized"})
        with pytest.raises(exceptions.AuthenticationError):
            await client.execute("1;")

    @pytest.mark.asyncio
    async def test_script_runtime_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"success": False, "error": "TypeError: undefined is not a function", "request_id": "abc"}
        )
        with pytest.raises(exceptions.ScriptRuntimeError) as excinfo:
            await client.execute("bad();")
        assert excinfo.value.request_id == "abc"

    @pytest.mark.asyncio
    async def test_script_syntax_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"success": False, "error": "SyntaxError at Line 3: unexpected token", "request_id": "def"}
        )
        with pytest.raises(exceptions.ScriptSyntaxError):
            await client.execute("{bad syntax")

    @pytest.mark.asyncio
    async def test_studio_busy_error_503(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            status_code=503,
            json_data={
                "success": False,
                "error_code": "STUDIO_BUSY",
                "error": "DAZ Studio's main thread is busy; please retry shortly",
                "detail": "DAZ Studio is currently loading a scene",
            },
            headers={"Retry-After": "2"},
        )
        with pytest.raises(exceptions.StudioBusyError) as excinfo:
            await client.execute("1+1;")
        assert isinstance(excinfo.value, exceptions.DazBusyError)
        assert excinfo.value.retry_after == 2.0

    @pytest.mark.asyncio
    async def test_connect_error_maps_to_dazpy_connection_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.side_effect = httpx.ConnectError("boom", request=MagicMock())
        with pytest.raises(exceptions.ConnectionError):
            await client.execute("1;")

    @pytest.mark.asyncio
    async def test_other_transport_error_maps_to_dazpy_connection_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.side_effect = httpx.ReadError("broken response", request=MagicMock())
        with pytest.raises(exceptions.ConnectionError):
            await client.execute("1;")

    @pytest.mark.asyncio
    async def test_timeout_error_maps_to_dazpy_timeout_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.side_effect = httpx.TimeoutException("boom", request=MagicMock())
        with pytest.raises(exceptions.TimeoutError):
            await client.execute("1;")

    @pytest.mark.asyncio
    async def test_execute_timeout_overrides_client_timeout(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(json_data={"success": True, "result": 1, "output": []})
        await client.execute("1;", timeout=300.0)
        assert mock_http.post.call_args.kwargs["timeout"] == 300.0

    @pytest.mark.asyncio
    async def test_timeout_error_reports_the_timeout_that_applied(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.side_effect = httpx.TimeoutException("boom", request=MagicMock())
        with pytest.raises(exceptions.TimeoutError, match="after 300.0s"):
            await client.execute("1;", timeout=300.0)


class TestAsyncDazClientExecuteBatchAsync:
    @pytest.mark.asyncio
    async def test_submits_one_request_for_multiple_operations(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"request_id": "batch-async-1", "status": "queued"}
        )

        request_id = await client.execute_batch_async([
            {"body_lines": ["var x = 1;"], "result_expression": "x"},
            {"body_lines": ["var y = 2;"], "result_expression": "y"},
        ])

        assert request_id == "batch-async-1"
        mock_http.post.assert_awaited_once()
        args, kwargs = mock_http.post.call_args
        assert args[0] == "http://127.0.0.1:18811/execute/async"
        submitted_script = kwargs["json"]["script"]
        assert "var x = 1;" in submitted_script
        assert "var y = 2;" in submitted_script
        assert '"_r0"' in submitted_script
        assert '"_r1"' in submitted_script

    @pytest.mark.asyncio
    async def test_passes_args_through(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"request_id": "batch-async-2", "status": "queued"}
        )

        await client.execute_batch_async(
            [{"body_lines": [], "result_expression": "1"}],
            args={"mode": "probe"},
            report_file="C:/runs/probe/batch.jsonl",
        )

        _, kwargs = mock_http.post.call_args
        assert kwargs["json"]["args"] == {"mode": "probe"}
        assert kwargs["json"]["reportFile"] == "C:/runs/probe/batch.jsonl"


class TestAsyncDazClientRequests:
    @pytest.mark.asyncio
    async def test_get_request_status_not_found(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(status_code=404)
        result = await client.get_request_status("nope")
        assert result == {"status": "not_found"}

    @pytest.mark.asyncio
    async def test_get_request_status(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(json_data={"status": "running"})
        result = await client.get_request_status("abc")
        assert result == {"status": "running"}

    @pytest.mark.asyncio
    async def test_cancel_request_true(self):
        client, mock_http = _client_with_mock_http()
        mock_http.delete.return_value = _mock_resp(status_code=200)
        assert await client.cancel_request("abc") is True

    @pytest.mark.asyncio
    async def test_cancel_request_false_on_http_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.delete.side_effect = httpx.ConnectError("boom", request=MagicMock())
        assert await client.cancel_request("abc") is False

    @pytest.mark.asyncio
    async def test_cancel_render_does_not_cancel_script_request(self):
        client, mock_http = _client_with_mock_http()
        assert await client.cancel_render("script-1") is False
        mock_http.post.assert_not_awaited()
        mock_http.delete.assert_not_awaited()


class TestAsyncDazClientRender:
    @pytest.mark.asyncio
    async def test_render_submit(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(
            json_data={"request_id": "r1", "status": "queued", "submitted_at": "now"}
        )
        result = await client.render_submit("C:/out.png", camera="Front Camera")
        assert result["request_id"] == "r1"
        _, kwargs = mock_http.post.call_args
        assert kwargs["json"]["camera"] == "Front Camera"


class TestAsyncDazClientHealth:
    @pytest.mark.asyncio
    async def test_status(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(json_data={"running": True})
        result = await client.status()
        assert result == {"running": True}

    @pytest.mark.asyncio
    async def test_status_auth_error(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(status_code=403, json_data={"error": "blocked"})
        with pytest.raises(exceptions.AuthenticationError):
            await client.status()


class TestAsyncDazClientContextManager:
    @pytest.mark.asyncio
    async def test_context_manager_closes_http_client(self):
        client, mock_http = _client_with_mock_http()
        async with client:
            pass
        mock_http.aclose.assert_awaited_once()


class TestAsyncDazClientRealHttpxWiring:
    """End-to-end sanity check against a real httpx.AsyncClient, mocked at the transport layer."""

    @pytest.mark.asyncio
    @respx.mock
    async def test_execute_over_real_transport(self):
        respx.post("http://127.0.0.1:18811/execute").mock(
            return_value=httpx.Response(200, json={"success": True, "result": 3, "request_id": "r"})
        )
        async with AsyncDazClient() as client:
            result = await client.execute("1 + 2;")
        assert result.value == 3

    @pytest.mark.asyncio
    @respx.mock
    async def test_submit_sends_identity_headers(self):
        route = respx.post("http://127.0.0.1:18811/execute/async").mock(
            return_value=httpx.Response(200, json={"request_id": "execute-1", "status": "queued"})
        )
        async with AsyncDazClient() as client:
            rid = await client.execute_async_submit(
                "1;", idempotency_key="job-42", correlation_id="trace-7")
        assert rid == "execute-1"
        sent = route.calls.last.request.headers
        assert sent["Idempotency-Key"] == "job-42"
        assert sent["X-Correlation-Id"] == "trace-7"

    @pytest.mark.asyncio
    @respx.mock
    async def test_generic_server_rejection_is_typed(self):
        respx.get("http://127.0.0.1:18811/status").mock(
            return_value=httpx.Response(409, json={"error": "request conflict"})
        )
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.ServerResponseError) as raised:
                await client.status()
        assert raised.value.status_code == 409
        assert str(raised.value) == "request conflict"

    @pytest.mark.asyncio
    @respx.mock
    async def test_scene_event_connection_failure_is_typed(self):
        respx.get("http://127.0.0.1:18811/scene/events").mock(
            side_effect=httpx.ConnectError("refused")
        )
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.ConnectionError):
                _ = [event async for event in client.stream_scene_events(["scene"])]

    @pytest.mark.asyncio
    @respx.mock
    async def test_stream_render_progress_parses_sse(self):
        sse_body = (
            b"event: progress\ndata: {\"pct\": 50}\n\n"
            b"event: complete\ndata: {\"output_path\": \"C:/out.png\"}\n\n"
        )
        respx.get("http://127.0.0.1:18811/render/r1/progress").mock(
            return_value=httpx.Response(200, content=sse_body, headers={"content-type": "text/event-stream"})
        )
        async with AsyncDazClient() as client:
            events = [e async for e in client.stream_render_progress("r1")]
        assert events == [
            ("progress", {"pct": 50}),
            ("complete", {"output_path": "C:/out.png"}),
        ]

    @pytest.mark.asyncio
    @respx.mock
    async def test_stream_render_progress_flushes_final_event_at_eof(self):
        sse_body = b'event: complete\ndata: {"output_path": "C:/out.png"}'
        respx.get("http://127.0.0.1:18811/render/r1/progress").mock(
            return_value=httpx.Response(
                200, content=sse_body, headers={"content-type": "text/event-stream"}
            )
        )
        async with AsyncDazClient() as client:
            events = [e async for e in client.stream_render_progress("r1")]
        assert events == [("complete", {"output_path": "C:/out.png"})]

    @pytest.mark.asyncio
    @respx.mock
    async def test_render_forwards_animation_frame_progress(self):
        from dazpy.aio import render

        respx.post("http://127.0.0.1:18811/render").mock(
            return_value=httpx.Response(200, json={"request_id": "rnd-1", "status": "queued"})
        )
        sse_body = (
            b'event: progress\ndata: {"request_id": "rnd-1", "percent": 0.0, "frame": 1, "total_frames": 2}\n\n'
            b'event: progress\ndata: {"request_id": "rnd-1", "percent": 50.0, "frame": 2, "total_frames": 2}\n\n'
            b'event: complete\ndata: {"output_path": "C:/out_0001.png", "duration_ms": 10}\n\n'
        )
        respx.get("http://127.0.0.1:18811/render/rnd-1/progress").mock(
            return_value=httpx.Response(200, content=sse_body, headers={"content-type": "text/event-stream"})
        )

        seen = []
        async with AsyncDazClient() as client:
            result = await render(client, "C:/out_{frame}.png", on_progress=seen.append)

        assert result.success
        assert result.output_path == "C:/out_0001.png"
        assert [e["frame"] for e in seen] == [1, 2]
        assert seen[1]["percent"] == 50.0

    @pytest.mark.asyncio
    @respx.mock
    async def test_render_variants_reports_batch_progress(self):
        from dazpy._render_api import RenderVariant
        from dazpy.aio import render_variants

        respx.post("http://127.0.0.1:18811/render/batch").mock(
            return_value=httpx.Response(200, json={"request_ids": ["r1", "r2"], "total": 2})
        )
        respx.get("http://127.0.0.1:18811/render/r1/progress").mock(
            return_value=httpx.Response(
                200,
                content=b'event: complete\ndata: {"output_path": "C:/a.png"}\n\n',
                headers={"content-type": "text/event-stream"},
            )
        )
        respx.get("http://127.0.0.1:18811/render/r2/progress").mock(
            return_value=httpx.Response(
                200,
                content=b'event: complete\ndata: {"output_path": "C:/b.png"}\n\n',
                headers={"content-type": "text/event-stream"},
            )
        )

        seen = []
        async with AsyncDazClient() as client:
            results = await render_variants(
                client,
                [RenderVariant("C:/a.png"), RenderVariant("C:/b.png")],
                on_progress=lambda done, total: seen.append((done, total)),
            )

        assert [r.output_path for r in results] == ["C:/a.png", "C:/b.png"]
        assert seen == [(1, 2), (2, 2)]


_BASE = "http://127.0.0.1:18811"


def _ok_execute(headers=None):
    return httpx.Response(
        200, json={"success": True, "result": 1, "request_id": "r"}, headers=headers or {}
    )


class TestAsyncServerVersionCheck:
    @pytest.fixture(autouse=True)
    def _versions(self, monkeypatch):
        monkeypatch.setattr("dazpy._version.client_version", lambda: "2.13.0")
        monkeypatch.setattr("dazpy._version.MIN_SERVER_VERSION", "2.12")

    @staticmethod
    def _version_warnings(caught):
        return [w for w in caught if issubclass(w.category, exceptions.ServerVersionWarning)]

    @pytest.mark.asyncio
    @respx.mock
    async def test_older_than_minimum_warns_once(self):
        import warnings

        status = respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"running": True, "version": "2.11.0"})
        )
        respx.post(f"{_BASE}/execute").mock(return_value=_ok_execute())
        async with AsyncDazClient(token="") as client:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                await client.execute("1;")
                await client.execute("1;")
            assert len(self._version_warnings(caught)) == 1
            assert "2.12 or newer" in str(self._version_warnings(caught)[0].message)
            assert client.version_check.compatible is False
            assert await client.get_server_version() == "2.11.0"
        assert status.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_plugin_one_minor_behind_does_not_warn(self):
        import warnings

        respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"version": "2.12.0"})
        )
        respx.post(f"{_BASE}/execute").mock(return_value=_ok_execute())
        async with AsyncDazClient(token="") as client:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                await client.execute("1;")
            assert self._version_warnings(caught) == []
            assert client.version_check.compatible is True

    @pytest.mark.asyncio
    @respx.mock
    async def test_unreachable_first_check_retries(self):
        status = respx.get(f"{_BASE}/status").mock(side_effect=[
            httpx.ConnectError("down"),
            httpx.Response(200, json={"version": "2.12.0"}),
        ])
        respx.post(f"{_BASE}/execute").mock(return_value=_ok_execute())
        async with AsyncDazClient(token="") as client:
            await client.execute("1;")
            await client.execute("1;")
            assert client.version_check is not None
        assert status.call_count == 2

    @pytest.mark.asyncio
    @respx.mock
    async def test_transport_failure_triggers_recheck(self):
        status = respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"version": "2.12.0"})
        )
        execute = respx.post(f"{_BASE}/execute")
        execute.mock(return_value=_ok_execute())
        async with AsyncDazClient(token="") as client:
            await client.execute("1;")
            execute.mock(side_effect=httpx.ConnectError("gone"))
            with pytest.raises(exceptions.ConnectionError):
                await client.execute("1;")
            execute.mock(side_effect=None, return_value=_ok_execute())
            await client.execute("1;")
        assert status.call_count == 2

    @pytest.mark.asyncio
    @respx.mock
    async def test_instance_change_triggers_recheck(self):
        status = respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"version": "2.12.0", "server_instance_id": "i1"})
        )
        execute = respx.post(f"{_BASE}/execute")
        execute.mock(return_value=_ok_execute({"X-Server-Instance-Id": "i1"}))
        async with AsyncDazClient(token="") as client:
            await client.execute("1;")
            execute.mock(return_value=_ok_execute({"X-Server-Instance-Id": "i2"}))
            await client.execute("1;")
            assert status.call_count == 1
            await client.execute("1;")
        assert status.call_count == 2

    @pytest.mark.asyncio
    @respx.mock
    async def test_concurrent_first_requests_single_status(self):
        import asyncio

        async def slow_status(request):
            await asyncio.sleep(0.05)
            return httpx.Response(200, json={"version": "2.12.0"})

        status = respx.get(f"{_BASE}/status").mock(side_effect=slow_status)
        respx.post(f"{_BASE}/execute").mock(return_value=_ok_execute())
        async with AsyncDazClient(token="") as client:
            await asyncio.gather(*(client.execute("1;") for _ in range(5)))
        assert status.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_callback_exception_does_not_break_request(self):
        def boom(_check):
            raise RuntimeError("callback failed")

        respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"version": "2.12.0"})
        )
        respx.post(f"{_BASE}/execute").mock(return_value=_ok_execute())
        async with AsyncDazClient(token="", on_version_check=boom) as client:
            assert (await client.execute("1;")).value == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_delete_as_first_request_checks_version(self):
        status = respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"running": True, "version": "2.11.0"})
        )
        respx.delete(f"{_BASE}/requests/abcd1234").mock(
            return_value=httpx.Response(200, json={"status": "cancelled"})
        )
        async with AsyncDazClient(token="") as client:
            with pytest.warns(exceptions.ServerVersionWarning, match="2.11.0"):
                await client.cancel_request_detail("abcd1234")
        assert status.call_count == 1

    @pytest.mark.asyncio
    @respx.mock
    async def test_check_version_false_skips_status(self):
        status = respx.get(f"{_BASE}/status").mock(
            return_value=httpx.Response(200, json={"version": "1.0.0"})
        )
        respx.post(f"{_BASE}/execute").mock(return_value=_ok_execute())
        async with AsyncDazClient(token="", check_version=False) as client:
            await client.execute("1;")
            assert client.version_check is None
        assert status.call_count == 0


class TestAsyncDazClientCapabilities:
    @pytest.mark.asyncio
    async def test_capabilities_gets_endpoint(self):
        client, mock_http = _client_with_mock_http()
        doc = {"schema_version": 1, "features": {"async": True}}
        mock_http.get.return_value = _mock_resp(json_data=doc)
        assert await client.capabilities() == doc
        assert mock_http.get.call_args[0][0].endswith("/capabilities")

    @pytest.mark.asyncio
    async def test_capabilities_404_on_old_server(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(status_code=404, json_data={"error": "not found"})
        with pytest.raises(exceptions.ServerResponseError) as ei:
            await client.capabilities()
        assert ei.value.status_code == 404


class TestAsyncDazClientArtifacts:
    """GET /artifacts/{id}[/{artifact_id}] over a real httpx transport (5d6f.7)."""

    @pytest.mark.asyncio
    @respx.mock
    async def test_list_artifacts(self):
        body = {"success": True, "request_id": "rnd-1", "count": 0, "artifacts": []}
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1").mock(
            return_value=httpx.Response(200, json=body))
        async with AsyncDazClient() as client:
            assert await client.list_artifacts("rnd-1") == body

    @pytest.mark.asyncio
    @respx.mock
    async def test_download_bytes_with_range(self):
        route = respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(206, content=b"PNG",
                                        headers={"Content-Range": "bytes 0-2/10"}))
        async with AsyncDazClient() as client:
            data = await client.download_artifact("rnd-1", 0, byte_range=(0, 2))
        assert data == b"PNG"
        assert route.calls.last.request.headers["Range"] == "bytes=0-2"

    @pytest.mark.asyncio
    @respx.mock
    async def test_download_to_file(self, tmp_path):
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=b"PNGDATA"))
        dest = tmp_path / "out.png"
        async with AsyncDazClient() as client:
            assert await client.download_artifact("rnd-1", "0", dest) == str(dest)
        assert dest.read_bytes() == b"PNGDATA"

    @pytest.mark.asyncio
    @respx.mock
    async def test_interrupted_download_keeps_existing_file_and_cleans_up(self, tmp_path):
        async def broken():
            yield b"PAR"
            raise httpx.ReadError("link dropped")

        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=broken()))
        dest = tmp_path / "out.png"
        dest.write_bytes(b"COMPLETE-OLD")
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.DazError):
                await client.download_artifact("rnd-1", "0", dest)
        assert dest.read_bytes() == b"COMPLETE-OLD"
        assert [p.name for p in tmp_path.iterdir()] == ["out.png"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_interrupted_download_leaves_no_file_when_none_existed(self, tmp_path):
        async def broken():
            yield b"PAR"
            raise httpx.ReadError("link dropped")

        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=broken()))
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.DazError):
                await client.download_artifact("rnd-1", "0", tmp_path / "out.png")
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.asyncio
    @respx.mock
    async def test_short_body_against_content_length_is_not_published(self, tmp_path):
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=b"PNGDATA",
                                        headers={"Content-Length": "100"}))
        dest = tmp_path / "out.png"
        dest.write_bytes(b"COMPLETE-OLD")
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.DazError):
                await client.download_artifact("rnd-1", "0", dest)
        assert dest.read_bytes() == b"COMPLETE-OLD"
        assert [p.name for p in tmp_path.iterdir()] == ["out.png"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_download_replaces_existing_destination_on_success(self, tmp_path):
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=b"PNGDATA"))
        dest = tmp_path / "out.png"
        dest.write_bytes(b"OLD")
        async with AsyncDazClient() as client:
            await client.download_artifact("rnd-1", "0", dest)
        assert dest.read_bytes() == b"PNGDATA"
        assert [p.name for p in tmp_path.iterdir()] == ["out.png"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_thumbnail(self, tmp_path):
        route = respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=b"\x89PNG",
                                        headers={"Content-Type": "image/png"}))
        async with AsyncDazClient() as client:
            assert await client.get_artifact_thumbnail("rnd-1", 0, 64) == b"\x89PNG"
            dest = tmp_path / "t.jpg"
            assert await client.get_artifact_thumbnail(
                "rnd-1", "0", format="jpeg", dest=dest) == str(dest)
        assert dest.read_bytes() == b"\x89PNG"
        first, second = route.calls[0].request.url.params, route.calls[1].request.url.params
        assert (first["thumbnail"], first["format"]) == ("64", "png")
        assert (second["thumbnail"], second["format"]) == ("256", "jpeg")

    @pytest.mark.asyncio
    @respx.mock
    async def test_thumbnail_unsupported_raises_typed_error(self):
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(422, json={
                "success": False, "error_code": "THUMBNAIL_UNSUPPORTED",
                "error": "no decoder", "retryable": False}))
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.ServerResponseError) as ei:
                await client.get_artifact_thumbnail("rnd-1", "0")
        assert ei.value.status_code == 422
        assert ei.value.error_code == "THUMBNAIL_UNSUPPORTED"

    @pytest.mark.asyncio
    @respx.mock
    async def test_unavailable_artifact_raises_typed_error(self):
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(410, json={
                "success": False, "error_code": "ARTIFACT_UNAVAILABLE",
                "error": "gone", "retryable": False}))
        async with AsyncDazClient() as client:
            with pytest.raises(exceptions.ServerResponseError) as ei:
                await client.download_artifact("rnd-1", "0")
        assert ei.value.status_code == 410
        assert ei.value.error_code == "ARTIFACT_UNAVAILABLE"

    @pytest.mark.asyncio
    @respx.mock
    async def test_download_artifacts(self, tmp_path):
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1").mock(
            return_value=httpx.Response(200, json={"artifacts": [
                {"artifact_id": "0", "available": True, "filename": "a.png"},
                {"artifact_id": "1", "available": False, "filename": "b.png"},
            ]}))
        respx.get("http://127.0.0.1:18811/artifacts/rnd-1/0").mock(
            return_value=httpx.Response(200, content=b"A"))
        async with AsyncDazClient() as client:
            paths = await client.download_artifacts("rnd-1", tmp_path)
        assert [os.path.basename(p) for p in paths] == ["0_a.png"]
        assert (tmp_path / "0_a.png").read_bytes() == b"A"


class TestAsyncScriptRegistryAndGeometry:
    """GET /scripts, DELETE /scripts/{id}, POST /geometry/frames (5d6f.25)."""

    @pytest.mark.asyncio
    async def test_list_scripts(self):
        client, mock_http = _client_with_mock_http()
        scripts = [{"name": "scene-info", "registered_at": "2026-11-14T10:00:00"}]
        mock_http.get.return_value = _mock_resp(json_data={"scripts": scripts, "count": 1})
        assert await client.list_scripts() == scripts
        assert mock_http.get.call_args.args[0] == "http://127.0.0.1:18811/scripts"

    @pytest.mark.asyncio
    async def test_delete_script(self):
        client, mock_http = _client_with_mock_http()
        mock_http.delete.return_value = _mock_resp(json_data={"success": True, "id": "scene-info"})
        assert await client.delete_script("scene-info") is True
        assert mock_http.delete.call_args.args[0] == "http://127.0.0.1:18811/scripts/scene-info"

    @pytest.mark.asyncio
    async def test_delete_unknown_script(self):
        client, mock_http = _client_with_mock_http()
        mock_http.delete.return_value = _mock_resp(
            status_code=404, json_data={"error_code": "SCRIPT_NOT_FOUND", "error": "Unknown script"})
        assert await client.delete_script("nope", missing_ok=True) is False
        with pytest.raises(exceptions.ServerResponseError) as excinfo:
            await client.delete_script("nope")
        assert excinfo.value.error_code == "SCRIPT_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_export_geometry_frames(self):
        import struct
        payload = struct.pack("<4s7I", b"DZGF", 1, 1, 1, 1, 0, 0, 0)
        payload += struct.pack("<i", 7) + struct.pack("<3f", 1, 2, 3) + struct.pack("<3f", 4, 5, 6)
        client, mock_http = _client_with_mock_http()
        resp = _mock_resp()
        resp.content = payload
        mock_http.post.return_value = resp
        gf = await client.export_geometry_frames([7], bones=["head"], scene_update=False)
        assert mock_http.post.call_args.args[0] == "http://127.0.0.1:18811/geometry/frames"
        assert mock_http.post.call_args.kwargs["json"] == {
            "frames": [7], "bones": ["head"], "sceneUpdate": False}
        assert mock_http.post.call_args.kwargs["timeout"] == 30.0  # the client default
        assert gf.frame(7) == [(1.0, 2.0, 3.0)]
        assert gf.bone("head") == [(4.0, 5.0, 6.0)]

    @pytest.mark.asyncio
    async def test_export_geometry_frames_timeout_override(self):
        import struct
        client, mock_http = _client_with_mock_http()
        resp = _mock_resp()
        resp.content = struct.pack("<4s7I", b"DZGF", 1, 1, 0, 0, 0, 0, 0) + struct.pack("<i", 0)
        mock_http.post.return_value = resp
        await client.export_geometry_frames([0], timeout=90)
        assert mock_http.post.call_args.kwargs["timeout"] == 90


class TestAsyncDialog:
    """GET /dialog, POST /dialog/respond (dhu.1)."""

    @pytest.mark.asyncio
    async def test_dialog(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(json_data={"active": False})
        assert await client.dialog() == {"active": False}
        assert mock_http.get.call_args.args[0] == "http://127.0.0.1:18811/dialog"

    @pytest.mark.asyncio
    async def test_respond_to_dialog(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(json_data={"success": True, "clicked": "Yes"})
        assert (await client.respond_to_dialog("Yes", title="Save Changes?"))["clicked"] == "Yes"
        assert mock_http.post.call_args.args[0] == "http://127.0.0.1:18811/dialog/respond"
        assert mock_http.post.call_args.kwargs["json"] == {"button": "Yes", "title": "Save Changes?"}

    @pytest.mark.asyncio
    async def test_dialog_rules(self):
        client, mock_http = _client_with_mock_http()
        mock_http.get.return_value = _mock_resp(json_data={"success": True, "rules": []})
        assert (await client.dialog_rules())["rules"] == []
        assert mock_http.get.call_args.args[0] == "http://127.0.0.1:18811/dialog/rules"

    @pytest.mark.asyncio
    async def test_add_dialog_rule(self):
        client, mock_http = _client_with_mock_http()
        mock_http.post.return_value = _mock_resp(json_data={"success": True, "enabled": True})
        assert (await client.add_dialog_rule(" Joint Limits ", "No"))["enabled"] is True
        assert mock_http.post.call_args.args[0] == "http://127.0.0.1:18811/dialog/rules"
        assert mock_http.post.call_args.kwargs["json"] == {"title": "Joint Limits", "button": "No"}

    @pytest.mark.asyncio
    async def test_add_dialog_rule_empty_raises(self):
        client, mock_http = _client_with_mock_http()
        with pytest.raises(ValueError):
            await client.add_dialog_rule("Joint Limits", "")
        mock_http.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_remove_dialog_rule(self):
        client, mock_http = _client_with_mock_http()
        mock_http.delete.return_value = _mock_resp(json_data={"success": True, "removed": False})
        assert (await client.remove_dialog_rule("A & B?"))["removed"] is False
        assert mock_http.delete.call_args.args[0] == "http://127.0.0.1:18811/dialog/rules?title=A%20%26%20B%3F"

    @pytest.mark.asyncio
    async def test_423_maps_to_modal_blocked_error(self):
        client, mock_http = _client_with_mock_http()
        modal = {"active": True, "title": "Oops", "buttons": ["OK"]}
        mock_http.post.return_value = _mock_resp(status_code=423, json_data={
            "success": False, "error_code": "MODAL_BLOCKED", "error": "blocked",
            "retryable": False, "modal": modal})
        with pytest.raises(exceptions.ModalBlockedError) as excinfo:
            await client.execute("1;")
        assert excinfo.value.buttons == ["OK"]
