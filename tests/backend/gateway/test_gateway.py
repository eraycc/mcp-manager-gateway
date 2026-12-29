import asyncio
import socket
import sys
from pathlib import Path

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from mcp_manager.app import create_app
from mcp_manager.config import Settings


@pytest.fixture
async def running_gateway(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    app = create_app(Settings(data_dir=tmp_path, database_url="", secret_key="test-key", public_url=url))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(30):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Gateway exited before startup")
                await asyncio.sleep(.02)
        # Service creation includes discovery with a 30-second startup budget.
        async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=35) as web:
            response = await web.post("/api/v1/auth/register", json={"username": "admin", "password": "password12345"})
            assert response.status_code == 200
            await web.post("/api/v1/auth/login", json={"username": "admin", "password": "password12345"})
            web.headers["X-CSRF-Token"] = web.cookies["mcp_csrf"]
            fixture = str(Path(__file__).parents[2] / "fixtures/echo_server.py")
            response = await web.post("/api/v1/mcps", json={"name": "Echo", "slug": "echo", "transport": "stdio",
                "config": {"command": sys.executable, "args": [fixture]}})
            assert response.status_code == 200, response.text
            row = response.json()
            assert app.state.runtime.status() == []
            # Creation already discovers and caches tools, then releases lazy
            # instances. Refresh behavior has its own catalog tests.
            assert row["cache_status"] == "ready"
            assert row["tool_count"] > 0
            response = await web.post("/api/v1/tokens", json={"name": "agent", "scope_mode": "all", "discovery_mode": "native"})
            token = response.json()["token"]
            yield app, web, url, token, row
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)
        sock.close()


@pytest.mark.asyncio
async def test_http_cached_directory_call_and_explicit_release(running_gateway):
    app, web, url, token, _row = running_gateway
    headers = {"Authorization": "Bearer " + token}
    lease = (await web.post("/gateway/v1/leases", headers=headers)).json()["id"]
    headers["X-MCP-Manager-Lease"] = lease
    assert not any(r["phase"] == "ready" for r in app.state.runtime.status())
    async with httpx2.AsyncClient(timeout=35, headers=headers, trust_env=False) as http:  # noqa: SIM117 - MCP client depends on HTTP context
        async with Client(streamable_http_client(url + "/mcp", http_client=http), cache=None) as client:
            tools = await client.list_tools()
            assert "echo__echo" in [t.name for t in tools.tools]
            assert not any(r["phase"] == "ready" for r in app.state.runtime.status())
            result = await client.call_tool("echo__echo", {"value": "你好"})
            assert "你好" in result.content[0].text
            assert sum(r["phase"] == "ready" for r in app.state.runtime.status()) == 1
    await check_dashboard_scopes(web, url)
    response = await web.delete("/gateway/v1/leases/" + lease, headers={"Authorization": "Bearer " + token})
    assert response.status_code == 200, response.text
    assert not any(r["phase"] == "ready" for r in app.state.runtime.status())
    stats = (await web.get("/api/v1/dashboard")).json()
    assert stats["calls"] == 1 and stats["success"] == 1


async def check_dashboard_scopes(admin, url):
    """The admin has one running service and one call. The viewer has no service access."""
    path = "/api/v1/dashboard"
    account = {"username": "viewer", "password": "viewer-test-only"}
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=15) as viewer:
        assert (await viewer.post("/api/v1/auth/register", json=account)).is_success
        assert (await viewer.post("/api/v1/auth/login", json=account)).is_success
        viewer.headers["X-CSRF-Token"] = viewer.cookies["mcp_csrf"]
        personal = (await viewer.get(path)).json()
        assert personal["calls"] == 0 and not personal["recent"]
        assert (personal["token_count"], personal["lease_count"]) == (0, 0)
        assert (personal["running_count"], personal["mcp_count"], personal["stopped_count"]) == (1, 1, 0)
        assert personal["connection_count"] == 0
        token = (await viewer.post("/api/v1/tokens", json={"name": "own"})).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        response = await viewer.post("/gateway/v1/leases", headers=headers)
        assert response.is_success
        try:
            personal = (await viewer.get(path)).json()
            assert (personal["token_count"], personal["lease_count"]) == (1, 1)
            overview = (await admin.get(path)).json()
            assert overview["calls"] == 1
            assert (overview["token_count"], overview["lease_count"]) == (1, 1)
            assert (overview["running_count"], overview["mcp_count"]) == (1, 1)
        finally:
            await viewer.delete("/gateway/v1/leases/" + response.json()["id"], headers=headers)


@pytest.mark.asyncio
async def test_token_revocation_and_anonymous_range(running_gateway):
    _app, web, url, token, _row = running_gateway
    response = await web.post("/mcp", json={"jsonrpc": "2.0", "method": "ping", "id": 1})
    assert response.status_code == 401
    listed = (await web.get("/api/v1/tokens")).json()["items"]
    await web.patch("/api/v1/tokens/" + listed[0]["id"], json={"disabled": True})
    response = await web.post("/mcp", headers={"Authorization": "Bearer " + token}, json={})
    assert response.status_code == 401
    response = await web.patch("/api/v1/settings", json={"token_auth_enabled": False})
    assert response.status_code == 200, response.text
    async with httpx2.AsyncClient(timeout=35, trust_env=False) as http:  # noqa: SIM117 - MCP client depends on HTTP context
        async with Client(streamable_http_client(url + "/mcp", http_client=http), cache=None) as client:
            assert (await client.list_tools()).tools == []


