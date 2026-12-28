"""MCP skills are owner-scoped metadata, never executable gateway configuration."""
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.extensions.skills.server import SkillDefinition, Skills
from mcp.extensions.skills.types import MAX_RESOURCES_PER_SKILL, MAX_TOTAL_SIZE, Skill
from mcp.server import Server, apply_extensions
from mcp.shared.exceptions import MCPError

from backend.catalog.test_catalog_paged_api import indexed_catalog
from backend.catalog.test_exact_route_scalability import invoke
from backend.gateway.test_gateway import running_gateway  # noqa: F401
from backend.gateway.test_resource_compat import enabled_context
from mcp_manager.core.errors import GatewayError
from mcp_manager.protocol import skills
from mcp_manager.protocol.transports import SdkConnection


@asynccontextmanager
async def downstream():
    server = Server("test-skills")
    apply_extensions(server, [Skills(SkillDefinition(
        name="review", description="Review documents", instructions="Read refs/notes.txt",
        files={"refs/notes.txt": "notes", "binary.bin": b"\x00\xff"},
    ))])
    async with Client(server, extensions=[SkillsClientExtension()], cache=None) as client:
        yield SdkConnection(client)


async def test_bundled_guide_without_upstreams(db_app):
    state = db_app.app.state
    ctx, _ = await enabled_context(db_app)
    guide, = (await state.gateway.list_skills(ctx, None)).skills
    assert guide.uri == "skill://mmg/SKILL.md" and guide.frontmatter["name"] == "mmg"
    assert (await state.gateway.get_skill(ctx, SimpleNamespace(uri=guide.uri))).skill == guide
    found = await invoke(db_app, ctx, "gateway_search_resources", {
        "kind": "skill", "keyword": "mmg", "match": "exact",
    })
    item, = found.structured_content["items"]
    assert item["mcp"]["id"] == "builtin:mmg" and item["uri"] == guide.uri
    resource, = (await state.gateway.list_resources(ctx, None)).resources
    assert str(resource.uri) == guide.uri and resource.name == "mmg" and resource.mime_type == "text/markdown"
    for args in ({}, {"kind": "all"}, {"include_skills": True}, {"kind": "resource"}):
        found = await invoke(db_app, ctx, "gateway_search_resources", {"keyword": "mmg", **args})
        entry, = found.structured_content["items"]
        assert entry["kind"] == ("resource" if args.get("kind") == "resource" else "skill")
        assert entry["read_with"] == item["read_with"] and entry["uri"] == guide.uri
    for args in ({"kind": "prompt"}, {"kind": "template"}, {"uri_prefix": "dbx://"}, {"include_skills": False}):
        assert not (await invoke(db_app, ctx, "gateway_search_resources", args)).structured_content["items"]
    invalid = await invoke(db_app, ctx, "gateway_search_resources", {"include_skills": "false"})
    assert invalid.is_error and invalid.structured_content["error"]["code"] == "invalid_arguments"
    read = await invoke(db_app, ctx, "gateway_read_resource", item["read_with"]["arguments"])
    original = Path(__file__).resolve().parents[3] / "SKILL/mmg/SKILL.md"
    assert read.structured_content["contents"][0]["text"].encode() == original.read_bytes()
    assert read.structured_content["skill"]["verified"]
    filtered = await invoke(db_app, ctx, "gateway_search_resources", {"kind": "skill", "mcp": "unrelated"})
    assert filtered.structured_content["items"] == []
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": False, "exposeNativeResources": False})
    assert (await state.gateway.list_skills(ctx, None)).skills == [guide]
    assert (await state.gateway.list_resources(ctx, None)).resources == [resource]
    assert (await state.gateway.read_resource(ctx, SimpleNamespace(uri=guide.uri))).contents
    assert (await invoke(db_app, ctx, "gateway_search_resources", {})).structured_content["items"] == [item]
    assert (await invoke(db_app, ctx, "gateway_search_resources", {"kind": "skill"})).structured_content["items"] == [item]
    assert (await db_app.web.patch("/api/v1/settings", json={"publishMmgGuide": 1})).status_code == 422
    await db_app.web.patch("/api/v1/settings", json={"publishMmgGuide": False, "exposeNativeResources": True})
    assert not (await state.gateway.list_resources(ctx, None)).resources
    for args in ({}, {"kind": "resource"}, {"include_skills": True}):
        assert not (await invoke(db_app, ctx, "gateway_search_resources", args)).structured_content["items"]
    assert not (await state.gateway.list_skills(ctx, None)).skills
    assert (await invoke(db_app, ctx, "gateway_read_resource", {"uri": guide.uri})).is_error
    assert state.runtime.status() == []


async def test_disabled_and_deleted_services_drop_only_their_own_skills(db_app, monkeypatch):
    state = db_app.app.state
    first = await install_skill_service(db_app.app, db_app.web, monkeypatch)
    second = await install_skill_service(db_app.app, db_app.web, monkeypatch, slug="other")
    ctx, _ = await enabled_context(db_app)
    listed = (await state.gateway.list_skills(ctx, None)).skills
    assert len(listed) == 3
    uris = {skills.resolve_uri(s.uri)[0]: s.uri for s in listed if s.uri != skills.GUIDE_URI}
    assert uris.keys() == {first, second}
    assert uris[first] != uris[second]
    found = await invoke(db_app, ctx, "gateway_search_resources", {"keyword": "review", "match": "exact"})
    assert sorted(i["uri"] for i in found.structured_content["items"]) == sorted(uris.values())
    result = await db_app.web.patch(f"/api/v1/mcps/{first}", json={"mode": "disabled"})
    assert result.status_code == 200
    assert (await db_app.web.delete(f"/api/v1/mcps/{second}")).status_code == 200
    assert [s.uri for s in (await state.gateway.list_skills(ctx, None)).skills] == [skills.GUIDE_URI]
    for uri in uris.values():
        with pytest.raises(MCPError):
            await state.gateway.get_skill(ctx, SimpleNamespace(uri=uri))
        assert (await invoke(db_app, ctx, "gateway_read_resource", {"uri": uri})).is_error
    assert state.runtime.status() == []


