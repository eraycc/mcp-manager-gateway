import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

from mcp_manager.gateway.runtime import Runtime
from mcp_manager.core.services import ServerSpec
from mcp_manager.protocol.transports import RestConnection, connect


@pytest.mark.asyncio
async def test_rest_preserves_types_and_maps_response():
    def handle(request):
        assert request.url.path == "/items/hello%20world" or request.url.path == "/items/hello world"
        assert json.loads(request.content) == {"active": True, "count": 3}
        return httpx.Response(200, json={"result": {"id": 9, "ok": True}})
    config = {"tools": [{"name": "create", "inputSchema": {"type": "object"},
              "request": {"method": "POST", "url": "https://example.test/items/{name}",
                          "json": {"active": "{active}", "count": "{count}"}},
              "response": {"pointer": "/result"}}]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await RestConnection(config, client).call("create", {"name": "hello world", "active": True, "count": 3})
    assert result["structuredContent"] == {"id": 9, "ok": True}
    assert not result.get("isError", False)


@pytest.mark.asyncio
async def test_rest_http_error_is_tool_error():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(409, json={"error": "conflict"}))) as client:
        connection = RestConnection({"tools": [{"name": "x", "request": {"url": "https://example.test/x"}}]}, client)
        result = await connection.call("x", {})
        assert result["isError"] is True


@pytest.mark.asyncio
async def test_android_stdio_uses_posix_transport(monkeypatch):
    from mcp_manager.protocol import posix_transport, transports

    wrapped_source = object()
    client_sources = []

    received_budgets = []

    def wrap_source(source, *, max_message_bytes):
        received_budgets.append(max_message_bytes)
        return wrapped_source

    class FakeClient:
        def __init__(self, source, **kwargs):
            client_sources.append(source)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    monkeypatch.setattr(transports.sys, "platform", "android")
    monkeypatch.setattr(posix_transport, "posix_stdio", wrap_source)
    monkeypatch.setattr(transports, "Client", FakeClient)
    spec = ServerSpec(id="android", transport="stdio", config={"command": "ignored",
        "discovery_max_message_bytes": 12345})

    async with transports.connect(spec):
        pass

    assert client_sources == [wrapped_source]
    assert received_budgets == [12345]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows uses the MCP SDK stdio transport")
async def test_stdio_startup_logs_do_not_emit_jsonrpc_tracebacks(caplog):
    fixture = Path(__file__).parents[2] / "fixtures" / "echo_server.py"
    script = """
import runpy, sys
print("[INFO] [fixture] Starting MCP server", flush=True)
print("Server connected and ready", flush=True)
print('{"jsonrpc":"2.0",', flush=True)
runpy.run_path(sys.argv[1], run_name="__main__")
"""
    spec = ServerSpec(
        id="noisy-stdio",
        transport="stdio",
        config={"command": sys.executable, "args": ["-c", script, str(fixture)]},
    )

    async with connect(spec) as connection:
        result = await connection.call("echo", {"value": "你好"})
    assert result["content"][0]["text"] == "你好"

    records = [record for record in caplog.records if record.name == "mcp.client.stdio"]
    warnings = [record for record in records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "noisy-stdio" in warnings[0].getMessage()
    assert "stderr" in warnings[0].getMessage()
    assert warnings[0].exc_info is None
    parse_errors = [record for record in records if record.levelno == logging.ERROR]
    assert len(parse_errors) == 1
    assert parse_errors[0].exc_info is not None
    assert "Starting MCP server" not in caplog.text
    assert "Server connected and ready" not in caplog.text


@pytest.mark.asyncio
async def test_real_stdio_fixture():
    runtime = Runtime(connect)
    lease = runtime.create_lease("u", "t")
    fixture = Path(__file__).parents[2] / "fixtures" / "echo_server.py"
    server = ServerSpec(id="echo", transport="stdio", config={"command": sys.executable, "args": [str(fixture)], "startup_timeout": 20})
    catalog = await runtime.discover(server, lease.id)
    assert any(t["name"] == "echo" for t in catalog["tools"])
    result = await runtime.call(server, lease.id, "echo", {"value": "你好"})
    assert result["content"][0]["text"] == "你好"
    await runtime.release(lease.id)
    assert runtime.status() == []
    await runtime.close()
