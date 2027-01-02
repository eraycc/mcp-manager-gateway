"""Round trips through the real directory, gateway, runtime and SDK session."""
import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from mcp import Client, types
from mcp.client.extension import ClientExtension
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.shared.exceptions import MCPError

from backend.catalog.test_exact_route_scalability import gateway_context
from backend.gateway.test_gateway import running_gateway  # noqa: F401
from mcp_manager.database import ApiToken
from mcp_manager.protocol import transports

URI = "ui://firecrawl/usage.html"
MIME = "text/html;profile=mcp-app"
UI = "io.modelcontextprotocol/ui"
SCHEMA = {"type": "object", "properties": {}}


def host(ctx, *, ui=True, form=True):
    ctx.session = SimpleNamespace(protocol_version="2026-07-28", client_capabilities=types.ClientCapabilities(
        extensions={UI: {"mimeTypes": [MIME]}} if ui else None, elicitation={"form": {}} if form else None,
    ))
    return ctx


async def install(harness, monkeypatch, *, native=True, listed=True):
    calls = []
    async def tools(ctx, params):
        return types.ListToolsResult(tools=[
            types.Tool(name="usage", inputSchema=SCHEMA, _meta={"ui": {"resourceUri": URI}}),
            types.Tool(name="hidden", inputSchema=SCHEMA, _meta={"ui": {"visibility": ["app"]}}),
            types.Tool(name="report", inputSchema=SCHEMA),
        ])

    async def resources(ctx, params):
        return types.ListResourcesResult(resources=[
            types.Resource(uri=URI, name="usage", mimeType=MIME)
        ] if listed else [])

    async def prompts(ctx, params):
        return types.ListPromptsResult(prompts=[types.Prompt(name="report")])

    async def prompt(ctx, params):
        if params.request_state is None:
            return types.InputRequiredResult(requestState="waiting")
        assert params.request_state == "waiting"
        return types.GetPromptResult(messages=[])

    async def read(ctx, params):
        if str(params.uri) == "data://confirm":
            if params.input_responses is None:
                return types.InputRequiredResult(inputRequests={"q": {
                    "method": "elicitation/create",
                    "params": {"message": "Confirm?", "requestedSchema": SCHEMA},
                }})
            assert params.request_state is None and params.input_responses["q"].action == "cancel"
            return types.ReadResourceResult(contents=[])
        assert str(params.uri) == URI
        return types.ReadResourceResult(contents=[types.TextResourceContents(
            uri=URI, mimeType=MIME, text="<html>usage</html>", _meta={"ui": {"csp": {"connectDomains": []}}})])

    async def call(ctx, params):
        calls.append((params, ctx.session.client_capabilities))
        if params.name == "usage" and params.arguments.get("link") and params.request_state is None:
            return types.InputRequiredResult(requestState="url-state", inputRequests={"q": {
                "method": "elicitation/create",
                "params": {"mode": "url", "message": "Authorize", "url": "https://example.org/approval",
                           "elicitationId": "test"},
            }})
        if params.name == "report" and params.request_state is None:
            return types.InputRequiredResult(requestState="downstream-state", inputRequests={"q": {
                "method": "elicitation/create",
                "params": {"mode": "form", "message": "Proceed?", "requestedSchema": SCHEMA},
            }})
        return types.CallToolResult(content=[], structuredContent={"done": True}, _meta={"view": "usage"})

    server = Server("firecrawl", on_list_tools=tools, on_list_resources=resources,
                    on_read_resource=read, on_call_tool=call, on_list_prompts=prompts, on_get_prompt=prompt)

    @asynccontextmanager
    async def connect(spec):
        async with Client(server, cache=None, middleware=transports.PROXY_MIDDLEWARE) as client:
            yield transports.SdkConnection(client)

    monkeypatch.setattr(harness.app.state.runtime, "connector", connect)
    response = await harness.web.post("/api/v1/mcps", json={
        "name": "firecrawl", "slug": "firecrawl", "transport": "stdio", "config": {"command": "fixture-only"}})
    assert response.status_code == 200, response.text
    if native is None:
        return calls
    ctx, token_id = await gateway_context(harness)
    if native:
        async with harness.db.locked() as session:
            (await session.get(ApiToken, token_id)).discovery_mode = "native"
    return harness.app.state.gateway, host(ctx), calls


