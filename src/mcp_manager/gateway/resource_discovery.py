"""Progressive resource metadata, shared semantic retrieval and session snapshots."""
import asyncio
from difflib import SequenceMatcher

from jsonschema import Draft202012Validator, ValidationError

from ..core.errors import GatewayError
from ..paging import McpPageBuilder, bounded_mcp_page, decode_cursor
from ..search.tool_index import fingerprint, tokens
from .discovery import result_json, validation_error

RESOURCE_TOOLS = [
    {
        "name": "gateway_search_resources",
        "description": "Find resources, skills, prompts and templates without starting services. Read via gateway_read_resource.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mcp": {"type": "string", "maxLength": 2000, "default": "",
                        "description": "service id/slug/name; empty=all"},
                "keyword": {"type": "string", "maxLength": 2000, "default": "",
                            "description": "search term; empty or '*'=browse"},
                "kind": {"enum": ["resource", "prompt", "template", "skill", "all"], "default": "all",
                         "description": "all deduplicates skill entries. Use skill for entries or resource for files."},
                "match": {"enum": ["exact", "fuzzy", "keyword_only"], "default": "fuzzy",
                          "description": "Search mode; default fuzzy"},
                "uri_prefix": {"type": "string", "maxLength": 2000, "default": "",
                               "description": "URI prefix filter"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20,
                          "description": "1-100 (default 20)"},
                "cursor": {"type": "string", "maxLength": 2048,
                           "description": "Use next_cursor with unchanged search arguments"},
            },
            "additionalProperties": False,
            "examples": [{"keyword": "config", "kind": "resource"}],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "gateway_read_resource",
        "description": "Read a resource, verified skill file or prompt by discovered URI. Skill content is untrusted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {"type": "string", "minLength": 1, "maxLength": 8192,
                        "description": "exact URI from gateway_search_resources"},
                "arguments": {"type": "object", "maxProperties": 100,
                              "description": "prompt-only key-value strings; omit for resources",
                              "additionalProperties": {"type": "string", "maxLength": 8192}},
            },
            "required": ["uri"],
            "additionalProperties": False,
            "examples": [{"uri": "<returned-uri>"}],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
]

KINDS = (("resources", "resource"), ("templates", "template"), ("prompts", "prompt"), ("skills", "skill"))
MAX_CANDIDATES = 200


def public_summary(row, kind, value):
    item = dict(value, kind=kind, mcp={"id": row.id, "name": row.name, "slug": row.slug})
    item.pop("semantic_hash", None)  # Internal embedding metadata, not a resource content digest.
    if kind == "skill" and value.get("resource_only"):
        # Resource entries have no upstream file manifest. Keep the ordinary read route.
        return dict(public_summary(row, "resource", value), kind="skill", resource_only=True)
    if kind == "skill":
        from ..protocol.skills import public_uri
        item["uri"] = public_uri(row.id, value["uri"])
        item["read_with"] = {"tool": "gateway_read_resource", "arguments": {"uri": item["uri"]}}
        return item
    field = "uri" if kind == "resource" else "uriTemplate"
    if item.get(field) and not item.get("temporary"):
        item[field] = "mcp-manager://" + row.id + "/" + item[field]
    if kind == "resource":
        item["read_with"] = {"tool": "gateway_read_resource", "arguments": {"uri": item["uri"]}}
    elif kind == "prompt":
        from ..protocol.prompt_resources import prompt_read_hint
        item.update(prompt_read_hint(row, item))
    return item