async def test_projection_preserves_interoperability_size_boundaries():
    async with downstream() as conn:
        entry = (await conn.discover())["skills"][0]
    main = next(file for file in entry["resources"] if file["uri"] == entry["uri"])
    rest = [dict(main, size=0, uri=f"skill://review/{i}.bin") for i in range(MAX_RESOURCES_PER_SKILL - 1)]
    rest[-1]["size"] = MAX_TOTAL_SIZE - main["size"]
    projected = skills.project("source", dict(entry, resources=[main, *rest]))
    manifest = Skill.model_validate(projected)
    assert len(manifest.resources) == 512
    assert sum(file.size for file in manifest.resources) == 16 * 1024 * 1024
    assert manifest.resources[0].digest == main["digest"]


async def test_resource_only_skill_entries_are_grouped_without_fabricating_manifests(db_app, monkeypatch):
    row, _ = await indexed_catalog(db_app, 0)
    state = db_app.app.state
    scope = await state.catalog.index_scope(row)
    generation = await state.catalog.index.begin_refresh(scope)
    resources = [
        {"name": "diagram", "uri": "skill://figma/diagram/SKILL.md", "title": "Skill: diagram"},
        {"name": "prototype", "uri": "skill://figma/prototype/SKILL.md"},
        {"name": "index", "uri": "skill://index.json"},
        {"name": "attachment", "uri": "skill://figma/diagram/references/usage.md"},
        {"name": "same name", "uri": "dbx://figma/diagram/SKILL.md"},
        {"name": "query", "uri": "skill://figma/other?path=/SKILL.md"},
    ]
    await state.catalog.index.stage_page(generation.id, "resources", resources)
    await state.catalog.index.set_metadata(generation.id, {"skills_declared": False})
    await state.catalog.index.publish(generation.id, expected_scope=scope)
    url = f"/api/v1/mcps/{row.id}/capabilities"
    normal = (await db_app.web.get(url, params={"kind": "resources"})).json()
    assert normal["resource_counts"] == {"total": 6, "ordinary": 1, "skills": 5}
    assert {item["uri"] for item in normal["items"]} == {resources[4]["uri"]}
    assert normal["skill_entry_count"] == 2
    page = (await db_app.web.get(url, params={"kind": "skills", "limit": 1})).json()
    assert page["total"] == 5 and page["skill_status"] == "resource_only"
    assert page["items"][0]["resource_only"] and "file_count" not in page["items"][0]
    files = list(page["items"])
    while page["next_cursor"]:
        page = (await db_app.web.get(url, params={"kind": "skills", "limit": 1, "cursor": page["next_cursor"]})).json()
        files.extend(page["items"])
    assert len(files) == 5 and all(i["resource_only"] for i in files)
    assert all(i["skill_sources"] == ["resource"] for i in files)
    assert {i["name"]: i["resource_role"] for i in files} == {
        "diagram": "entry", "prototype": "entry", "attachment": "attachment", "index": "index", "query": "attachment",
    }
    filtered = (await db_app.web.get(url, params={"kind": "skills", "q": "diagram"})).json()
    assert filtered["total"] == 1 and filtered["resource_counts"] == normal["resource_counts"]
    ctx, _ = await enabled_context(db_app)
    assert all(s.uri == skills.GUIDE_URI for s in (await state.gateway.list_skills(ctx, None)).skills)
    listed = (await state.gateway.list_resources(ctx, None)).resources
    assert sum(str(r.uri) == skills.GUIDE_URI for r in listed) == 1 and len(listed) == 7
    skills_only = await invoke(db_app, ctx, "gateway_search_resources", {"mcp": row.id, "kind": "skill"})
    assert {i["name"] for i in skills_only.structured_content["items"]} == {"diagram", "prototype"}
    mixed = await invoke(db_app, ctx, "gateway_search_resources", {"mcp": row.id})
    assert mixed.structured_content["total"] == 6
    assert sum(i["kind"] == "skill" for i in mixed.structured_content["items"]) == 2
    for mode in ({}, {"kind": "skill"}, {"include_skills": True}):
        hits = await invoke(db_app, ctx, "gateway_search_resources", {
            "mcp": row.id, "uri_prefix": "skill://figma/diagram/SKILL.md", **mode,
        })
        item, = hits.structured_content["items"]
        assert item["kind"] == "skill" and item["resource_only"]
        assert item["read_with"]["arguments"]["uri"] == f'mcp-manager://{row.id}/{resources[0]["uri"]}'
    assert state.runtime.status() == []
    preview_url = f"/api/v1/mcps/{row.id}/skill-preview"
    for file in resources[2:]:
        assert (await db_app.web.post(preview_url, json={"uri": file["uri"]})).status_code == 404

    async def perform(spec, lease, action, uri, *, authorize):
        assert action == "read_resource" and uri == resources[0]["uri"]
        await authorize()
        return {"contents": [{"uri": uri, "text": "# Diagram"}]}

    monkeypatch.setattr(state.runtime, "perform", perform)
    preview = await db_app.web.post(preview_url, json={"uri": resources[0]["uri"]})
    assert preview.json() == {"text": "# Diagram", "truncated": False, "verified": False}
    result = await invoke(db_app, ctx, "gateway_read_resource", item["read_with"]["arguments"])
    assert result.structured_content["contents"][0]["text"] == "# Diagram"
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": False})
    off = (await db_app.web.get(url, params={"kind": "skills"})).json()
    assert not off["publish_skills"] and off["total"] == 5
    readable = await invoke(db_app, ctx, "gateway_read_resource", item["read_with"]["arguments"])
    assert readable.structured_content["contents"][0]["text"] == "# Diagram"
    assert (await db_app.web.post(preview_url, json={"uri": resources[0]["uri"]})).json()["verified"] is False
    listed = (await state.gateway.list_resources(ctx, None)).resources
    assert sum(str(r.uri) == skills.GUIDE_URI for r in listed) == 1 and len(listed) == 7
    assert state.runtime.status() == []