@pytest.mark.parametrize("listed", [True, False])
async def test_native_app(db_app, monkeypatch, listed):
    gateway, ctx, calls = await install(db_app, monkeypatch, listed=listed)
    tools = (await gateway.list_tools(ctx, None)).tools
    tool = next(t for t in tools if t.name == "firecrawl__usage")
    uri = tool.meta["ui"]["resourceUri"]
    assert uri.startswith("ui://") and uri != URI
    if listed:
        resources = (await gateway.list_resources(ctx, None)).resources
        assert any(str(r.uri) == uri and r.mime_type == MIME for r in resources)
    item, = (await gateway.read_resource(ctx, types.ReadResourceRequestParams(uri=uri))).contents
    assert str(item.uri) == uri and item.meta["ui"]["csp"] == {"connectDomains": []}
    assert item.text == "<html>usage</html>"
    result = await gateway.call_tool(ctx, types.CallToolRequestParams(name=tool.name))
    assert result.structured_content == {"done": True} and result.meta["view"] == "usage"
    assert UI in calls[-1][1].extensions
    with pytest.raises(MCPError):
        await gateway.read_resource(ctx, types.ReadResourceRequestParams(uri=uri+"x"))
    host(ctx, ui=False)
    plain = (await gateway.list_tools(ctx, None)).tools
    assert all(t.name != "firecrawl__hidden" and "ui" not in (t.meta or {}) for t in plain)
    assert (await gateway.call_tool(ctx, types.CallToolRequestParams(name="firecrawl__hidden"))).is_error


@pytest.mark.parametrize("native", [True, False])
async def test_form_roundtrip(db_app, monkeypatch, native):
    gateway, ctx, calls = await install(db_app, monkeypatch, native=native)
    name = "firecrawl__report"
    args = {} if native else {"name": name, "arguments": {}}
    async def invoke(**kw):
        return await gateway.call_tool(ctx, types.CallToolRequestParams(
            name=name if native else "gateway_call", arguments=args, **kw))
    first = await invoke()
    assert isinstance(first, types.InputRequiredResult), first
    assert calls[0][1].elicitation.form is not None and calls[0][1].elicitation.url is None
    assert first.request_state and first.request_state != "downstream-state"
    resume = {"requestState": first.request_state, "inputResponses": {"q": {"action": "decline"}}}
    result = await invoke(**resume)
    assert result.structured_content == {"done": True}
    assert calls[1][0].request_state == "downstream-state"
    assert calls[1][0].input_responses["q"].action == "decline"
    assert (await invoke(**resume)).is_error
    assert len(calls) == 2


async def test_discovery_hides_app_only(db_app, monkeypatch):
    gateway, ctx, calls = await install(db_app, monkeypatch, native=False)
    for names_only in (False, True):
        page = await gateway.call_tool(ctx, types.CallToolRequestParams(
            name="gateway_search_tools", arguments={"names_only": names_only}))
        assert {t["gateway_name"] for t in page.structured_content["tools"]} == {
            "firecrawl__usage", "firecrawl__report"}
    result = await gateway.call_tool(ctx, types.CallToolRequestParams(name="gateway_call", arguments={
        "name": "firecrawl__hidden", "arguments": {}}))
    assert result.is_error and not calls


class AppsHost(ClientExtension):
    identifier = UI

    def settings(self):
        return {"mimeTypes": [MIME]}


async def test_http_and_stdio_roundtrip(running_gateway, monkeypatch):  # noqa: F811
    app, web, url, token, _ = running_gateway
    calls = await install(SimpleNamespace(app=app, web=web), monkeypatch, native=None)
    async def answer(ctx, params):
        assert params.message == "Proceed?"
        return types.ElicitResult(action="accept", content={})

    async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http:
        for source in (streamable_http_client(url + "/mcp", http_client=http),
                       StdioServerParameters(command=sys.executable, args=[
                           "-m", "mcp_manager.cli", "stdio", "--url", url],
                           env={"MCP_MANAGER_TOKEN": token, "PYTHONPATH": str(Path.cwd() / "src")})):
            async with Client(source, cache=None, extensions=[AppsHost()], elicitation_callback=answer) as client:
                assert UI in client.server_capabilities.extensions
                tools = (await client.list_tools()).tools
                uri = next(t for t in tools if t.name == "firecrawl__usage").meta["ui"]["resourceUri"]
                assert uri.startswith("ui://mmg/")
                item, = (await client.read_resource(uri)).contents
                assert item.mime_type == MIME and str(item.uri) == uri
                result = await client.call_tool("firecrawl__report", {})
                assert result.structured_content == {"done": True}
                assert calls[-1][0].input_responses["q"].action == "accept"