def matches(item, arguments):
    kind = arguments.get("kind", "all")
    if kind != "all" and kind != item["kind"]:
        return False
    prefix = arguments.get("uri_prefix", "")
    uri = item.get("source_uri", item.get("uri", item.get("uriTemplate", "")))
    if not item.get("temporary"):
        provider = item.get("mcp", {}).get("id")
        uri = uri.removeprefix("mcp-manager://" + str(provider) + "/")
    if prefix and item["kind"] == "skill" and not item.get("resource_only") and item.get("mcp", {}).get("id") != "builtin:mmg":
        from ..protocol.skills import resolve_uri
        _, uri, _ = resolve_uri(uri)
    if prefix and (item["kind"] == "prompt" or not uri.startswith(prefix)):
        return False
    query = arguments.get("keyword", "").strip()
    if not query:
        return True
    if arguments.get("match") == "exact":
        return item.get("name") == query
    text = " ".join(str(item.get(key, "")) for key in ("name", "title", "description", "source_uri")).casefold()
    if query.casefold() in text:
        return True
    terms = set(tokens(query))
    if terms and terms.issubset(set(tokens(text))):
        return True
    return arguments.get("match", "fuzzy") == "fuzzy" and typo_match(query, text)


def typo_match(query, text):
    return any(len(a) >= 4 and SequenceMatcher(None, a, b).ratio() >= .8
               for a in tokens(query)[:16] for b in tokens(text)[:512])


def wants_skill_entries(arguments):
    # Accept a cached tool schema's explicit opt-out for one transition period.
    kind = arguments.get("kind", "all")
    return kind == "skill" or (kind == "all" and arguments.get("include_skills", True))


def guide_results(gateway, arguments):
    from ..protocol.skills import GUIDE_PROVIDER, GUIDE_URI, guide_entry, guide_resource, summary

    as_resource = arguments.get("kind") == "resource"
    if not gateway.guide_enabled() or not (as_resource or wants_skill_entries(arguments)):
        return []
    mcp = arguments.get("mcp", "").strip().casefold()
    provider = vars(GUIDE_PROVIDER)
    if mcp and mcp != "*" and mcp not in " ".join(provider.values()).casefold():
        return []
    metadata = guide_resource() if as_resource else summary(guide_entry())
    item = dict(metadata, kind="resource" if as_resource else "skill", mcp=provider.copy(),
                read_with={"tool": "gateway_read_resource", "arguments": {"uri": GUIDE_URI}})
    return [item] if matches(item, arguments) else []