async def test_shared_skill_files_are_unique_in_management_and_mixed_search(db_app):
    row, _ = await indexed_catalog(db_app, 0)
    state = db_app.app.state
    scope = await state.catalog.index_scope(row)
    async with downstream() as conn:
        entry = (await conn.discover())["skills"][0]
    generation = await state.catalog.index.begin_refresh(scope)
    await state.catalog.index.stage_page(generation.id, "skills", [entry])
    await state.catalog.index.stage_page(generation.id, "resources", [
        {"name": "review", "uri": entry["uri"]},
        {"name": "review", "uri": "dbx://other/SKILL.md"},
        {"name": "notes", "uri": "skill://review/refs/notes.txt"},
    ])
    await state.catalog.index.publish(generation.id, expected_scope=scope)
    ctx, _ = await enabled_context(db_app)
    for order in ("global", "personal"):
        result = await db_app.web.get("/api/v1/mcps", params={"order": order})
        item = next(i for i in result.json()["items"] if i["id"] == row.id)
        assert (item["resource_count"], item["ordinary_resource_count"], item["skill_count"]) == (3, 1, 1)
    url = f"/api/v1/mcps/{row.id}/capabilities"
    page = (await db_app.web.get(url, params={"kind": "resources", "limit": 1})).json()
    assert page["total"] == 1 and page["next_cursor"] is None
    # Import verification still needs the complete upstream resource count.
    assert (await state.catalog.index.list_capabilities(scope, kind="resources")).total == 3
    assert page["resource_counts"] == {"total": 3, "ordinary": 1, "skills": 2}
    assert [i["uri"] for i in page["items"]] == ["dbx://other/SKILL.md"]
    skills_page = (await db_app.web.get(url, params={"kind": "skills"})).json()
    assert skills_page["total"] == 2 and skills_page["skill_entry_count"] == 1
    assert skills_page["items"][1]["uri"] == "skill://review/refs/notes.txt"
    assert skills_page["items"][1]["resource_role"] == "attachment"
    assert "resource_only" not in skills_page["items"][0]
    assert skills_page["items"][0]["file_count"] == 3
    assert skills_page["items"][0]["skill_sources"] == ["extension", "resource"]
    assert skills_page["items"][1]["skill_sources"] == ["resource"]
    filtered = (await db_app.web.get(url, params={"kind": "skills", "q": "documents", "limit": 1})).json()
    assert filtered["items"][0]["skill_sources"] == ["extension", "resource"]
    listed = (await state.gateway.list_resources(ctx, None)).resources
    assert sum(str(r.uri) == skills.GUIDE_URI for r in listed) == 1 and len(listed) == 4

    async def search(**params):
        res = await invoke(db_app, ctx, "gateway_search_resources", {"mcp": row.id, **params})
        assert not res.is_error, res
        return res.structured_content

    for params in ({}, {"kind": "resource"}):
        assert (await search(**params))["total"] == 3
    for args in ({"kind": "resource"}, {"include_skills": False}):
        assert {item["kind"] for item in (await search(**args))["items"]} == {"resource"}
    for match in ("exact", "keyword_only", "fuzzy"):
        page = await search(keyword="review", match=match)
        assert sorted(i["kind"] for i in page["items"]) == ["resource", "skill"]
        assert any(i["uri"].endswith("dbx://other/SKILL.md") for i in page["items"])
    page = await search(keyword="*", limit=1)
    entries = list(page["items"])
    while page.get("next_cursor"):
        page = await search(keyword="*", limit=1, cursor=page["next_cursor"])
        entries.extend(page["items"])
    assert page["total"] == len(entries) == 3
    assert sorted(i["kind"] for i in entries) == ["resource", "resource", "skill"]
    assert (await search(include_skills=True, uri_prefix="skill://review/"))["total"] == 2
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": False})
    for args in ({}, {"kind": "resource"}, {"include_skills": True}):
        page = await search(**args)
        assert page["total"] == 3
        assert any(i["uri"].endswith("dbx://other/SKILL.md") for i in page["items"])
    assert (await state.gateway.list_resources(ctx, None)).resources == listed
    assert not any(s.uri.endswith("/review/SKILL.md") for s in (await state.gateway.list_skills(ctx, None)).skills)
    assert state.runtime.status() == []


