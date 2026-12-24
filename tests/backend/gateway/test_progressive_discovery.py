"""Discovery contract regressions; only the downstream network is a fixture."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from catalog_fixture import catalog_tools, publish_tools
from mcp import types
from starlette.requests import Request
from backend.catalog.test_bug1_catalog import console

SERVICE_DIAGNOSTICS = {
    "startup_failure_count", "failure_reason", "failure_scope", "recovery",
    "cache_error", "cache_error_code", "cache_stale",
    "last_refresh_error", "last_refresh_error_code", "last_refresh_failure_at",
    "last_startup_error", "last_startup_error_code", "last_startup_failure_at",
}

SCHEMA = {
    "type": "object",
    "$defs": {"options": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1}},
                         "additionalProperties": False}},
    "properties": {"path": {"type": "string", "description": "File location to read"},
                   "options": {"$ref": "#/$defs/options"}},
    "required": ["path"], "additionalProperties": False,
    "examples": [{"path": "example.txt", "options": {"limit": 2}}],
}


@asynccontextmanager
async def discovery_context(tmp_path):
    async with console(tmp_path) as (app, web, _actor):
        calls = []
        class Connection:
            def __init__(self, slug):
                self.slug = slug

            async def discover(self):
                return {"tools": [] if self.slug == "empty" else [
                    {"name": "read_file", "description": "Read the contents of a document", "inputSchema": SCHEMA},
                    {"name": "send_message", "title": "Notification sender",
                     "description": "Send a notification",
                     "inputSchema": {"type": "object", "properties": {"recipient": {
                         "type": "string", "description": "destination email address"}},
                         "required": ["recipient"]},
                     "outputSchema": {"type": "object", "properties": {"sent": {"type": "boolean"}}},
                     "annotations": {"readOnlyHint": False}}],
                    "resources": [], "templates": [], "prompts": []}

            async def call(self, name, arguments):
                calls.append((self.slug, name, arguments))
                return {"content": [{"type": "text", "text": self.slug + ":" + name}],
                        "structuredContent": {"server": self.slug, "arguments": arguments}}
        @asynccontextmanager
        async def connect(spec):
            yield Connection(spec.config["command"])
        app.state.runtime.connector = connect
        rows = {}
        for slug, description in [("files", "File storage"), ("archive", ""),
                                  ("empty", ""), ("private", "Hidden administration")]:
            rows[slug] = await app.state.catalog.create(
                {"name": slug, "slug": slug, "description": description,
                 "config": {"command": slug}})
        response = await web.post("/api/v1/tokens", json={
            "name": "discovery", "scope_mode": "selected",
            "mcp_ids": [rows[s].id for s in ("files", "archive", "empty")], "discovery_mode": "discovery"})
        assert response.status_code == 200
        token = response.json()["token"]
        request = Request({"type": "http", "method": "POST", "path": "/mcp", "app": app,
                           "headers": [(b"authorization", ("Bearer " + token).encode())]})
        ctx = SimpleNamespace(request=request)
        async def invoke(name, arguments):
            return await app.state.gateway.call_tool(ctx, types.CallToolRequestParams(name=name, arguments=arguments))
        yield app, rows, calls, ctx, invoke, web


@pytest.fixture
async def discovery_env(tmp_path):
    # MCP SDK task groups must enter and exit in the same owning task.
    ready = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()
    async def own():
        try:
            async with discovery_context(tmp_path) as value:
                ready.set_result(value)
                await stop.wait()
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
            raise
    task = asyncio.create_task(own())
    try:
        yield await ready
    finally:
        stop.set()
        await task


def payload(result):
    assert not result.is_error, result
    body = json.loads(result.content[0].text)
    assert body == result.structured_content
    return body


async def test_services_are_separate_from_tools_and_wildcard_is_complete(discovery_env):
    app, rows, calls, ctx, invoke, _web = discovery_env
    initial = await app.state.gateway.list_tools(ctx, None)
    assert {t.name for t in initial.tools} == {
        "gateway_search_mcps", "gateway_search_tools", "gateway_call"}
    body = payload(await invoke("gateway_search_mcps", {"query": "*"}))
    assert {x["slug"] for x in body["items"]} == {"files", "archive", "empty"}
    assert body["total"] == 3 and body["next_cursor"] is None
    by_slug = {item["slug"]: item for item in body["items"]}
    assert by_slug["files"]["mode"] == "lazy"
    assert by_slug["files"]["status"] == "stopped" and by_slug["files"]["catalog_status"] == "ready"
    assert body["next_step"].count("gateway_call") == 1 and "gateway_search_tools" in body["next_step"]
    assert not SERVICE_DIAGNOSTICS.intersection(by_slug["files"])
    assert by_slug["files"]["tools_list"] == ["read_file", "send_message"]
    assert by_slug["files"]["tool_count"] == len(by_slug["files"]["tools_list"])
    assert by_slug["files"]["description"] == "File storage"
    assert by_slug["files"]["description_source"] == "configured"
    assert by_slug["archive"]["tools_list"] == ["read_file", "send_message"]
    assert by_slug["archive"]["description_source"] == "generated"
    assert "Send a notification" in by_slug["archive"]["description"]
    assert len(by_slug["archive"]["description"]) <= 480
    assert by_slug["empty"]["tools_list"] == []
    assert by_slug["empty"]["description"] == ""
    assert by_slug["empty"]["description_source"] == "missing"
    assert all("tools" not in x and "inputSchema" not in x and "config" not in x for x in body["items"])
    assert all(all(isinstance(name, str) for name in x["tools_list"]) for x in body["items"])
    assert (await app.state.catalog.get(rows["archive"].id)).description == ""
    assert calls == []
    assert app.state.runtime.status() == []


async def test_service_diagnostics_and_on_demand_hint_are_page_local(discovery_env, monkeypatch):
    app, _rows, _calls, _ctx, invoke, _web = discovery_env
    discovery = app.state.gateway.discovery
    snapshot = discovery.summary_snapshot
    overrides = {}

    async def with_states(request):
        result = await snapshot(request)
        for service in result[3]:
            service.update(overrides.get(service["slug"], {}))
        return result

    monkeypatch.setattr(discovery, "summary_snapshot", with_states)
    overrides.update(archive={"mode": "eager"}, empty={"cache_stale": True, "failure_scope": "user"})
    first = payload(await invoke("gateway_search_mcps", {"limit": 2}))
    archive, empty = first["items"]
    assert archive["mode"] == "eager" and not SERVICE_DIAGNOSTICS.intersection(archive)
    assert SERVICE_DIAGNOSTICS <= empty.keys()
    assert empty["cache_stale"] and empty["startup_failure_count"] == 0 and empty["failure_scope"] == "user"
    assert "gateway_call" not in first["next_step"]
    last = payload(await invoke("gateway_search_mcps", {"limit": 2, "cursor": first["next_cursor"]}))
    assert "gateway_call" in last["next_step"]

    for signal in ({"last_refresh_error_code": "timeout"}, {"last_startup_failure_at": "2026-01-01"},
                   {"startup_failure_count": 1}, {"status": "failed"}, {"catalog_status": "empty"}):
        overrides["files"] = signal
        page = payload(await invoke("gateway_search_mcps", {"query": "files"}))
        item = next(item for item in page["items"] if item["slug"] == "files")
        assert SERVICE_DIAGNOSTICS <= item.keys() and signal.items() <= item.items()


async def test_search_tools_declares_projection_and_exact_multi_selector(discovery_env):
    app, *_ = discovery_env
    listing = await app.state.gateway.list_tools(discovery_env[3], None)
    schema = next(tool for tool in listing.tools if tool.name == "gateway_search_tools").input_schema

    assert schema["properties"]["include_output_schema"]["type"] == "boolean"
    assert schema["properties"]["include_output_schema"]["default"] is False
    assert schema["not"]["required"] == ["tool", "tools"]
    selector = schema["properties"]["tools"]
    assert {key: value for key, value in selector.items() if key != "description"} == {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 128},
        "minItems": 1,
        "maxItems": 50,
        "uniqueItems": True,
    }


async def test_generated_service_description_and_tool_names_support_l1_search(discovery_env):
    *_, invoke, _web = discovery_env
    body = payload(await invoke("gateway_search_mcps", {"query": "notification"}))
    assert "archive" in {item["slug"] for item in body["items"]}
    serialized = json.dumps(body["items"], ensure_ascii=False)
    assert "inputSchema" not in serialized and "invocation" not in serialized


@pytest.mark.parametrize("mcp,tool,want", [
    ("files", "", {"files__read_file", "files__send_message"}),
    ("files", "*", {"files__read_file", "files__send_message"}),
    ("files", "read_file", {"files__read_file"}),
    ("*", "read_file", {"files__read_file", "archive__read_file"}),
    ("", "read_file", {"files__read_file", "archive__read_file"}),
    ("*", "*", {"files__read_file", "files__send_message", "archive__read_file", "archive__send_message"}),
    ("", "", {"files__read_file", "files__send_message", "archive__read_file", "archive__send_message"}),
    ("missing_service", "", set()),
])
async def test_tool_scope_combinations(discovery_env, mcp, tool, want):
    *_, invoke, _web = discovery_env
    body = payload(await invoke("gateway_search_tools", {"mcp": mcp, "tool": tool}))
    assert {x["gateway_name"] for x in body["tools"]} == want


async def test_exact_multi_tool_query_is_compact_and_reports_missing(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env

    async def unexpected_embeddings(*_args, **_kwargs):
        raise AssertionError("exact service and tools selectors must bypass embeddings")

    app.state.embeddings.scores = unexpected_embeddings
    body = payload(await invoke("gateway_search_tools", {
        "mcp": "files",
        "tools": ["read_file", "send_message", "missing"],
    }))

    assert [tool["gateway_name"] for tool in body["tools"]] == [
        "files__read_file",
        "files__send_message",
    ]
    assert body["missing_tools"] == ["missing"]
    assert body["mcps"] == [{"id": rows["files"].id, "name": "files", "slug": "files"}]
    assert body["search"] == {"mode": "keyword", "semantic_status": "not_needed"}
    assert set(body) - {"search"} == {
        "instructions", "mcps", "tools", "truncated", "returned", "total", "missing_tools",
    }
    assert body["truncated"] is False
    assert body["returned"] == body["total"] == 2

    forbidden = {
        "name", "original_name", "mcp_id", "mcp_name", "mcp_slug",
        "catalog_status", "match",
    }
    assert all(not (forbidden & set(tool)) for tool in body["tools"])
    assert "invocation" not in body["tools"][1]
    assert "examples" not in body["tools"][1]


async def test_exact_multi_tool_query_keeps_cross_service_matches(discovery_env):
    *_, invoke, _web = discovery_env
    body = payload(await invoke("gateway_search_tools", {
        "mcp": "*",
        "tools": ["read_file"],
    }))

    assert [tool["gateway_name"] for tool in body["tools"]] == [
        "archive__read_file",
        "files__read_file",
    ]
    assert "missing_tools" not in body


async def test_empty_schema_is_preserved_without_empty_metadata(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    tools = await catalog_tools(app, rows["files"])
    await publish_tools(app, rows["files"], [*tools, {
        "name": "status", "description": "", "inputSchema": {}, "annotations": {},
    }])

    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "status"}))
    assert body["tools"] == [{
        "gateway_name": "files__status",
        "inputSchema": {},
    }]


async def test_boolean_additional_properties_alone_needs_no_template(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    schemas = {
        "closed": {"type": "object", "additionalProperties": False},
        "open": {"type": "object", "properties": {"name": {"type": "string"}},
                 "required": ["name"], "additionalProperties": True},
        "nested": {"type": "object", "additionalProperties": False,
                   "properties": {"payload": True}, "required": ["payload"]},
    }
    await publish_tools(app, rows["files"], [{"name": k, "inputSchema": v} for k, v in schemas.items()])
    body = payload(await invoke("gateway_search_tools", {"mcp": "files"}))
    tools = {item["gateway_name"]: item for item in body["tools"]}
    for name, schema in schemas.items():
        assert tools["files__" + name]["inputSchema"] == schema
    assert "invocation" not in tools["files__closed"] and "invocation" not in tools["files__open"]
    assert tools["files__nested"]["invocation"]["template"]["arguments"] == {"payload": "<value>"}


async def test_complex_schema_keeps_examples_and_required_only_template(discovery_env):
    *_, invoke, _web = discovery_env
    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "read_file"}))

    assert body["tools"][0]["examples"] == [{
        "name": "files__read_file",
        "arguments": {"path": "example.txt", "options": {"limit": 2}},
    }]
    assert body["tools"][0]["invocation"] == {
        "template": {
            "name": "files__read_file",
            "arguments": {"path": "<string>"},
        },
    }


async def test_template_skips_false_union_branch(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    tools = await catalog_tools(app, rows["files"])
    tools[0]["inputSchema"] = {
        "anyOf": [False, {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
        }],
    }
    await publish_tools(app, rows["files"], tools)

    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "read_file"}))
    assert body["tools"][0]["invocation"]["template"]["arguments"] == {"value": "<string>"}


async def test_template_merges_all_allof_requirements(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    tools = await catalog_tools(app, rows["files"])
    tools[0]["inputSchema"] = {
        "type": "object",
        "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
        "allOf": [{"required": ["a"]}, {"required": ["b"]}],
    }
    await publish_tools(app, rows["files"], tools)

    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "read_file"}))
    assert body["tools"][0]["invocation"]["template"]["arguments"] == {
        "a": "<string>",
        "b": "<integer>",
    }


async def test_template_recursively_merges_overlapping_allof_properties(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    tools = await catalog_tools(app, rows["files"])
    tools[0]["inputSchema"] = {
        "type": "object",
        "allOf": [
            {
                "properties": {"cfg": {
                    "type": "object",
                    "properties": {"a": {"type": "string"}},
                    "required": ["a"],
                }},
                "required": ["cfg"],
            },
            {
                "properties": {"cfg": {
                    "type": "object",
                    "properties": {"b": {"type": "integer"}},
                    "required": ["b"],
                }},
                "required": ["cfg"],
            },
        ],
    }
    await publish_tools(app, rows["files"], tools)

    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "read_file"}))
    assert body["tools"][0]["invocation"]["template"]["arguments"] == {
        "cfg": {"a": "<string>", "b": "<integer>"},
    }


async def test_conditional_schema_gets_a_required_branch_template(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    tools = await catalog_tools(app, rows["files"])
    tools[0]["inputSchema"] = {
        "type": "object",
        "properties": {"kind": {"type": "string"}, "value": {"type": "string"}},
        "if": {"properties": {"kind": {"const": "text"}}, "required": ["kind"]},
        "then": {"required": ["value"]},
    }
    await publish_tools(app, rows["files"], tools)

    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "read_file"}))
    assert body["tools"][0]["invocation"]["template"]["arguments"] == {
        "kind": "<string>",
        "value": "<string>",
    }


async def test_full_schema_examples_and_exact_execution(discovery_env):
    _app, rows, calls, _ctx, invoke, _web = discovery_env
    body = payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "read_file"}))
    item = body["tools"][0]
    assert item["inputSchema"] == SCHEMA
    assert body["mcps"] == [{"id": rows["files"].id, "name": "files", "slug": "files"}]
    assert item["examples"][0]["arguments"] == {"path": "example.txt", "options": {"limit": 2}}
    result = await invoke("gateway_call", item["examples"][0])
    assert not result.is_error
    assert calls == [("files", "read_file", {"path": "example.txt", "options": {"limit": 2}})]


async def test_invalid_nested_arguments_report_path_without_execution(discovery_env):
    _app, _rows, calls, _ctx, invoke, _web = discovery_env
    result = await invoke("gateway_call", {"name": "files__read_file",
                                           "arguments": {"path": "x", "options": {"limit": "wrong"}}})
    assert result.is_error
    error = result.structured_content["error"]
    assert error["code"] == "invalid_arguments"
    assert error["path"] == "/options/limit"
    assert error["expected"] == "integer"
    assert error["inputSchema"] == SCHEMA
    assert calls == []
    assert json.loads(result.content[0].text) == result.structured_content

    retry = await invoke("gateway_call", {"name": error["tool"],
                                         "arguments": error["inputSchema"]["examples"][0]})
    assert not retry.is_error
    assert calls == [("files", "read_file", SCHEMA["examples"][0])]


async def test_field_search_typos_and_unknown_scope_do_not_expand(discovery_env):
    *_, invoke, _web = discovery_env
    assert payload(await invoke("gateway_search_tools", {"mcp": "files", "tool": "recipent"}))["tools"][0][
        "gateway_name"] == "files__send_message"
    assert payload(await invoke("gateway_search_tools", {"mcp": "private", "tool": "*"}))["tools"] == []
    bad = await invoke("gateway_call", {"name": "read_file", "arguments": {"path": "x"}})
    assert bad.is_error
    assert "private" not in bad.content[0].text


async def test_pagination_has_no_duplicates_and_rejects_changed_catalog(discovery_env):
    app, rows, _calls, _ctx, invoke, _web = discovery_env
    first = payload(await invoke("gateway_search_tools", {"limit": 1}))
    assert first["truncated"] is True
    assert first["next_cursor"]
    assert "tool" in first["hint"]
    names = [first["tools"][0]["gateway_name"]]
    cursor = first["next_cursor"]
    changed_projection = await invoke("gateway_search_tools", {
        "limit": 1, "cursor": cursor, "include_output_schema": True,
    })
    assert changed_projection.is_error
    assert changed_projection.structured_content["error"]["code"] == "catalog_changed"
    while cursor:
        page = payload(await invoke("gateway_search_tools", {"limit": 1, "cursor": cursor}))
        names.extend(t["gateway_name"] for t in page["tools"])
        cursor = page.get("next_cursor")
    assert page["truncated"] is False
    assert "next_cursor" not in page and "hint" not in page
    assert len(names) == len(set(names)) == 4
    assert {m["slug"] for m in first["mcps"]} == {"archive"}  # only providers on this page
    tools = await catalog_tools(app, rows["files"])
    await publish_tools(app, rows["files"], tools[:1])
    stale = await invoke("gateway_search_tools", {"limit": 1, "cursor": first["next_cursor"]})
    assert stale.is_error
    assert stale.structured_content["error"]["code"] == "catalog_changed"


@pytest.mark.parametrize("arguments", [
    {"mcp": []},
    {"tool": None},
    {"tools": []},
    {"tools": ["read_file", "read_file"]},
    {"tools": [1]},
    {"tools": ["x" * 129]},
    {"tool": "read_file", "tools": ["read_file"]},
    {"limit": 0},
    {"limit": True},
    {"cursor": "invalid"},
    {"unknown": "*"},
])
async def test_bad_discovery_parameters_are_tool_errors(discovery_env, arguments):
    *_, invoke, _web = discovery_env
    result = await invoke("gateway_search_tools", arguments)
    assert result.is_error


async def test_legacy_discovery_entry_points_remain_callable(discovery_env):
    *_, invoke, _web = discovery_env
    result = await invoke("gateway_search", {"query": "*"})
    assert not result.is_error
    assert len(json.loads(result.content[0].text)) == 4
    inspected = await invoke("gateway_inspect", {"name": "files__read_file"})
    assert json.loads(inspected.content[0].text)["inputSchema"] == SCHEMA


async def test_legacy_discovery_pages_index_without_launching_or_loading_unrelated_schemas(discovery_env):
    app, rows, calls, _ctx, invoke, _web = discovery_env
    schema = {"type": "object", "properties": {"payload": True}, "required": ["payload"]}
    await publish_tools(app, rows["files"], [
        {"name": f"tool-{index:03}", "description": "light summary", "inputSchema": schema}
        for index in range(61)
    ])
    cursor, names = None, []
    while True:
        result = await invoke("gateway_search", {
            "query": "*", "limit": 20, **({"cursor": cursor} if cursor else {}),
        })
        assert not result.is_error, result
        page = json.loads(result.content[0].text)
        assert len(page) <= 20
        assert all("inputSchema" not in item for item in page)
        assert result.structured_content["total"] == 63
        assert all(item["mcp"] in {"files", "archive"} for item in page)
        names.extend(item["name"] for item in page)
        cursor = result.structured_content["next_cursor"]
        if not cursor:
            break
    assert len(names) == len(set(names)) == 63
    assert app.state.runtime.status() == [] and calls == []
    inspected = await invoke("gateway_inspect", {"name": "files__tool-060"})
    assert payload(inspected)["inputSchema"] == schema
    assert (await invoke("gateway_inspect", {"name": "tool-060"})).is_error


def test_typo_probe_uses_a_fixed_hash_budget():
    from mcp_manager.catalog.catalog_retrieval import MAX_FUZZY_HASHES, term_hash, typo_hashes

    assert term_hash("recipient") in typo_hashes(["recipent"])
    assert term_hash("recipient") in typo_hashes(["recipietn"])
    assert typo_hashes(["a", "短词"]) == []
    probes = typo_hashes([char * 32 for char in "abcdefghijklmnop"])
    assert len(probes) <= MAX_FUZZY_HASHES
    assert all(len(value) == 64 for value in probes)