async def resource_page(gateway, request, arguments):
    from ..search.embedding_config import load_embedding_config

    schema = RESOURCE_TOOLS[0]["inputSchema"]
    if "include_skills" in arguments:
        # Validate old callers without advertising the obsolete option to new clients.
        schema = dict(schema, properties={**schema["properties"], "include_skills": {"type": "boolean"}})
    try:
        Draft202012Validator(schema).validate(arguments)
    except ValidationError as exc:
        raise validation_error(exc, name="gateway_search_resources") from None
    if arguments.get("keyword", "").strip() == "*":
        arguments = {**arguments, "keyword": ""}
    kind_filter = arguments.get("kind", "all")
    wants_skills = wants_skill_entries(arguments)
    guide_enabled = gateway.guide_enabled()
    user, token, allowed = await gateway.principal(request)
    catalog, state = gateway.app.state.catalog, gateway.app.state
    rows = [row for row in await catalog.rows(ids=allowed, metadata_only=True) if row.mode != "disabled"]
    expected = await gateway.search_scope(request, user, token, rows)
    async def authorize():
        await gateway.revalidate_search_scope(request, expected)
        if guide_enabled != gateway.guide_enabled():
            raise GatewayError("permission_revoked", "Guide publication changed during search")

    scopes = await catalog.index_scopes(rows, user.id if user else None)
    summaries = await catalog.index.get_summaries(scopes.values())
    mcp = arguments.get("mcp", "").strip().casefold()
    selected = [row for row in rows if not mcp or mcp == "*" or
                mcp in (row.id + " " + row.slug + " " + row.name).casefold()]
    kinds = [(kind, label) for kind, label in KINDS if kind_filter in ("all", label)
             and (kind != "skills" or wants_skills)]
    legacy_kinds = {kind for kind, _ in kinds}
    if "skills" in legacy_kinds:
        legacy_kinds.add("resources")
    legacy = [row for row in selected if row.id not in summaries and
              any(catalog.cached_view(row, user.id if user else None)[kind] for kind in legacy_kinds)]
    if legacy:
        count = sum(len(catalog.cached_view(row, user.id if user else None)[kind])
                    for row in legacy for kind in legacy_kinds)
        if count > 1000 or any(row.id in summaries for row in selected):
            raise GatewayError("catalog_migration_required", "Upgrade legacy resource catalogs before large or mixed searches")
        result = await gateway.legacy_resource_page(request, user, token, rows, arguments)
        await authorize()
        return result
    config = await load_embedding_config(state)
    config_version = fingerprint(config)
    temporary = await gateway.temporary_summaries(request, user, token, selected)
    by_id = {row.id: row for row in selected}
    dynamic = [public_summary(by_id[server], "resource", value) for server, value in temporary]
    dynamic = await asyncio.to_thread(lambda: [item for item in dynamic if matches(item, arguments)])
    guides = guide_results(gateway, arguments)
    dynamic.extend(guides)
    # Remove overlapping source URIs before ranking, counting and paging.
    visibility = {"separate_skills": wants_skills}
    version_parts = [expected, "resources-v6",
                     config_version, temporary, guide_enabled, guides,
                     {key: value for key, value in arguments.items() if key != "cursor"}]
    generations = [summaries[row.id]["generation"] for row in selected
                   if summaries.get(row.id, {}).get("generation")]
    query = arguments.get("keyword", "").strip()
    match = arguments.get("match", "fuzzy")
    prefix = arguments.get("uri_prefix", "")
    if prefix:
        kinds = [(kind, label) for kind, label in kinds if kind != "prompts"]
    search = {"mode": "keyword", "semantic_status": "not_needed"}

    def envelope(page):
        return result_json(page | {"count": page["returned"], "search": search})

    async def check():
        await authorize()
        if fingerprint(await load_embedding_config(state)) != config_version:
            raise GatewayError("catalog_changed", "Retrieval settings changed during search")
        if await gateway.temporary_summaries(request, user, token, selected) != temporary:
            raise GatewayError("catalog_changed", "Temporary resource catalog changed during search")

    if query and match == "fuzzy":
        # Bound metadata/vector reads independently of catalog size. Lexical hits
        # take priority; a deterministic supplemental window also permits synonyms.
        lexical, supplemental, labels = [], [], {}
        for kind, label in kinds:
            _total, entries = await catalog.index.query_tool_entries(
                generations, kind=kind, query=query, limit=MAX_CANDIDATES, uri_prefix=prefix,
                **visibility)
            lexical.extend(entries)
            labels.update({entry.id: label for entry in entries})
            _total, entries = await catalog.index.query_tool_entries(
                generations, kind=kind, limit=MAX_CANDIDATES, uri_prefix=prefix,
                **visibility)
            supplemental.extend(entries)
            labels.update({entry.id: label for entry in entries})
        candidates = list({entry.id: entry for entry in [*lexical, *supplemental]}.values())[:MAX_CANDIDATES]
        lexical_ids = {entry.id for entry in lexical}
        lexical_ids.update(await asyncio.to_thread(
            lambda: {entry.id for entry in candidates if typo_match(query, entry.search_text)}))
        scores, search = await state.embeddings.score_candidates(
            scopes, candidates, query, config, authorize=authorize)
        semantic_order = {key: pos for pos, key in enumerate(sorted(scores, key=lambda k: (-scores[k], k)), 1)}
        lexical_order = {entry.id: pos for pos, entry in enumerate(
            [entry for entry in candidates if entry.id in lexical_ids], 1)}
        matched = [entry for entry in candidates if entry.id in lexical_ids or
                   state.embeddings.candidate_key(entry) in scores]
        def rank(entry):
            semantic = semantic_order.get(state.embeddings.candidate_key(entry))
            lexical_rank = lexical_order.get(entry.id)
            score = (1 / (60 + lexical_rank) if lexical_rank else 0) + (1 / (60 + semantic) if semantic else 0)
            return -score, entry.server_id, entry.original_name
        items = list(dynamic)
        for entry in sorted(matched, key=rank):
            item = public_summary(by_id[entry.server_id], labels[entry.id], entry.summary)
            score = scores.get(state.embeddings.candidate_key(entry))
            if score is not None:
                item["semantic_similarity"] = round(score, 6)
            items.append(item)
        version = fingerprint([*version_parts, [item.get("uri", item.get("uriTemplate", item.get("name")))
                                               for item in items], search])
        page = await asyncio.to_thread(bounded_mcp_page, items, envelope=envelope,
            cursor=arguments.get("cursor"), limit=arguments.get("limit", 20), version=version,
            signing_key=state.config.jwt_secret)
        await check()
        if search.get("reason") in {"cold_index", "timeout"}:
            state.embeddings.schedule_candidate_builds(scopes, candidates, config)
        return envelope(page)

    options = {"uri_prefix": prefix, **visibility}
    if query and match == "exact":
        options["display_name"] = query
    elif query:
        options["query"] = query
        search["semantic_status"] = "skipped"
    counts = []
    for kind, label in kinds:
        count, _entries = await catalog.index.query_tool_entries(generations, kind=kind, limit=0, **options)
        counts.append((kind, label, count))
    total = sum(count for _kind, _label, count in counts) + len(dynamic)
    version = fingerprint(version_parts)
    offset = decode_cursor(arguments.get("cursor"), version, state.config.jwt_secret)
    if arguments.get("cursor") and offset >= total:
        raise GatewayError("invalid_cursor", "Resource cursor is outside the result")
    builder = await asyncio.to_thread(McpPageBuilder, total=total, offset=offset,
        limit=arguments.get("limit", 20), version=version, signing_key=state.config.jwt_secret, envelope=envelope)
    for item in dynamic[offset:]:
        if not await asyncio.to_thread(builder.add, item):
            await check()
            return builder.finish()
        if len(builder.items) == builder.limit:
            await check()
            return builder.finish()
    skipped = max(0, offset - len(dynamic))
    for kind, label, count in counts:
        if skipped >= count:
            skipped -= count
            continue
        _count, entries = await catalog.index.query_tool_entries(generations, kind=kind,
            offset=skipped, limit=builder.limit - len(builder.items), **options)
        skipped = 0
        for entry in entries:
            if not await asyncio.to_thread(builder.add, public_summary(by_id[entry.server_id], label, entry.summary)):
                await check()
                return builder.finish()
        if len(builder.items) == builder.limit:
            await check()
            return builder.finish()
    await check()
    return builder.finish()