@pytest.mark.parametrize("legacy", [False, True])
async def test_skill_policy_covers_custom_uri_and_resource_templates(db_app, legacy):
    from mcp_manager.database import McpServer

    state = db_app.app.state
    row = await state.catalog.create({"name": "URI policy", "transport": "stdio", "mode": "disabled",
                                      "config": {"command": "fixture-never-launched"}})
    async with db_app.db.locked() as db:
        (await db.get(McpServer, row.id)).mode = "lazy"
    row = await state.catalog.get(row.id)
    async with downstream() as conn:
        entry = (await conn.discover())["skills"][0]
    entry["uri"] = "dbx://review/SKILL.md"
    for f in entry["resources"]:
        f["uri"] = f["uri"].replace("skill://", "dbx://")
    values = {
        "resources": [{"name": "review", "uri": entry["uri"]}, {"name": "keep", "uri": "dbx://ordinary"},
                      {"name": "diagram", "uri": "skill://figma/diagram/SKILL.md"}],
        "templates": [{"name": "skill-files", "uriTemplate": "skill://review/{path}"},
                      {"name": "ordinary", "uriTemplate": "dbx://ordinary/{id}"}],
        "skills": [entry],
    }
    if legacy:
        state.catalog.save_cache(row, dict(values, cache_status="ready"))
    else:
        scope = await state.catalog.index_scope(row)
        generation = await state.catalog.index.begin_refresh(scope)
        for kind, entries in values.items():
            await state.catalog.index.stage_page(generation.id, kind, entries)
        await state.catalog.index.publish(generation.id, expected_scope=scope)
    ctx, _ = await enabled_context(db_app)
    query = {"mcp": row.id, "include_skills": True, "uri_prefix": "dbx://review/"}
    result = await invoke(db_app, ctx, "gateway_search_resources", query)
    assert [i["kind"] for i in result.structured_content["items"]] == ["skill"]
    for mode in ({}, {"kind": "skill"}, {"include_skills": True}):
        fallback = await invoke(db_app, ctx, "gateway_search_resources", {
            "mcp": row.id, "keyword": "diagram", "uri_prefix": "skill://figma/", **mode,
        })
        item, = fallback.structured_content["items"]
        assert item["kind"] == "skill" and item["resource_only"] and item["uri"].endswith("diagram/SKILL.md")
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": False})
    page = await invoke(db_app, ctx, "gateway_search_resources", {"mcp": row.id})
    assert sorted(i["name"] for i in page.structured_content["items"]) == ["diagram", "keep", "ordinary", "review", "skill-files"]
    assert len((await state.gateway.list_templates(ctx, None)).resource_templates) == 2
    listed = (await state.gateway.list_resources(ctx, None)).resources
    assert sum(str(r.uri) == skills.GUIDE_URI for r in listed) == 1 and len(listed) == 4
    assert any(str(r.uri) == f"mcp-manager://{row.id}/" + entry["uri"] for r in listed)
    assert state.runtime.status() == []


async def test_discover_skills():
    async with downstream() as conn:
        data = await conn.discover()
        assert not data["capability_errors"]
        assert data["skills"][0]["uri"] == "skill://review/SKILL.md"
        assert len(data["skills"][0]["resources"]) == 3


async def test_skills_directory_and_tools(db_app, monkeypatch):
    row, _ = await indexed_catalog(db_app, 1)
    state = db_app.app.state
    async with downstream() as conn:
        scope = await state.catalog.index_scope(row)
        result = await conn.ingest_catalog(state.catalog.index, scope)
        assert result["skill_count"] == 1

    calls = []

    @asynccontextmanager
    async def connect(spec):
        calls.append(spec.id)
        async with downstream() as conn:
            yield conn

    monkeypatch.setattr(state.runtime, "connector", connect)
    ctx, _ = await enabled_context(db_app)
    url = f"/api/v1/mcps/{row.id}/capabilities"
    page = (await db_app.web.get(url + "?kind=skills")).json()
    assert page["total"] == 3 and page["skill_entry_count"] == 1
    assert {item["uri"] for item in page["items"] if item.get("resource_role") == "attachment"} == {
        "skill://review/refs/notes.txt", "skill://review/binary.bin",
    }
    assert page["items"][0]["name"] == "review"
    assert "resources" not in page["items"][0]
    default = await invoke(db_app, ctx, "gateway_search_resources", {})
    assert {i["name"] for i in default.structured_content["items"] if i["kind"] == "skill"} == {"mmg", "review"}
    old = await invoke(db_app, ctx, "gateway_search_resources", {"include_skills": False})
    assert all(i["kind"] != "skill" for i in old.structured_content["items"])
    for args in [{"kind": "skill", "keyword": "*"}, {"kind": "skill", "keyword": "review", "match": "exact"},
                 {"include_skills": True}, {"kind": "skill", "keyword": "documents"}]:
        found = await invoke(db_app, ctx, "gateway_search_resources", args)
        assert not found.is_error, found
        item, = [i for i in found.structured_content["items"] if i["kind"] == "skill" and i["mcp"]["id"] == row.id]
        assert item["name"] == "review"
    uri = item["uri"]
    assert uri.startswith("skill://") and uri.endswith("/review/SKILL.md")
    native = await state.gateway.list_skills(ctx, SimpleNamespace(cursor=None))
    assert native.skills[1].uri == uri
    assert (await state.gateway.get_skill(ctx, SimpleNamespace(uri=uri))).skill == native.skills[1]
    assert calls == []
    read = await invoke(db_app, ctx, "gateway_read_resource", item["read_with"]["arguments"])
    assert not read.is_error, read
    assert "Read refs" in read.structured_content["contents"][0]["text"]
    assert read.structured_content["skill"]["verified"]
    for entry in native.skills[1].resources:
        if entry.uri.endswith("notes.txt"):
            data = await state.gateway.read_resource(ctx, SimpleNamespace(uri=entry.uri))
            assert data.contents[0].text == "notes"
            assert str(data.contents[0].uri) == entry.uri
    assert calls == [row.id]
    for suffix in ("../escape", "%2e%2e/private", "unknown", "refs%2fnotes.txt"):
        bad = await invoke(db_app, ctx, "gateway_read_resource", {"uri": uri.removesuffix("SKILL.md") + suffix})
        assert bad.is_error
    response = await db_app.web.post(f"/api/v1/mcps/{row.id}/skill-preview",
                                     json={"uri": "skill://review/SKILL.md"})
    assert response.status_code == 200, response.text
    assert "Read refs" in response.json()["text"]
    await db_app.web.patch("/api/v1/settings", json={"exposeNativeResources": False})
    assert (await state.gateway.list_skills(ctx, None)).skills == native.skills
    assert (await state.gateway.get_skill(ctx, SimpleNamespace(uri=uri))).skill == native.skills[1]
    assert (await state.gateway.read_resource(ctx, SimpleNamespace(uri=uri))).contents
    assert not (await invoke(db_app, ctx, "gateway_search_resources", {"kind": "skill"})).is_error