async def test_resource_and_prompt_rounds(db_app, monkeypatch):
    gateway, ctx, _ = await install(db_app, monkeypatch)
    service = (await db_app.web.get("/api/v1/mcps")).json()["items"][0]["id"]
    uri = f"mcp-manager://{service}/data://confirm"
    question = await gateway.read_resource(ctx, types.ReadResourceRequestParams(uri=uri))
    assert question.request_state and question.input_requests["q"]
    result = await gateway.read_resource(ctx, types.ReadResourceRequestParams(
        uri=uri, requestState=question.request_state, inputResponses={"q": {"action": "cancel"}}))
    assert result.contents == []
    prompt = types.GetPromptRequestParams(name="firecrawl__report")
    waiting = await gateway.get_prompt(ctx, prompt)
    assert waiting.request_state != "waiting" and not waiting.input_requests
    result = await gateway.get_prompt(ctx, prompt.model_copy(update={"request_state": waiting.request_state}))
    assert result.messages == []


async def test_legacy_host_and_url(db_app, monkeypatch):
    gateway, ctx, calls = await install(db_app, monkeypatch)
    ctx.session.protocol_version = "2025-11-25"
    async def answer(message, schema, request_id):
        assert message == "Proceed?"
        return types.ElicitResult(action="decline")
    ctx.session.elicit_form = answer
    result = await gateway.call_tool(ctx, types.CallToolRequestParams(name="firecrawl__report"))
    assert result.structured_content == {"done": True}
    assert calls[-1][0].input_responses["q"].action == "decline"
    host(ctx)
    params = types.CallToolRequestParams(name="firecrawl__usage", arguments={"link": True})
    assert (await gateway.call_tool(ctx, params)).is_error
    ctx.session.client_capabilities = types.ClientCapabilities(elicitation={"url": {}})
    question = await gateway.call_tool(ctx, params)
    assert question.input_requests["q"].params.mode == "url"
    assert calls[-1][1].elicitation.form is None
    done = await gateway.call_tool(ctx, types.CallToolRequestParams(
        name=params.name, arguments=params.arguments, requestState=question.request_state,
        inputResponses={"q": {"action": "accept"}}))
    assert not done.is_error and calls[-1][0].request_state == "url-state"


async def test_continuations_isolated_and_single_use(db_app, monkeypatch):
    gateway, ctx, calls = await install(db_app, monkeypatch)
    params = types.CallToolRequestParams(name="firecrawl__report")
    first, second = await asyncio.gather(*(gateway.call_tool(ctx, params) for _ in range(2)))
    assert first.request_state != second.request_state
    resume = types.CallToolRequestParams(name=params.name, requestState=first.request_state,
                                         inputResponses={"q": {"action": "accept", "content": {}}})
    mismatch = resume.model_copy(update={"arguments": {"changed": True}})
    assert (await gateway.call_tool(ctx, mismatch)).is_error
    other, token_id = await gateway_context(db_app)
    async with db_app.db.locked() as session:
        (await session.get(ApiToken, token_id)).discovery_mode = "native"
    assert (await gateway.call_tool(host(other), resume)).is_error
    responses = await asyncio.gather(*(gateway.call_tool(ctx, resume) for _ in range(2)))
    assert sum(not result.is_error for result in responses) == 1
    assert len(calls) == 3
    runtime = db_app.app.state.runtime
    pending = runtime.continuations.pending
    await runtime.release(pending[second.request_state].lease)
    assert second.request_state not in pending


async def test_raw_app_callback_only_for_one_service(db_app, monkeypatch):
    gateway, ctx, calls = await install(db_app, monkeypatch)
    raw = types.CallToolRequestParams(name="hidden")
    result = await gateway.call_tool(ctx, raw)
    assert not result.is_error and calls[-1][0].name == "hidden"
    assert (await gateway.call_tool(host(ctx, ui=False), raw)).is_error


async def test_legacy_http_host(running_gateway, monkeypatch):  # noqa: F811
    app, web, url, token, _ = running_gateway
    calls = await install(SimpleNamespace(app=app, web=web), monkeypatch, native=None)

    async def decline(ctx, params):
        return types.ElicitResult(action="decline")

    async with (
        httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http,
        Client(streamable_http_client(url + "/mcp", http_client=http), mode="legacy", cache=None,
               elicitation_callback=decline, read_timeout_seconds=15) as client,
    ):
        result = await client.call_tool("firecrawl__report", {})
        assert not result.is_error and calls[-1][0].input_responses["q"].action == "decline"