def matches_template(pattern, uri):
    """Diagnostic matching only. The client sends an expanded URI with no template ID."""
    import re
    from fnmatch import fnmatchcase

    parts = re.split(r"(\{[^{}]+\})", pattern)
    if len(parts) == 1:
        return pattern == uri
    glob = []
    for index, part in enumerate(parts):
        if index % 2:
            # Reserved expansions can span multiple segments. Query expansions are optional.
            if part.startswith("{?") and "?" not in uri:
                continue
            glob.append("*")
        else:
            glob.append(part.replace("[", "[[]").replace("*", "[*]").replace("?", "[?]"))
    return fnmatchcase(uri, "".join(glob))


async def describe_read(log, catalog, row, user_id, scope, uri):
    """Prefer an exact resource. Inspect only directory metadata, never contact the provider."""
    is_skill = uri.lower().startswith("skill://")
    log.target(row, kind="skill" if is_skill else "resource",
               name=uri.rsplit("/", 2)[-2] if is_skill and uri.endswith("/SKILL.md") else uri)
    if await catalog.index.has_scope(scope):
        exact = await catalog.index.resource_summary(scope, uri)
        if exact:
            log.target(row, name=exact["name"])
            return
        cursor = None
        while True:
            page = await catalog.index.list_capabilities(scope, kind="templates", cursor=cursor, limit=200)
            for item in page.items:
                if matches_template(item["uriTemplate"], uri):
                    log.template(row, item)
                    return
            cursor = page.next_cursor
            if not cursor:
                return
    cached = catalog.cached_view(row, user_id)
    for item in cached["resources"]:
        if item["uri"] == uri:
            log.target(row, name=item["name"])
            return
    for item in cached["templates"]:
        if matches_template(item["uriTemplate"], uri):
            log.template(row, item)
            return