async def install_skill_service(app, web, monkeypatch, slug="library"):
    @asynccontextmanager
    async def connect(spec):
        async with downstream() as conn:
            yield conn

    monkeypatch.setattr(app.state.runtime, "connector", connect)
    response = await web.post("/api/v1/mcps", json={
        "name": f"Skill {slug}", "slug": slug, "transport": "stdio",
        "config": {"command": "fixture-never-started"},
    })
    assert response.status_code == 200, response.text
    assert response.json()["skill_count"] == 1, response.text
    return response.json()["id"]


async def test_real_clients_http_and_bridge(running_gateway, monkeypatch):  # noqa: F811
    app, web, url, token, _ = running_gateway
    await install_skill_service(app, web, monkeypatch)
    token_id = (await web.get("/api/v1/tokens")).json()["items"][0]["id"]
    updated = await web.patch("/api/v1/tokens/" + token_id, json={
        "discovery_mode": "discovery", "enable_resource_tools": True,
    })
    assert updated.status_code == 200
    async with AsyncExitStack() as stack:
        http = await stack.enter_async_context(httpx2.AsyncClient(
            headers={"Authorization": "Bearer " + token}, trust_env=False))
        for source in (streamable_http_client(url + "/mcp", http_client=http),
                       StdioServerParameters(command=sys.executable, args=[
                           "-m", "mcp_manager.cli", "stdio", "--url", url], env={"MCP_MANAGER_TOKEN": token})):
            async with Client(source, extensions=[SkillsClientExtension()], cache=None) as client:
                api = client.extension(SkillsClientExtension)
                found = await client.call_tool("gateway_search_resources", {"keyword": "mmg"})
                item, = found.structured_content["items"]
                assert item["kind"] == "skill" and item["uri"] == skills.GUIDE_URI
                old = await client.call_tool("gateway_search_resources", {"keyword": "mmg", "include_skills": False})
                assert not old.is_error and old.structured_content["items"] == []
                guide, listed = (await api.list_skills()).skills
                assert guide.uri == "skill://mmg/SKILL.md"
                resources = (await client.list_resources()).resources
                assert [r.name for r in resources if str(r.uri) == guide.uri] == ["mmg"]
                assert "gateway_search_tools" in (await client.read_resource(guide.uri)).contents[0].text
                assert "gateway_search_tools" in (await api.read_file((await api.get_skill(guide.uri)).skill)).text
                skill = (await api.get_skill(listed.uri)).skill
                assert skill == listed
                assert "Read refs" in (await api.read_file(skill)).text
                assert (await api.read_file(skill, "refs/notes.txt")).text == "notes"
                assert (await api.read_file(skill, "binary.bin")).content == b"\x00\xff"


async def test_global_skill_switch_only_controls_the_extension(db_app, monkeypatch):
    state = db_app.app.state
    server_id = await install_skill_service(db_app.app, db_app.web, monkeypatch)
    ctx, _ = await enabled_context(db_app)
    old = (await state.gateway.list_skills(ctx, None)).skills[1].uri
    endpoint = f"/api/v1/mcps/{server_id}"
    assert (await db_app.web.patch("/api/v1/settings", json={"publishSkills": "false"})).status_code == 422
    await db_app.web.patch("/api/v1/settings", json={"publishMmgGuide": False})
    assert [s.uri for s in (await state.gateway.list_skills(ctx, None)).skills] == [old]
    changed = await db_app.web.patch("/api/v1/settings", json={"publishSkills": False})
    assert changed.status_code == 200, changed.text
    directory = (await db_app.web.get(endpoint + "/capabilities?kind=skills")).json()
    assert directory["publish_skills"] is False and directory["total"] == 3
    assert directory["skill_entry_count"] == 1
    assert directory["resource_counts"] == {"total": 3, "ordinary": 0, "skills": 3}
    assert not (await state.gateway.list_skills(ctx, None)).skills
    for args in ({"kind": "skill"}, {"kind": "skill", "keyword": "review"}, {"include_skills": True}):
        result = await invoke(db_app, ctx, "gateway_search_resources", args)
        assert not result.is_error
        assert any(item["kind"] == "skill" and item["uri"] == old for item in result.structured_content["items"])
    assert state.runtime.status() == []
    with pytest.raises(MCPError):
        await state.gateway.get_skill(ctx, SimpleNamespace(uri=old))
    assert not (await invoke(db_app, ctx, "gateway_read_resource", {"uri": old})).is_error
    assert (await state.gateway.read_resource(ctx, SimpleNamespace(uri=old))).contents
    async with Client(state.protocol, cache=None) as client:
        assert SkillsClientExtension.identifier not in (client.server_capabilities.extensions or {})
    assert (await db_app.web.patch("/api/v1/settings", json={"publishSkills": True})).status_code == 200
    assert (await state.gateway.list_skills(ctx, None)).skills[0].uri == old
    async with Client(state.protocol, cache=None) as client:
        assert SkillsClientExtension.identifier in client.server_capabilities.extensions