@pytest.mark.asyncio
async def test_discovery_feature_switches_return_six_protocol_valid_tools(running_gateway):
    _app, web, url, token, _row = running_gateway
    token_id = (await web.get("/api/v1/tokens")).json()["items"][0]["id"]
    updated = await web.patch("/api/v1/tokens/" + token_id, json={
        "discovery_mode": "discovery",
        "enable_resource_tools": True,
        "enable_mcp_proposal": True,
    })
    assert updated.status_code == 200, updated.text
    headers = {"Authorization": "Bearer " + token}
    async with httpx2.AsyncClient(timeout=35, headers=headers, trust_env=False) as http:  # noqa: SIM117
        async with Client(streamable_http_client(url + "/mcp", http_client=http), cache=None) as client:
            tools = await client.list_tools()
    assert [tool.name for tool in tools.tools] == [
        "gateway_search_mcps",
        "gateway_search_tools",
        "gateway_call",
        "gateway_search_resources",
        "gateway_read_resource",
        "gateway_mcp_proposals",
    ]
    expected = {
        "gateway_search_mcps": (True, False, True, False),
        "gateway_search_tools": (True, False, True, False),
        "gateway_call": (False, True, False, True),
        "gateway_search_resources": (True, False, True, False),
        "gateway_read_resource": (True, False, True, False),
        "gateway_mcp_proposals": (False, False, False, False),
    }
    fields = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
    for tool in tools.tools:
        assert tool.annotations is not None, tool.name
        annotations = tool.annotations.model_dump(by_alias=True, exclude_none=True)
        assert annotations == dict(zip(fields, expected[tool.name], strict=True)), tool.name
        assert all(type(value) is bool for value in annotations.values()), tool.name


@pytest.mark.parametrize("registration", ["dcr", "preregistered", "cimd", "pinned"])
async def test_oauth_tools_call_and_live_scope(running_gateway, registration, monkeypatch):
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlsplit

    _app, web, url, _, _row = running_gateway
    assert (await web.patch("/api/v1/settings", json={"mcp_oauth_enabled": True})).status_code == 200
    token_id = (await web.get("/api/v1/tokens")).json()["items"][0]["id"]
    redirect = "http://127.0.0.1:4657/oauth"
    metadata = {"client_name": "Local agent", "redirect_uris": [redirect], "token_endpoint_auth_method": "none"}
    if registration in {"dcr", "preregistered"}:
        endpoint = "/oauth/register" if registration == "dcr" else "/api/v1/oauth-mcp-clients"
        client_id = (await web.post(endpoint, json=metadata)).json()["client_id"]
    else:
        from mcp_manager.mcp_oauth import clients

        client_id = "https://agent.example.org/metadata.json"
        document = metadata | {"client_id": client_id}
        if registration == "pinned":
            assert (await web.post("/api/v1/oauth-mcp-cimd-pinned", json={"document": document})).status_code == 200

        async def fetch(uri):
            assert registration == "cimd" and uri == client_id
            return document, 60

        monkeypatch.setattr(clients, "fetch_document", fetch)
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {"client_id": client_id, "redirect_uri": redirect, "resource": url + "/oauth/mcp"}
    auth = await web.get("/oauth/authorize", params=params | {
        "response_type": "code", "code_challenge": challenge, "code_challenge_method": "S256",
    })
    rid = parse_qs(urlsplit(auth.headers["location"]).fragment.split("?")[1])["request_id"][0]
    preview = (await web.get("/api/v1/oauth-consent", params={"request_id": rid})).json()
    assert preview["allow_refresh"] is True
    approved = await web.post("/oauth/authorize/consent", json={
        "request_id": rid, "decision": "approve", "api_token_id": token_id,
    })
    code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
    pair = (await web.post("/oauth/token", data=params | {
        "grant_type": "authorization_code", "code_verifier": verifier, "code": code,
    })).json()
    headers = {"Authorization": "Bearer " + pair["access_token"]}
    wire = []

    async def capture(response):
        if response.request.method == "POST":
            wire.append(await response.aread())

    async with httpx2.AsyncClient(timeout=35, headers=headers, trust_env=False,
                                 event_hooks={"response": [capture]}) as http:
        async with Client(streamable_http_client(url + "/oauth/mcp", http_client=http), cache=None) as client:
            tools = await client.list_tools()
            echo = next(t for t in tools.tools if t.name == "echo__echo").model_dump(by_alias=True)
            assert echo["_meta"]["securitySchemes"] == [{"type": "oauth2", "scopes": ["mcp"]}]
            # The typed client drops unknown Tool fields, so check the original wire payload too.
            listed = next(raw for raw in wire if b"echo__echo" in raw)
            assert listed.count(b'"securitySchemes"') == len(tools.tools) * 2
            assert "value" in echo["inputSchema"]["properties"]
            result = await client.call_tool("echo__echo", {"value": "ok"})
            assert "ok" in result.content[0].text
        patch = await web.patch("/api/v1/tokens/" + token_id, json={"scope_mode": "selected", "mcp_ids": []})
        assert patch.status_code == 200
        async with Client(streamable_http_client(url + "/oauth/mcp", http_client=http), cache=None) as client:
            assert not (await client.list_tools()).tools
    if registration == "pinned":
        for enabled in (False, True):
            result = await web.patch("/api/v1/settings", json={"mcp_oauth_allow_local": enabled})
            assert result.status_code == 200
            assert (await web.post("/oauth/mcp", headers=headers)).status_code == 401
    for value in (pair["refresh_token"], "unknown"):
        assert (await web.post("/oauth/revoke", data={"client_id": client_id, "token": value})).status_code == 200
    assert (await web.post("/oauth/mcp", headers=headers)).status_code == 401