async def test_legacy_target_and_host(db_app, monkeypatch):
    from mcp_manager.core.interaction import connection_features

    async def tools(ctx, params):
        return types.ListToolsResult(tools=[types.Tool(name="form", inputSchema=SCHEMA)])

    async def call(ctx, params):
        assert ctx.session.client_capabilities.elicitation.form is not None
        result = await ctx.session.elicit_form("Legacy form", SCHEMA, ctx.request_id)
        return types.CallToolResult(content=[types.TextContent(type="text", text=result.action)])

    @asynccontextmanager
    async def connect(spec):
        profile = connection_features.get()
        relay = transports.LegacyRelay() if profile and profile.modes else None
        options = {"elicitation_callback": relay.callback,
                   "elicitation_capabilities": types.ElicitationCapability(form={}),
                   "message_handler": relay.on_message} if relay else {}
        async with Client(Server("legacy", on_call_tool=call, on_list_tools=tools), mode="legacy",
                          cache=None, middleware=transports.PROXY_MIDDLEWARE, **options) as client:
            yield transports.SdkConnection(client, relay=relay)

    monkeypatch.setattr(db_app.app.state.runtime, "connector", connect)
    response = await db_app.web.post("/api/v1/mcps", json={
        "name": "legacy", "slug": "legacy", "transport": "stdio", "config": {"command": "fixture-only"}})
    assert response.status_code == 200
    ctx, _ = await gateway_context(db_app)
    host(ctx, ui=False)
    ctx.session.protocol_version = "2025-11-25"

    async def answer(message, schema, parent):
        assert message == "Legacy form"
        return types.ElicitResult(action="cancel")

    ctx.session.elicit_form = answer
    result = await db_app.app.state.gateway.call_tool(ctx, types.CallToolRequestParams(
        name="gateway_call", arguments={"name": "legacy__form", "arguments": {}}))
    assert not result.is_error and result.content[0].text == "cancel"


async def test_ui_scope_and_collision(db_app, monkeypatch):
    gateway, ctx, _ = await install(db_app, monkeypatch)
    res = await db_app.web.post("/api/v1/mcps", json={
        "name": "another", "slug": "another", "transport": "stdio", "config": {"command": "fixture-only"}})
    assert res.status_code == 200
    tools = (await gateway.list_tools(ctx, None)).tools
    uris = {t.meta["ui"]["resourceUri"] for t in tools if t.name.endswith("__usage")}
    assert len(uris) == 2
    assert (await gateway.call_tool(ctx, types.CallToolRequestParams(name="hidden"))).is_error
    other, token_id = await gateway_context(db_app)
    async with db_app.db.locked() as session:
        (await session.get(ApiToken, token_id)).discovery_mode = "native"
    with pytest.raises(MCPError):
        await gateway.read_resource(host(other), types.ReadResourceRequestParams(uri=next(iter(uris))))
    assert (await db_app.web.patch("/api/v1/settings", json={"exposeNativeResources": False})).status_code == 200
    for uri in uris:
        result = await gateway.read_resource(ctx, types.ReadResourceRequestParams(uri=uri))
        assert str(result.contents[0].uri) == uri


def test_continuation_validation_and_expiry():
    from mcp_manager.core.errors import GatewayError
    from mcp_manager.core.interaction import Exchange, Features
    from mcp_manager.gateway.interactions import Continuations

    clock = [10.0]
    table = Continuations(lambda: clock[0])
    current = Exchange(Features(modes=("form",)), "route", None, None)
    lease = SimpleNamespace(id="one", user_id="u", token_id="t")
    instance = SimpleNamespace(key="target", generation="original")
    binding = table.claim(current, lease, instance, "call", ())
    question = {"method": "elicitation/create", "params": {
        "message": "Choose", "requestedSchema": {"type": "object", "required": ["n"],
                                                 "properties": {"n": {"type": "integer"}}}}}
    payload = {"resultType": "input_required", "inputRequests": {"a": question, "b": question}}
    response = table.issue(current, binding, lease, instance, payload)
    current.handle = response["requestState"]
    current.answers = {"a": types.ElicitResult(action="decline")}
    with pytest.raises(GatewayError):
        table.claim(current, lease, instance, "call", ())
    current.answers["b"] = types.ElicitResult(action="accept", content={"n": "string"})
    with pytest.raises(GatewayError):
        table.claim(current, lease, instance, "call", ())
    current.answers["b"] = types.ElicitResult(action="accept", content={"n": 1})
    table.claim(current, lease, instance, "call", ())
    assert current.state is None
    clock[0] += 301
    with pytest.raises(GatewayError):
        table.issue(current, binding, lease, instance, payload)


async def test_legacy_url_completion():
    from mcp_manager.protocol.interactions import LegacyRelay

    relay = LegacyRelay()
    completions = []

    async def ask(params):
        return types.ElicitResult(action="accept")

    async def notify(key):
        completions.append(key)

    relay.modes, relay.ask, relay.completed = ("url",), ask, notify
    request = types.ElicitRequestURLParams(message="Sign in", url="https://example.org/", elicitationId="one")
    assert (await relay.callback(None, request)).action == "accept"
    for key in ("wrong", "one", "one"):
        await relay.on_message(types.ElicitCompleteNotification(params={"elicitationId": key}))
    assert completions == ["one"]