async def test_skill_origin_identity_dynamic_and_integrity():
    async with downstream() as conn:
        entry = (await conn.discover())["skills"][0]
    first, second = (skills.project(key, entry) for key in ("one", "two"))
    assert first["uri"] != second["uri"]
    assert skills.resolve_uri(first["uri"]) == ("one", entry["uri"], "SKILL.md")
    assert skills.project("one", dict(entry, resources="dynamic")) == dict(first, resources="dynamic")
    uri = "skill://review/refs/notes.txt"
    for item in ({"uri": uri, "text": "NOTES"}, {"uri": uri, "text": "n"},
                 {"uri": "skill://review/other", "text": "notes"}, {"uri": uri, "blob": "!!"}):
        with pytest.raises(GatewayError, match="verification"):
            skills._verified_content(entry, uri, {"contents": [item]})


async def test_partial_skill_listing_resolves_only_declared_service(db_app, monkeypatch):
    state = db_app.app.state
    server_id = await install_skill_service(db_app.app, db_app.web, monkeypatch)
    ctx, _ = await enabled_context(db_app)
    native = await state.gateway.list_skills(ctx, None)
    uri = native.skills[1].uri
    scope = await state.catalog.index_scope(await state.catalog.get(server_id))
    generation = await state.catalog.index.begin_refresh(scope)
    await state.catalog.index.set_metadata(generation.id, {"skills_declared": True})
    await state.catalog.index.publish(generation.id, expected_scope=scope)
    assert [s.uri for s in (await state.gateway.list_skills(ctx, None)).skills] == ["skill://mmg/SKILL.md"]
    assert state.runtime.status() == []
    assert (await state.gateway.get_skill(ctx, SimpleNamespace(uri=uri))).skill.uri == uri
    result = await invoke(db_app, ctx, "gateway_read_resource", {"uri": uri})
    assert not result.is_error, result
    assert result.structured_content["skill"]["verified"] is True


async def test_skill_read_is_fenced_when_service_is_disabled(db_app, monkeypatch):
    state = db_app.app.state
    server_id = await install_skill_service(db_app.app, db_app.web, monkeypatch)
    ctx, _ = await enabled_context(db_app)
    uri = (await state.gateway.list_skills(ctx, None)).skills[1].uri
    original = state.runtime.perform

    async def disable_before_return(spec, lease_id, operation, *args, **kwargs):
        result = await original(spec, lease_id, operation, *args, **kwargs)
        if operation == "read_resource":
            response = await db_app.web.patch(f"/api/v1/mcps/{server_id}", json={"mode": "disabled"})
            assert response.status_code == 200
        return result

    monkeypatch.setattr(state.runtime, "perform", disable_before_return)
    result = await invoke(db_app, ctx, "gateway_read_resource", {"uri": uri})
    assert result.is_error and result.structured_content["error"]["code"] == "permission_revoked"
    assert "Read refs" not in str(result)


async def test_guide_after_full_page_of_snapshots_and_revocation(db_app):
    row, _ = await indexed_catalog(db_app, 0)
    gateway = db_app.app.state.gateway
    ctx, _ = await enabled_context(db_app)
    user, token, _ = await gateway.principal(ctx.request)
    sources = ["skill://review/refs/notes.txt"] + [f"fixture://docs/{i}" for i in range(49)]
    await gateway.capture_embedded(ctx.request, user, token, row, {"content": [
        {"type": "resource", "resource": {"uri": source, "text": "snapshot"}} for source in sources
    ]})
    first = await gateway.list_resources(ctx, None)
    assert first.next_cursor and len(first.resources) == 50
    old = str(first.resources[-1].uri)
    second = await gateway.list_resources(ctx, SimpleNamespace(cursor=first.next_cursor))
    assert not second.next_cursor and [str(r.uri) for r in second.resources] == [skills.GUIDE_URI]
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": False})
    visible = await gateway.list_resources(ctx, None)
    assert visible.resources == first.resources and visible.next_cursor
    result = await invoke(db_app, ctx, "gateway_search_resources", {"kind": "resource", "limit": 100})
    assert old in {item["uri"] for item in result.structured_content["items"]}
    assert (await gateway.read_resource(ctx, SimpleNamespace(uri=old))).contents[0].text == "snapshot"
    assert (await gateway.list_resources(ctx, SimpleNamespace(cursor=first.next_cursor))).resources == second.resources


async def test_guide_revoked_during_native_listing(db_app, monkeypatch):
    gateway = db_app.app.state.gateway
    ctx, _ = await enabled_context(db_app)
    original = gateway.revalidate_search_scope

    async def revoke(request, expected):
        await db_app.web.patch("/api/v1/settings", json={"publishMmgGuide": False})
        await original(request, expected)

    monkeypatch.setattr(gateway, "revalidate_search_scope", revoke)
    with pytest.raises(GatewayError, match="publication changed"):
        await gateway.list_resources(ctx, None)


