"""Resolve a single authorized tool and recover stale metadata before dispatch."""
from ..core.errors import GatewayError
from ..core.services import alias


async def resolve_target(catalog, name, user_id, *, resolve, load_allowed, authorize_scope, health):
    """Pin the selected route to its publication. Recovery may renew credentials."""
    ref = await resolve()
    if ref:
        expected_scope = await catalog.index.get_generation_scope(ref.generation)
        row = await catalog.get(expected_scope.server_id)
        await health.bind(row, user_id)
        original_name = ref.original_name
        if row.auth_type == "oauth":
            # Renew before freezing the execution scope, never after dispatch.
            _spec, prepared_scope = await catalog.prepare_scope(
                row, user_id, authorize=lambda: authorize_scope(row),
            )
            if prepared_scope != expected_scope:
                await catalog.ensure_ready(
                    row, user_id,
                    authorize=lambda: authorize_scope(row),
                )
                fresh_ref = await resolve()
                if fresh_ref is None:
                    raise GatewayError("tool_not_found", "Tool is absent from the refreshed MCP directory")
                expected_scope = await catalog.index.get_generation_scope(fresh_ref.generation)
                original_name = fresh_ref.original_name
        return row, original_name, expected_scope

    allowed = await load_allowed()
    return await _legacy_target(catalog, name, user_id, allowed, resolve, authorize_scope, health)


async def _legacy_target(catalog, name, user_id, allowed, resolve, authorize_scope, health):
    """Look up old aliases against service metadata without loading unrelated schemas."""
    expected_scope = None
    candidates = [row for row in await catalog.rows(ids=allowed, metadata_only=True)
                  if name.startswith((row.id + "__", (row.slug + "__")[:47]))]
    row, original_name = None, None
    for candidate in candidates:
        if candidate.mode != "disabled" and candidate.auth_type == "oauth":
            await health.bind(await catalog.get(candidate.id), user_id)
            _spec, scope = await catalog.prepare_scope(
                await catalog.get(candidate.id), user_id,
                authorize=lambda candidate=candidate: authorize_scope(candidate),
            )
        else:
            scope = await catalog.index_scope(candidate, user_id)
        summary = (await catalog.index.get_summaries([scope])).get(candidate.id)
        if candidate.mode == "disabled":
            continue
        if (summary and summary["cache_status"] != "ready") or (
            not summary and catalog.cached_view(candidate, user_id)["cache_status"] != "ready"
        ):
            async def authorize_recovery(candidate=candidate):
                # Read-only discovery validates its own fresh credential scope.
                await authorize_scope(candidate)

            await authorize_recovery()
            await catalog.ensure_ready(
                await catalog.get(candidate.id), user_id, authorize=authorize_recovery,
            )
            recovered = await resolve()
            if recovered:
                expected_scope = await catalog.index.get_generation_scope(recovered.generation)
                row = await catalog.get(expected_scope.server_id)
                original_name = recovered.original_name
                break
        if await catalog.index.has_scope(scope):
            continue
        for tool in catalog.cached_view(candidate, user_id)["tools"]:
            if name in {alias(candidate.slug, tool["name"]), candidate.id + "__" + tool["name"]}:
                if row is not None:
                    raise GatewayError("catalog_route_conflict", "Gateway name has multiple authorized routes")
                row, original_name = candidate, tool["name"]
    if row is None:
        raise GatewayError("tool_not_found", "Tool not found in authorized cache; ask an administrator to refresh")
    row = await catalog.get(row.id)
    return row, original_name, expected_scope