async def test_skill_list_pages_are_atomic_and_bound_to_directory(db_app):
    async with downstream() as conn:
        entry = (await conn.discover())["skills"][0]
    row, _ = await indexed_catalog(db_app, 1)
    state = db_app.app.state
    scope = await state.catalog.index_scope(row)
    generation = await state.catalog.index.begin_refresh(scope)
    entries = [skills.project(f"source-{i}", entry) for i in range(51)]
    await state.catalog.index.stage_page(generation.id, "skills", entries)
    await state.catalog.index.stage_page(generation.id, "skills", [dict(
        skills.project("unverified", entry), resources="dynamic")])
    await state.catalog.index.publish(generation.id, expected_scope=scope)
    ctx, _ = await enabled_context(db_app)
    first = await state.gateway.list_skills(ctx, None)
    assert first.next_cursor and first.cache_scope == "private"
    page = await state.catalog.index.list_capabilities(scope, kind="skills", separate_skills=True)
    assert all(item["skill_sources"] == ["extension"] for item in page.items)
    second = await state.gateway.list_skills(ctx, SimpleNamespace(cursor=first.next_cursor))
    assert not second.next_cursor
    assert len({item.uri for item in first.skills + second.skills}) == 53
    assert first.skills[0].uri == "skill://mmg/SKILL.md"
    manifests = first.skills[1:] + second.skills
    dynamic, = [item for item in manifests if item.resources == "dynamic"]
    assert (await state.gateway.get_skill(ctx, SimpleNamespace(uri=dynamic.uri))).skill == dynamic
    assert sum(len(item.resources) == 3 for item in manifests) == 51
    assert state.runtime.status() == []
    generation = await state.catalog.index.begin_refresh(scope)
    await state.catalog.index.publish(generation.id, expected_scope=scope)
    with pytest.raises(GatewayError, match="[Cc]ursor"):
        await state.gateway.list_skills(ctx, SimpleNamespace(cursor=first.next_cursor))


async def test_resource_skill_refresh_and_native_controls(db_app, monkeypatch):
    row, _ = await indexed_catalog(db_app, 1)
    state = db_app.app.state
    ctx, _ = await enabled_context(db_app)
    root = "skill://figma/diagram/"
    main = root + "SKILL.md"
    files = {
        main: "---\nname: diagram\ndescription: Draw charts\n---\n正文",
        root + "refs/a.md": "附件",
        "skill://figma/bad/SKILL.md": "No frontmatter",
        "skill://index.json": "[]",
    }
    reads = []

    async def perform(spec, lease, action, uri, *, authorize):
        await authorize()
        assert action == "read_resource"
        return {"contents": [{"uri": uri, "text": files[uri]}]}

    async with downstream() as conn:
        pages = conn._pages

        async def with_files(method, key, budget):
            async for batch in pages(method, key, budget):
                yield batch
            if key == "resources":
                for uri in files:
                    yield [{"uri": uri, "name": "file"}]

        async def read(uri):
            reads.append(uri)
            return {"contents": [{"uri": uri, "text": files[uri]}]}

        monkeypatch.setattr(conn, "_pages", with_files)
        monkeypatch.setattr(conn, "read_resource", read)
        await conn.ingest_catalog(state.catalog.index, await state.catalog.index_scope(row))
    assert sorted(reads) == sorted([main, root + "refs/a.md", "skill://figma/bad/SKILL.md"])
    gateway = state.gateway
    monkeypatch.setattr(state.runtime, "perform", perform)
    entries = (await gateway.list_skills(ctx, None)).skills
    assert sorted(s.name for s in entries) == ["diagram", "mmg", "review"]
    diagram, = [s for s in entries if s.name == "diagram"]
    assert len(diagram.resources) == 2
    directory = (await db_app.web.get(f"/api/v1/mcps/{row.id}/capabilities?kind=skills")).json()
    converted, = [item for item in directory["items"] if item["uri"] == main]
    assert converted["resource_manifest"] and converted["skill_sources"] == ["resource"]
    found = await invoke(db_app, ctx, "gateway_search_resources", {"mcp": row.id, "uri_prefix": main})
    only, = found.structured_content["items"]
    assert only["kind"] == "skill" and only["uri"] == diagram.uri
    assert (await gateway.get_skill(ctx, SimpleNamespace(uri=diagram.uri))).skill == diagram
    ref, = [r for r in diagram.resources if r.uri.endswith("refs/a.md")]
    assert ref.size == len("附件".encode()) and ref.digest.startswith("sha256:")
    assert (await gateway.read_resource(ctx, SimpleNamespace(uri=ref.uri))).contents[0].text == "附件"
    files[root + "refs/a.md"] = "变化"
    with pytest.raises(MCPError):
        await gateway.read_resource(ctx, SimpleNamespace(uri=ref.uri))
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": False, "publishMmgGuide": False})
    assert not (await gateway.list_skills(ctx, None)).skills
    raw = f"mcp-manager://{row.id}/{main}"
    assert raw in {str(r.uri) for r in (await gateway.list_resources(ctx, None)).resources}
    assert (await gateway.read_resource(ctx, SimpleNamespace(uri=raw))).contents[0].text == files[main]
    with pytest.raises(MCPError):
        await gateway.get_skill(ctx, SimpleNamespace(uri=diagram.uri))
    await db_app.web.patch("/api/v1/settings", json={"publishSkills": True, "exposeNativeResources": False})
    assert len((await gateway.list_skills(ctx, None)).skills) == 2
    assert (await gateway.get_skill(ctx, SimpleNamespace(uri=diagram.uri))).skill == diagram
    assert not (await gateway.list_resources(ctx, None)).resources
    assert (await gateway.read_resource(ctx, SimpleNamespace(uri=diagram.uri))).contents[0].text == files[main]
    files[root + "refs/a.md"] = "附件"
    assert (await gateway.read_resource(ctx, SimpleNamespace(uri=ref.uri))).contents[0].text == "附件"
    assert (await gateway.read_resource(ctx, SimpleNamespace(uri=raw))).contents[0].text == files[main]
    with pytest.raises(MCPError):
        await gateway.read_resource(ctx, SimpleNamespace(uri=diagram.uri.replace("SKILL.md", "private.txt")))


async def test_dynamic_skill_checks_metadata_without_claiming_integrity(db_app, monkeypatch):
    state = db_app.app.state
    row, _ = await indexed_catalog(db_app, 0)
    scope = await state.catalog.index_scope(row)
    ctx, _ = await enabled_context(db_app)
    source = "skill://sample/SKILL.md"
    entry = {"uri": source, "frontmatter": {"name": "sample", "description": "Dynamic"}, "resources": "dynamic"}
    generation = await state.catalog.index.begin_refresh(scope)
    await state.catalog.index.stage_page(generation.id, "skills", [entry])
    await state.catalog.index.stage_page(generation.id, "resources", [{"name": "sample", "uri": source}])
    await state.catalog.index.publish(generation.id, expected_scope=scope)
    posted = (await state.gateway.list_skills(ctx, None)).skills
    assert len(posted) == 2 and posted[1].resources == "dynamic"
    page = await state.catalog.index.list_capabilities(scope, kind="skills", separate_skills=True)
    assert page.items[0]["skill_sources"] == ["extension", "resource"]
    uri = posted[1].uri
    body = "---\nname: sample\ndescription: Dynamic\n---\nfirst"

    async def perform(spec, lease, action, requested, *, authorize):
        await authorize()
        assert action == "read_resource" and requested == source
        return {"contents": [{"uri": requested, "text": body}]}

    monkeypatch.setattr(state.runtime, "perform", perform)
    result = await invoke(db_app, ctx, "gateway_read_resource", {"uri": uri})
    assert result.structured_content["skill"] == {"verified": False, "uri": uri, "resources": "dynamic"}
    body = body.replace("first", "second")
    assert (await state.gateway.read_resource(ctx, SimpleNamespace(uri=uri))).contents[0].text == body
    body = body.replace("Dynamic", "Changed")
    with pytest.raises(MCPError):
        await state.gateway.read_resource(ctx, SimpleNamespace(uri=uri))


async def test_resource_conversion_keeps_failures_out_of_the_skill_directory():
    from mcp_manager.protocol.transports import DiscoveryBudget

    main = "skill://example/SKILL.md"
    files = {main, "skill://example/notes.md"}
    reads = []

    async def read(uri):
        reads.append(uri)
        if uri != main:
            raise ValueError("missing attachment")
        return {"contents": [{"uri": main, "text": "---\nname: example\ndescription: Test\n---\n"}]}

    async def collect(native, budget, authorize=None):
        return [entry async for entry in skills.resource_manifests(files, native, read, budget, authorize)]

    assert await collect({main}, DiscoveryBudget()) == []
    assert not reads
    assert await collect(set(), DiscoveryBudget()) == []
    assert reads == [main, "skill://example/notes.md"]
    with pytest.raises(GatewayError, match="page budget"):
        await collect(set(), DiscoveryBudget(max_pages=1))

    async def revoked():
        raise GatewayError("permission_revoked", "revoked")

    with pytest.raises(GatewayError, match="revoked"):
        await collect(set(), DiscoveryBudget(), revoked)
    assert reads == [main, "skill://example/notes.md", main]


@pytest.mark.parametrize("preview", [True, False])
async def test_skill_recovery_counts_once_and_ignores_unrelated_changes(db_app, monkeypatch, preview):
    import httpx

    state = db_app.app.state
    server_id = await install_skill_service(db_app.app, db_app.web, monkeypatch)
    other_id = await install_skill_service(db_app.app, db_app.web, monkeypatch, slug="other")
    ctx, _ = await enabled_context(db_app)
    original = state.runtime.connector
    attempts = []

    @asynccontextmanager
    async def connect(spec):
        attempts.append(spec.id)
        if len(attempts) == 1:
            raise httpx.ConnectError("ConnectError")
        async with original(spec) as conn:
            response = await db_app.web.patch(f"/api/v1/mcps/{other_id}", json={"mode": "disabled"})
            assert response.status_code == 200
            yield conn

    monkeypatch.setattr(state.runtime, "connector", connect)
    row = await state.catalog.get(server_id)
    uri = "skill://review/SKILL.md"

    async def read():
        if preview:
            response = await db_app.web.post(f"/api/v1/mcps/{server_id}/skill-preview", json={"uri": uri})
            return response.status_code == 200
        result = await invoke(db_app, ctx, "gateway_read_resource", {"uri": skills.public_uri(server_id, uri)})
        return not result.is_error

    assert not await read()
    assert state.catalog.cached(row)["startup_failure_count"] == 1
    assert await read()
    assert state.catalog.cached(row)["startup_failure_count"] == 0
    assert attempts == [server_id, server_id]
    logs = await state.logs.query(mcp_id=server_id, call_kind="skill")
    assert logs["total"] == 2
    assert {i["status"] for i in logs["items"]} == {"success", "gateway_error"}
    for item in logs["items"]:
        assert item["target_name"] == "review"
        assert item["upstream_uri"] == uri
