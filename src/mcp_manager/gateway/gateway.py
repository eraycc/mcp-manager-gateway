"""Authenticated MCP wire endpoint and lease extension shared by the stdio bridge."""
import asyncio
import hashlib
import json
import secrets
import time
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
from fastapi import APIRouter, HTTPException, Request
from jsonschema import Draft202012Validator, ValidationError
from mcp import types
from mcp.extensions.skills.server import Skills
from mcp.extensions.skills.types import GetSkillResult, ListSkillsResult, Skill
from mcp.server import apply_extensions
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from sqlalchemy import select
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..about import NAME, VERSION
from ..core.endpoints import MCP_PATH, OAUTH_MCP_PATH
from ..core.errors import GatewayError
from ..core.services import alias, catalog_owner
from ..database import ApiToken, User
from ..identity.access import authenticate_token, expired
from ..mcp_oauth.policy import challenge, transport_allowed
from ..paging import McpPageBuilder, decode_cursor
from ..persistence.oauth_grants import active_keys
from ..proposals.proposals import list_proposals, resource_index, submit_proposals
from ..protocol import skills
from ..protocol.schema_validation import ToolInputValidationError
from .discovery import DISCOVERY, Discovery, result_json, validate_meta, validation_error
from .principals import matches_token
from .resource_discovery import RESOURCE_TOOLS
from .resource_notifications import ResourceNotifications, ResourceServer

router = APIRouter(prefix="/gateway/v1")

PROPOSAL_TOOL = {
    "name": "gateway_mcp_proposals",
    "description": "Submit MCPs for approval or list proposals. Only approvers set mode, isolation, and config_isolation.",
    "inputSchema": {
        "type": "object",
        "oneOf": [
            {
                "type": "object",
                "required": ["name", "transport", "config"],
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 128,
                                 "description": "MCP service display name"},
                    "slug": {"type": "string", "minLength": 1, "maxLength": 64,
                                 "description": "Stable unique service slug; optional"},
                    "description": {"type": "string", "maxLength": 4000,
                                 "description": "Service purpose and capabilities"},
                    "tags": {"type": "array", "items": {"type": "string"},
                                 "description": "Search tags"},
                    "transport": {"enum": ["stdio", "streamable-http", "http", "sse", "rest"],
                                 "description": "MCP transport; http normalizes to streamable-http"},
                    "config": {"type": "object",
                                 "description": "Transport config; auth.type=oauth, auth.auth_mode=pre_registration/prefer_cimd_fallback_dcr/cimd_only/dcr_only; pre_registration requires auth.client_id."},
                    "source": {"type": "string", "maxLength": 128,
                                 "description": "Configuration origin"},
                    "purpose": {"type": "string", "maxLength": 4000,
                                 "description": "Reason for proposing this service"},
                    "declared_capabilities": {"type": "array", "items": {"type": "string"},
                                 "description": "Expected MCP capabilities"},
                    "requested_permissions": {"type": "array", "items": {"type": "string"},
                                 "description": "Required filesystem/network/account permissions"},
                },
                "additionalProperties": False,
            },
            {
                "type": "object",
                "required": ["proposals"],
                "properties": {
                    "proposals": {
                        "type": "array", "minItems": 1, "maxItems": 100,
                        "description": "1-100 proposals; same fields as single submission",
                        "items": {"type": "object"},
                    }
                },
                "additionalProperties": False,
            },
            {
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {"const": "list",
                                  "description": "List proposal approval status"},
                    "q": {"type": "string", "maxLength": 200,
                                  "description": "Name/purpose/source keyword; empty=all"},
                    "status": {"enum": ["", "pending", "incomplete", "approved", "rejected"],
                                  "description": "Approval status filter; empty=all"},
                    "page": {"type": "integer", "minimum": 1, "default": 1,
                                  "description": "Page number (default 1)"},
                    "page_size": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20,
                                  "description": "1-200 (default 20)"},
                },
                "additionalProperties": False,
            },
        ],
        "examples": [{"name": "Example", "transport": "streamable-http", "config": {
            "url": "https://mcp.example/mcp", "auth": {"type": "oauth", "auth_mode": "cimd_only"},
        }}],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False,
                    "idempotentHint": False, "openWorldHint": False},
}


def discovery_tools(token):
    tools = list(DISCOVERY)
    if token and token.enable_resource_tools:
        tools.extend(RESOURCE_TOOLS)
    if token and token.enable_mcp_proposal:
        tools.append(PROPOSAL_TOOL)
    return tools




def owner(user, token, request=None):
    if user:
        grant = getattr(token, "oauth_grant_id", None)
        return user.id, (token.id + ":" + grant if grant else token.id) if token else ""
    client = request.headers.get("X-MCP-Manager-Client", "") if request else ""
    if client:
        return "anonymous", hashlib.sha256(client.encode()).hexdigest()
    session = request.headers.get("Mcp-Session-Id", "") if request else ""
    if session:
        return "anonymous", "session:" + session
    if request is not None:
        # One stateless request must keep its identity across asynchronous ACL checks.
        # Separate requests remain separate principals unless a client/session id binds them.
        identity = request.scope.setdefault("mmg_anonymous_identity", secrets.token_urlsafe(24))
        return "anonymous", identity
    return "anonymous", secrets.token_urlsafe(24)


def bridge_heartbeat_policy(runtime):
    # Keep renewal/configuration sync bounded, including for older Bridge clients.
    return {"heartbeat_seconds": runtime.bridge_heartbeat_seconds or 90,
            "heartbeat_detection_enabled": runtime.bridge_missed_heartbeats > 0,
            "missed_heartbeats": runtime.bridge_missed_heartbeats}


@router.post("/leases")
async def create_lease(request: Request):
    user, token, _ = await authenticate_token(request)
    client_secret = secrets.token_urlsafe(32) if user is None else None
    identity = owner(user, token, request) if user else (
        "anonymous", hashlib.sha256(client_secret.encode()).hexdigest())
    runtime = request.app.state.runtime
    lease = runtime.create_lease(*identity, kind="bridge")
    ttl = runtime.lease_timeout(lease)
    result = {"id": lease.id, **bridge_heartbeat_policy(runtime), "expires_in": ttl}
    if client_secret:
        result["client_secret"] = client_secret
    return result


@router.post("/leases/{lease_id}/heartbeat")
async def heartbeat(lease_id: str, request: Request):
    user, token, _ = await authenticate_token(request)
    request.app.state.runtime.heartbeat(lease_id, *owner(user, token, request))
    return {"ok": True, **bridge_heartbeat_policy(request.app.state.runtime)}


@router.delete("/leases/{lease_id}")
async def release(lease_id: str, request: Request):
    user, token, _ = await authenticate_token(request)
    runtime = request.app.state.runtime
    lease = runtime.leases.get(lease_id)
    if lease and (lease.user_id, lease.token_id) != owner(user, token, request):
        raise HTTPException(403, "Lease belongs to a different caller")
    gateway = request.app.state.gateway
    for bound in gateway.sessions.values():
        if (lease_id in {bound.get("explicit_lease"), bound.get("lease")}
                and bound["owner"] != owner(user, token, request)):
            raise HTTPException(403, "Lease belongs to a different caller")
    return await gateway.disconnect_lease(lease_id)


class Gateway:
    def __init__(self, app):
        self.app = app
        self.sessions = {}
        self.retention = {}
        self.discovery = Discovery(self)
        from .embedded_resources import EmbeddedResources
        self.embedded = EmbeddedResources()
        self.resource_notifications = ResourceNotifications()

    async def close_session(self, sid):
        self.embedded.release(("session", sid))
        bound = self.sessions.pop(sid, None)
        if bound:
            await self.app.state.runtime.release(bound["lease"])
        protocol = getattr(self.app.state, "protocol", None)
        if protocol:
            # Use the SDK public ASGI interface so its transport/task maps are
            # cleaned too; this is an internal revocation, not an authenticated call.
            transport = httpx.ASGITransport(app=protocol.session_manager.handle_request)
            async with httpx.AsyncClient(transport=transport, base_url=self.app.state.config.public_url) as client:
                response = await client.delete("/mcp", headers={"Mcp-Session-Id": sid})
                if response.status_code not in {200, 204, 404}:
                    response.raise_for_status()

    async def disconnect_lease(self, lease_id):
        """Release a permit and its session bindings; never replay failed cleanup."""
        runtime = self.app.state.runtime
        released = lease_id in runtime.leases
        sessions = [(sid, bound) for sid, bound in self.sessions.items()
                    if lease_id in {bound.get("lease"), bound.get("explicit_lease")}]
        targets = {lease_id} | {bound["lease"] for _, bound in sessions}
        affected = [i for i in runtime.instances.values() if i.refs & targets]
        # Revoke routing before the first await: a request must not recreate a lease
        # through the session being disconnected.
        self.embedded.release(("lease", lease_id))
        for sid, _ in sessions:
            self.embedded.release(("session", sid))
            self.sessions.pop(sid, None)
        for key, value in list(self.retention.items()):
            if value in targets:
                self.retention.pop(key, None)
        for target in targets:
            await runtime.release(target)
        cleanup_ok = True
        for sid, _ in sessions:
            try:
                await self.close_session(sid)
            except Exception:  # noqa: BLE001 - SDK cleanup failed after revocation; never retry or expose secrets
                cleanup_ok = False
        instances = []
        for instance in affected:
            outcome = ("stopped" if instance.closed.is_set() else
                       "shared" if instance.refs else
                       "draining" if instance.phase in {"draining", "stopping"} else "kept_alive")
            instances.append({
                "server_id": instance.spec.id, "generation": instance.generation,
                "outcome": outcome, "lease_count": len(instance.refs),
            })
        return {"ok": cleanup_ok, "released": released, "already_released": not released,
                "session_cleanup_ok": cleanup_ok, "instances": instances}

    async def revoke(self, *, token_id):
        for item in list(self.embedded.items.values()):
            kind, key = item["namespace"]
            lease = self.app.state.runtime.leases.get(key) if kind == "lease" else None
            if kind == "lease" and (lease is None or matches_token(lease.token_id, token_id)):
                self.embedded.release((kind, key))
        for sid, bound in list(self.sessions.items()):
            if matches_token(bound["owner"][1], token_id):
                await self.close_session(sid)
        for key, lease_id in list(self.retention.items()):
            if matches_token(key[1], token_id):
                self.retention.pop(key, None)
                await self.app.state.runtime.release(lease_id)

    async def reap(self):
        self.embedded.prune()
        for uri, item in list(self.embedded.items.items()):
            kind, key = item["namespace"]
            lease = self.app.state.runtime.leases.get(key) if kind == "lease" else None
            if kind == "lease" and (lease is None or self.app.state.runtime.lease_expired(lease)):
                self.embedded.release((kind, key))
        runtime = self.app.state.runtime
        sessions = list(self.sessions.items())
        retention = list(self.retention.items())
        identities = {bound["owner"] for _, bound in sessions} | {identity for identity, _ in retention}
        token_ids = {identity[1].partition(":")[0] for identity in identities if identity[0] != "anonymous"}
        valid = set()
        if token_ids:
            async with self.app.state.db.session() as session:
                rows = await session.execute(select(ApiToken, User).join(User, User.id == ApiToken.user_id)
                                             .where(ApiToken.id.in_(token_ids)))
                valid = {(user.id, token.id) for token, user in rows
                         if not user.disabled and not token.disabled and not expired(token.expires_at)}
                active = await active_keys(session, [key for _, key in identities])
                valid.update((user, key) for user, key in identities
                             if key in active and (user, key.partition(":")[0]) in valid)
        # Validate only the snapshot included in the query. A connection can
        # arrive while the database yields and must be checked on the next pass.
        for sid, bound in sessions:
            if (self.sessions.get(sid) is bound and bound["owner"][0] != "anonymous"
                    and bound["owner"] not in valid):
                await self.close_session(sid)
        for identity, lease_id in retention:
            if (self.retention.get(identity) == lease_id and identity[0] != "anonymous"
                    and identity not in valid):
                self.retention.pop(identity, None)
                await runtime.release(lease_id)
        for sid, bound in list(self.sessions.items()):
            lease_id = bound.get("explicit_lease") or bound["lease"]
            lease = runtime.leases.get(lease_id)
            if (self.sessions.get(sid) is bound
                    and (lease is None or runtime.lease_expired(lease))):
                await self.disconnect_lease(lease_id)
        for key, lease_id in list(self.retention.items()):
            lease = runtime.leases.get(lease_id)
            if lease and runtime.lease_expired(lease):
                await runtime.release(lease_id, if_expired=True)
            if lease_id not in runtime.leases and self.retention.get(key) == lease_id:
                self.retention.pop(key, None)

    async def principal(self, request, *, target_id=None):
        return await authenticate_token(request, target_id=target_id)

    async def search_scope(self, request, user, token, rows, *, scopes=None, indexed=None):
        catalog = self.app.state.catalog
        user_id = user.id if user else None
        indexed_scopes = scopes if scopes is not None else await catalog.index_scopes(rows, user_id)
        indexed = indexed if indexed is not None else await catalog.index.get_summaries(indexed_scopes.values())
        signatures = []
        for row in rows:
            cache = indexed.get(row.id)
            if cache is None:
                cache = catalog.cached_view(row, user_id)
            stamp = cache.get("cache_at")
            if hasattr(stamp, "isoformat"):
                stamp = stamp.isoformat()
            signatures.append((row.id, row.revision, row.mode, cache.get("cache_status"), stamp,
                cache.get("cache_generation"), indexed_scopes[row.id].credential_generation,
                cache.get("generation"), cache.get("control_epoch")))
        return (
            owner(user, token, request), getattr(user, "auth_version", None), getattr(user, "role", None),
            getattr(token, "enable_resource_tools", None), getattr(token, "enable_mcp_proposal", None),
            getattr(token, "discovery_mode", None), tuple(sorted(signatures)),
        )

    @staticmethod
    def fast_search_scope(request, user, token, allowed, version):
        allowed_hash = hashlib.sha256(json.dumps(
            sorted(allowed) if allowed is not None else "*", separators=(",", ":")).encode()).hexdigest()
        return (
            "directory-v1", owner(user, token, request), getattr(user, "auth_version", None),
            getattr(user, "role", None), getattr(token, "enable_resource_tools", None),
            getattr(token, "enable_mcp_proposal", None), getattr(token, "discovery_mode", None),
            allowed_hash, version,
        )

    async def revalidate_search_scope(self, request, expected_scope):
        try:
            user, token, allowed = await self.principal(request)
        except HTTPException:
            raise GatewayError("permission_revoked", "Gateway authorization changed during search") from None
        if expected_scope[0] == "directory-v1":
            version = await self.app.state.catalog.directory_version()
            if self.fast_search_scope(request, user, token, allowed, version) != expected_scope:
                raise GatewayError("permission_revoked", "MCP permission or catalog changed during search")
            return
        rows = [row for row in await self.app.state.catalog.rows(ids=allowed, metadata_only=True)
                if row.mode != "disabled"]
        if await self.search_scope(request, user, token, rows) != expected_scope:
            raise GatewayError("permission_revoked", "MCP permission or catalog changed during search")

    async def directory(self, request):
        user, token, allowed = await self.principal(request)
        cat = self.app.state.catalog
        rows = await cat.rows(ids=allowed)
        entries = []
        user_id = user.id if user else None

        async def authorize(server_id):
            current_user, current_token, current_allowed = await self.principal(request)
            if owner(current_user, current_token, request) != owner(user, token, request):
                raise GatewayError("permission_revoked", "Gateway identity changed")
            if server_id not in current_allowed:
                raise GatewayError("permission_revoked", "MCP access revoked")

        for row in rows:
            await authorize(row.id)
            for tool in cat.cached_view(row, user_id)["tools"]:
                entries.append((row, tool, dict(tool, name=alias(row.slug, tool["name"]))))
        return user, token, rows, entries

    def lease(self, request, user, token):
        runtime = self.app.state.runtime
        identity = owner(user, token, request)
        explicit = request.headers.get("X-MCP-Manager-Lease")
        if explicit:
            return runtime.check_lease(explicit, *identity)
        session = request.headers.get("Mcp-Session-Id")
        if session:
            bound = self.sessions.get(session)
            if not bound or bound["owner"] != identity:
                raise HTTPException(403, "MCP session belongs to another principal")
            lease = runtime.leases.get(bound["lease"])
            if lease:
                return lease
            lease = runtime.create_lease(*identity, kind="retention")
            bound["lease"] = lease.id
            return lease
        key = identity
        lease = runtime.leases.get(self.retention.get(key, ""))
        if not lease:
            lease = runtime.create_lease(*identity, kind="retention")
            self.retention[key] = lease.id
        return lease

    def resource_session(self, request, user, token):
        identity = owner(user, token, request)
        runtime = self.app.state.runtime
        sid = request.headers.get("Mcp-Session-Id")
        if sid:
            bound = self.sessions.get(sid)
            if not bound or bound["owner"] != identity:
                raise GatewayError("session_expired", "Resource session is no longer available")
            lease = runtime.leases.get(bound.get("explicit_lease") or bound["lease"])
            if lease is None or runtime.lease_expired(lease):
                raise GatewayError("session_expired", "Resource session has expired")
            return ("session", sid)
        explicit = request.headers.get("X-MCP-Manager-Lease")
        if explicit:
            runtime.check_lease(explicit, *identity)
            return ("lease", explicit)
        # Stateless authenticated requests already share this runtime lease.
        # Reuse its verified scope instead of silently dropping returned resources.
        if user is None and not request.headers.get("X-MCP-Manager-Client"):
            return None
        implicit = self.retention.get(identity)
        if implicit:
            runtime.check_lease(implicit, *identity)
            return ("lease", implicit)
        return None

    async def embedded_injection_enabled(self):
        from ..database import get_setting
        enabled = await get_setting(self.app.state.db, "embedded_resource.inject", False) is True
        if not enabled and self.embedded.items:
            self.embedded.clear()
        return enabled

    async def temporary_summaries(self, request, user, token, rows):
        if not await self.embedded_injection_enabled():
            return []
        namespace = self.resource_session(request, user, token)
        user_id = user.id if user else None
        scopes = await self.app.state.catalog.index_scopes(rows, user_id)
        return self.embedded.summaries(namespace, scopes)

    async def capture_embedded(self, request, user, token, row, result, *, scope=None, authorize=None):
        epoch = self.embedded.epoch
        value = types.CallToolResult.model_validate(result)
        if not await self.embedded_injection_enabled():
            return value
        if not any(isinstance(block, types.EmbeddedResource) for block in value.content):
            return value
        if scope is None:
            scope = await self.app.state.catalog.index_scope(row, user.id if user else None)
        if authorize:
            await authorize()
        if not await self.embedded_injection_enabled() or self.embedded.epoch != epoch:
            return value
        namespace = self.resource_session(request, user, token)
        if namespace is None:
            value.content.append(types.TextContent(type="text", text=(
                "Embedded resource was not cached: no stable session or lease is available. "
                "Use an authenticated client or an explicit MCP Manager lease."
            )))
            return value
        uris, skipped = self.embedded.capture(namespace, scope, value)
        hints = [
            "Temporary embedded resource: " + uri
            + '. Read using resources/read or gateway_read_resource({"uri": "' + uri + '"}) in this session.'
            for uri in uris
        ]
        if skipped:
            hints.append("Some embedded resources exceed the temporary cache limit; original response blocks are retained.")
        if hints:
            value.content.append(types.TextContent(type="text", text="\n".join(hints)))
        return value

    async def list_tools(self, ctx, params):
        _, token, _ = await self.principal(ctx.request)
        if token and token.discovery_mode == "discovery":
            return types.ListToolsResult(tools=[types.Tool.model_validate(x) for x in discovery_tools(token)])
        return await self.native_page(ctx, params, kind="tools")

    async def oauth_descriptors(self, ctx, call_next):
        # Apply extensions after protocol-version conversion. The SDK's typed
        # Tool model intentionally drops unrecognized fields at the top level.
        result = await call_next(ctx)
        if (ctx.method == "tools/list" and ctx.request is not None
                and ctx.request.url.path.rstrip("/") == OAUTH_MCP_PATH
                and await challenge(self.app.state)):
            fields = {"securitySchemes": [{"type": "oauth2", "scopes": ["mcp"]}]}
            return result | {"tools": [
                tool | fields | {"_meta": (tool.get("_meta") or {}) | fields}
                for tool in result.get("tools", [])
            ]}
        return result

    async def call_tool(self, ctx, params):
        try:
            return await self._call_tool(ctx, params)
        except Exception as exc:
            from jsonschema import ValidationError
            if not isinstance(exc, (GatewayError, ValueError, HTTPException, ValidationError)):
                raise
            message = exc.message if isinstance(exc, ValidationError) else str(getattr(exc, "detail", exc))
            error = {"code": getattr(exc, "code", "invalid_request"), "message": message}
            if (isinstance(exc, HTTPException) and exc.status_code == 401
                    and ctx.request is not None
                    and ctx.request.url.path.rstrip("/") == OAUTH_MCP_PATH):
                header = await challenge(self.app.state)
                if header:
                    hint = header + ', error="invalid_token", error_description="Sign in to MCP Manager"'
                    return types.CallToolResult(isError=True, _meta={"mcp/www_authenticate": [hint]},
                                                content=[types.TextContent(type="text", text="Login required")])
            if hasattr(exc, "details"):
                return result_json({"error": error | exc.details}, error=True)
            return types.CallToolResult(isError=True,
                content=[types.TextContent(type="text", text=message)], structuredContent={"error": error})

    async def _call_tool(self, ctx, params):
        request = ctx.request
        user, token, _ = await self.principal(request)
        name, arguments = params.name, params.arguments or {}
        discovery = token and token.discovery_mode == "discovery"
        if discovery and name == "gateway_mcp_proposals":
            if not token.enable_mcp_proposal or not user or user.role != "admin":
                raise GatewayError("forbidden", "This administrator token cannot access MCP proposals")
            if isinstance(arguments, dict) and arguments.get("action") == "list":
                result = await list_proposals(
                    self.app, user,
                    q=str(arguments.get("q", "")),
                    status=str(arguments.get("status", "")),
                    page=int(arguments.get("page", 1)),
                    page_size=int(arguments.get("page_size", 20)),
                )
            else:
                result = await submit_proposals(self.app, user, token, arguments)
            try:
                fresh_user, fresh_token, _allowed = await self.principal(request)
            except HTTPException:
                raise GatewayError("permission_revoked", "Gateway authorization changed during proposal operation") from None
            if (owner(fresh_user, fresh_token, request) != owner(user, token, request)
                    or not fresh_user or fresh_user.role != "admin"
                    or not fresh_token or not fresh_token.enable_mcp_proposal):
                raise GatewayError("permission_revoked", "MCP proposal permission changed")
            return result_json(result)
        if discovery and name in {"gateway_search_mcps", "gateway_search_tools"}:
            return await self.discovery.search(name, arguments, request)
        if not discovery or name == "gateway_call":
            if discovery:
                arguments = validate_meta("gateway_call", arguments)
                name, arguments = arguments["name"], arguments["arguments"]
            return await self.execute_exact(request, user, token, name, arguments, discovery=discovery)
        if discovery and token.enable_resource_tools and name == "gateway_search_resources":
            from .resource_discovery import resource_page
            return await resource_page(self, request, arguments)
        if discovery and token.enable_resource_tools and name == "gateway_read_resource":
            try:
                Draft202012Validator(RESOURCE_TOOLS[1]["inputSchema"]).validate(arguments)
            except ValidationError as exc:
                raise validation_error(exc, name="gateway_read_resource") from None
            rows = await self.app.state.catalog.rows(ids=(await self.principal(request))[2], metadata_only=True)
            return await self.read_resource_tool(
                request, user, token, rows, arguments["uri"], arguments.get("arguments", {})
            )
        if discovery and name in {"gateway_search", "gateway_inspect"}:
            query = arguments.get("query", "") if name == "gateway_search" else arguments.get("name", "")
            options = {"tool": query, "limit": arguments.get("limit", 50) if name == "gateway_search" else 1}
            if name == "gateway_search":
                options["names_only"] = True
            else:
                options["include_output_schema"] = True
            if arguments.get("cursor"):
                options["cursor"] = arguments["cursor"]
            result = await self.discovery.search("gateway_search_tools", options, request)
            body = result.structured_content
            if name == "gateway_inspect":
                exact = next((tool for tool in body["tools"] if tool["gateway_name"] == query), None)
                if exact is None:
                    raise ValueError("Tool not found in authorized catalog")
                return result_json(dict(exact, name=query))
            matches = [
                {"name": tool["gateway_name"], "description": tool.get("description", ""),
                 "mcp": next((row["name"] for row in body["mcps"]
                              if alias(row["slug"], tool["name"]) == tool["gateway_name"]), "")}
                for tool in body["tools"]
            ]
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(matches, ensure_ascii=False))],
                structuredContent={"items": matches, "total": body["total"],
                                   "next_cursor": body.get("next_cursor")},
            )
        user, token, rows, entries = await self.directory(request)
        if discovery and name in {"gateway_search_mcps", "gateway_search_tools"}:
            return await self.discovery.search(name, arguments, request)
        if discovery:
            if name != "gateway_call":
                raise ValueError("Use gateway_call in discovery mode")
            arguments = validate_meta("gateway_call", arguments)
            name, arguments = arguments["name"], arguments["arguments"]
        entry = next((e for e in entries if e[2]["name"] == name), None)
        if not entry:
            raise ValueError("Tool not found in authorized cache; ask an administrator to refresh")
        row, tool, _ = entry

        async def authorize():
            _fresh_user, _fresh_token, allowed = await self.principal(request)
            fresh = await self.app.state.catalog.get(row.id)
            if row.id not in allowed or fresh.revision != row.revision:
                raise GatewayError("permission_revoked", "MCP permission or configuration changed")

        try:
            result = await self.app.state.catalog.call(row, self.lease(request, user, token), tool["name"],
                                                       arguments, user=user, token=token, authorize=authorize)
        except ValidationError as exc:
            if discovery:
                raise validation_error(exc, name=name) from None
            raise
        return types.CallToolResult.model_validate(result)

    async def legacy_resource_page(self, request, user, token, rows, arguments):
        expected_scope = await self.search_scope(request, user, token, rows)
        authorize_search = lambda: self.revalidate_search_scope(request, expected_scope)
        await authorize_search()
        mcp_query = str(arguments.get("mcp", ""))
        keyword = str(arguments.get("keyword", "")).strip()
        from .resource_discovery import guide_results, matches, public_summary, wants_skill_entries
        separate_skills = wants_skill_entries(arguments)

        def cached(row):
            data = self.app.state.catalog.cached_view(row, user.id if user else None)
            return skills.visible_legacy_catalog(data, separate_skills=separate_skills)

        items = resource_index(rows, cached, mcp=mcp_query)
        if separate_skills:
            for row in rows:
                if not mcp_query or mcp_query == "*" or mcp_query.casefold() in (
                        row.id + " " + row.slug + " " + row.name).casefold():
                    source = cached(row)
                    items.extend(public_summary(row, "skill", skills.summary(entry)) for entry in source["skills"])
                    items.extend(public_summary(row, "skill", entry) for entry in source["resource_only_skills"])
        filter_arguments = {**arguments, "keyword": ""}
        items = [item for item in items if matches(item, filter_arguments)]
        search = {"mode": "keyword", "semantic_status": "disabled"}
        if keyword and arguments.get("match", "fuzzy") == "fuzzy":
            literal = [item for item in items if matches(item, arguments)]
            literal_keys = {
                json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
                for item in literal
            }
            documents = []
            keyed = {}
            providers = {row.id: row for row in rows}
            for item in items:
                document_id = hashlib.sha256(
                    json.dumps([item.get("mcp", {}).get("id"), item.get("kind"),
                                item.get("uri") or item.get("uriTemplate") or item.get("name")],
                               ensure_ascii=False).encode()
                ).hexdigest()
                keyed[document_id] = item
                from .discovery import resource_search_document
                provider = providers[item["mcp"]["id"]]
                kind = {"resource": "resources", "template": "templates", "prompt": "prompts", "skill": "skills"}[item["kind"]]
                exact = item["name"] if kind == "prompts" else item.get("uri", item.get("uriTemplate", ""))
                exact = exact.removeprefix("mcp-manager://" + provider.id + "/")
                documents.append({"id": document_id, "text": json.dumps(resource_search_document(item), ensure_ascii=False),
                                  "cache_ref": [provider.id, provider.revision],
                                  "cache_capability": [provider.id, catalog_owner(provider.isolation, user.id if user else None),
                                                       kind, hashlib.sha256(exact.encode()).hexdigest()]})
            from ..search.embedding_config import load_embedding_config
            config = await load_embedding_config(self.app.state)
            scope = hashlib.sha256(
                json.dumps([user.id if user else "anonymous", owner(user, token, request)[1] if token else "", "resources"]).encode()
            ).hexdigest()
            await authorize_search()
            scores, search = await self.app.state.embeddings.scores(
                scope, documents, keyword, config, authorize=authorize_search
            )
            items = [
                item for document_id, item in keyed.items()
                if document_id in scores
                or json.dumps(item, sort_keys=True, ensure_ascii=False, default=str) in literal_keys
            ]
            for document_id, item in keyed.items():
                if document_id in scores and item in items:
                    item["semantic_score"] = scores[document_id]
        if keyword and arguments.get("match", "fuzzy") != "fuzzy":
            items = [item for item in items if matches(item, arguments)]
        await authorize_search()
        selected = [row for row in rows if not mcp_query or mcp_query == "*" or
                    mcp_query.casefold() in (row.id + " " + row.slug + " " + row.name).casefold()]
        temporary = await self.temporary_summaries(request, user, token, selected)
        providers = {row.id: row for row in selected}
        snapshots = [item for server, value in temporary
                     if matches(item := public_summary(providers[server], "resource", value), arguments)]
        await authorize_search()
        from ..paging import bounded_mcp_page
        from ..search.tool_index import fingerprint
        guides = guide_results(self, arguments)
        items = snapshots + guides + items
        # Cursor is not itself part of the query binding.
        version = fingerprint([expected_scope, temporary, {k: v for k, v in arguments.items() if k != "cursor"}, "legacy-resources-v5", guides])
        def envelope(page):
            return result_json(page | {"count": page["returned"], "search": search})
        page = await asyncio.to_thread(bounded_mcp_page, items, envelope=envelope,
            cursor=arguments.get("cursor"), limit=arguments.get("limit", 20), version=version,
            signing_key=self.app.state.config.jwt_secret)
        await authorize_search()
        if await self.temporary_summaries(request, user, token, selected) != temporary:
            raise GatewayError("catalog_changed", "Temporary resource catalog changed during search")
        return await asyncio.to_thread(envelope, page)


    async def resolve_authorized_tool(self, request, gateway_name):
        """Return the exact persisted reference; never build an unrelated tool contract."""
        user, _token, allowed = await self.principal(request)
        return await self.app.state.catalog.index.resolve_gateway_name(
            gateway_name, allowed, owner=user.id if user else "anonymous"
        )

    async def execute_exact(self, request, user, token, name, arguments, *, discovery=False):
        from ..catalog.catalog_operations import operation

        async with operation(self.app.state.catalog, kind="call") as health:
            return await self._execute_exact(request, user, token, name, arguments,
                                             discovery=discovery, health=health)

    async def _execute_exact(self, request, user, token, name, arguments, *, discovery=False, health):
        catalog = self.app.state.catalog
        identity = owner(user, token, request)

        async def authorize_scope(target, scope=None):
            try:
                fresh_user, fresh_token, allowed = await self.principal(request, target_id=target.id)
            except HTTPException:
                raise GatewayError("permission_revoked", "Gateway authorization changed") from None
            fresh = await catalog.get(target.id, metadata_only=True)
            if (owner(fresh_user, fresh_token, request) != identity or target.id not in allowed
                    or fresh.revision != target.revision):
                raise GatewayError("permission_revoked", "MCP permission or configuration changed")
            if scope is not None and await catalog.index_scope(
                    fresh, fresh_user.id if fresh_user else None) != scope:
                raise GatewayError("credential_changed", "MCP credentials changed during exact call")

        ref = await self.resolve_authorized_tool(request, name)
        expected_scope = None
        if ref:
            expected_scope = await catalog.index.get_generation_scope(ref.generation)
            row = await catalog.get(expected_scope.server_id)
            await health.bind(row, user.id if user else None)
            original_name = ref.original_name
            if row.auth_type == "oauth":
                # Renew before freezing the execution scope, never after dispatch.
                _spec, prepared_scope = await catalog.prepare_scope(
                    row, user.id if user else None, authorize=lambda: authorize_scope(row),
                )
                if prepared_scope != expected_scope:
                    expected_scope = prepared_scope
                    await catalog.ensure_ready(
                        row, user.id if user else None,
                        authorize=lambda: authorize_scope(row),
                    )
                    fresh_ref = await self.resolve_authorized_tool(request, name)
                    if fresh_ref is None:
                        raise GatewayError("tool_not_found", "Tool is absent from the refreshed MCP directory")
                    expected_scope = await catalog.index.get_generation_scope(fresh_ref.generation)
                    original_name = fresh_ref.original_name
        else:
            # Compatibility only: old aliases select candidate service metadata, never all schemas.
            _fresh_user, _fresh_token, allowed = await self.principal(request)
            candidates = [row for row in await catalog.rows(ids=allowed, metadata_only=True)
                          if name.startswith((row.id + "__", (row.slug + "__")[:47]))]
            row, original_name = None, None
            for candidate in candidates:
                if candidate.mode != "disabled" and candidate.auth_type == "oauth":
                    await health.bind(await catalog.get(candidate.id), user.id if user else None)
                    _spec, scope = await catalog.prepare_scope(
                        await catalog.get(candidate.id), user.id if user else None,
                        authorize=lambda candidate=candidate: authorize_scope(candidate),
                    )
                else:
                    scope = await catalog.index_scope(candidate, user.id if user else None)
                summary = (await catalog.index.get_summaries([scope])).get(candidate.id)
                if candidate.mode == "disabled":
                    continue
                if (summary and summary["cache_status"] != "ready") or (
                    not summary and catalog.cached_view(candidate, user.id if user else None)["cache_status"] != "ready"
                ):
                    async def authorize_recovery(candidate=candidate):
                        # Read-only discovery validates its own fresh credential scope.
                        await authorize_scope(candidate)

                    await authorize_recovery()
                    await catalog.ensure_ready(
                        await catalog.get(candidate.id), user.id if user else None, authorize=authorize_recovery,
                    )
                    recovered = await self.resolve_authorized_tool(request, name)
                    if recovered:
                        expected_scope = await catalog.index.get_generation_scope(recovered.generation)
                        row = await catalog.get(expected_scope.server_id)
                        original_name = recovered.original_name
                        break
                if await catalog.index.has_scope(scope):
                    continue
                for tool in catalog.cached_view(candidate, user.id if user else None)["tools"]:
                    if name in {alias(candidate.slug, tool["name"]), candidate.id + "__" + tool["name"]}:
                        if row is not None:
                            raise GatewayError("catalog_route_conflict", "Gateway name has multiple authorized routes")
                        row, original_name = candidate, tool["name"]
            if row is None:
                raise GatewayError("tool_not_found", "Tool not found in authorized cache; ask an administrator to refresh")
            row = await catalog.get(row.id)
        await health.bind(row, user.id if user else None)

        async def authorize():
            await authorize_scope(row, expected_scope or call_scope)

        call_scope = await catalog.index_scope(row, user.id if user else None)

        async def process_response(raw_result):
            await authorize()
            original_count = len(raw_result.get("content", []))
            response = await self.capture_embedded(
                request, user, token, row, raw_result, scope=call_scope, authorize=authorize,
            )
            added_content = [block.model_dump(mode="json", by_alias=True, exclude_none=True)
                             for block in response.content[original_count:]]
            return response, added_content

        await authorize()
        try:
            result = await catalog.call(
                row, self.lease(request, user, token), original_name, arguments,
                user=user, token=token, authorize=authorize, response_processor=process_response,
                source="gateway" if discovery else "native", report_input_schema=discovery,
            )
        except ToolInputValidationError as exc:
            await authorize()
            raise validation_error(exc.error, name=name, input_schema=exc.input_schema) from None
        except ValidationError as exc:
            if discovery:
                raise validation_error(exc, name=name) from None
            raise
        return result

    def skills_enabled(self):
        return self.app.state.protocol.publish_skills is True

    def guide_enabled(self):
        return self.app.state.protocol.publish_mmg_guide is True

    async def list_skills(self, ctx, params):
        guide = self.guide_enabled()
        if self.skills_enabled():
            result = await self.native_page(ctx, params, kind="skills")
            if self.skills_enabled() and guide == self.guide_enabled():
                return result
        else:
            await self.principal(ctx.request)
        items = [skills.guide_catalog().skills[skills.GUIDE_URI]] if self.guide_enabled() else []
        return ListSkillsResult(skills=items, ttl_ms=0, cache_scope="private")

    def read_access(self, request, user, token, row):
        """Revalidate the selected grant and target, independent of unrelated catalog updates."""
        def signature(actor, key):
            return (owner(actor, key, request), getattr(actor, "auth_version", None), getattr(actor, "role", None),
                    getattr(key, "enable_resource_tools", None), getattr(key, "discovery_mode", None))

        expected = signature(user, token)

        async def authorize():
            try:
                actor, key, allowed = await self.principal(request, target_id=row.id)
                fresh = await self.app.state.catalog.get(row.id, metadata_only=True)
            except HTTPException:
                raise GatewayError("permission_revoked", "Resource access revoked") from None
            if (signature(actor, key) != expected or row.id not in allowed
                    or fresh.mode == "disabled" or fresh.revision != row.revision):
                raise GatewayError("permission_revoked", "Resource access or service configuration changed")

        return authorize

    async def _skill(self, request, user, token, rows, uri, *, log, health, read=False):
        if uri == skills.GUIDE_URI and self.guide_enabled():
            log.target(skills.GUIDE_PROVIDER, name="mmg")
            return skills.read_guide() if read else skills.guide_entry()
        server_id, original, path = skills.resolve_uri(uri)
        if not read and path != "SKILL.md":
            raise GatewayError("invalid_arguments", "Expected a SKILL.md URI")
        candidate = next((r for r in rows if r.id == server_id and r.mode != "disabled"), None)
        if not candidate or (not read and not self.skills_enabled()):
            raise GatewayError("invalid_arguments", "Unknown skill")
        log.target(candidate, name=original.rsplit("/", 2)[-2])
        log.upstream(original.removesuffix("SKILL.md") + path)
        catalog = self.app.state.catalog
        user_id = user.id if user else None
        scope = await catalog.index_scope(candidate, user_id)
        generation = await catalog.index.current_generation(scope)
        entry = await catalog.index.get_definition(scope, kind="skills", name=original)
        if entry is None and not await catalog.index.has_scope(scope):
            entry = next((s for s in catalog.cached_view(candidate, user_id)["skills"] if s["uri"] == original), None)
        access = self.read_access(request, user, token, candidate)

        async def authorize():
            await access()
            if not read and not self.skills_enabled():
                raise GatewayError("permission_revoked", "Skill publication disabled")
            if await catalog.index_scope(candidate, user_id) != scope:
                raise GatewayError("credential_changed", "Skill credentials changed during read")
            if await catalog.index.current_generation(scope) != generation:
                raise GatewayError("permission_revoked", "Skill publication changed during read")
            if not generation and entry is not None and entry not in catalog.cached_view(candidate, user_id)["skills"]:
                raise GatewayError("permission_revoked", "Skill manifest changed during read")

        if entry is not None and not read:
            await authorize()
            return skills.project(server_id, entry)
        if entry is None:
            # Only an explicit validated URI can request a missing manifest.
            summary = await catalog.index.get_summary(scope)
            if summary.get("skills_declared") is not True or any(
                item.get("capability") == "skills" for item in summary.get("capability_errors") or []
            ):
                raise GatewayError("invalid_arguments", "Unknown skill")
        row = await catalog.get(server_id)
        if row.revision != candidate.revision:
            raise GatewayError("permission_revoked", "Skill service changed")
        await health.bind(row, user_id)
        spec, scope = await catalog.prepare_read(row, user_id, scope, generation, access)
        await authorize()
        lease = self.lease(request, user, token)
        if entry is None:
            entry = await catalog.runtime.perform(spec, lease.id, "get_skill", original, authorize=authorize)
            await authorize()
            if entry.get("uri") != original:
                raise GatewayError("invalid_arguments", "Unknown skill")
            if not read:
                return skills.project(server_id, entry)
        result, mapped = await skills.read_file(catalog, row, spec, lease.id, entry, path, authorize)
        info = {"uri": mapped["uri"], "verified": mapped["resources"] != "dynamic"}
        if path == "SKILL.md":
            info["resources"] = mapped["resources"]
        return row, dict(result, skill=info)

    async def get_skill(self, ctx, params):
        user, token, allowed = await self.principal(ctx.request)
        rows = await self.app.state.catalog.rows(ids=allowed, metadata_only=True)
        try:
            from ..catalog.catalog_operations import operation

            state = self.app.state
            async with (
                state.logs.resource_call(user, token, source="native", method="skills/get",
                                          kind="skill", uri=params.uri) as log,
                operation(state.catalog, kind="call") as health,
            ):
                entry = await self._skill(ctx.request, user, token, rows, params.uri, health=health, log=log)
                result = GetSkillResult(skill=Skill.model_validate(entry), cache_scope="private", ttl_ms=0)
                log.event["response_summary"] = {"manifest": True, "dynamic": entry["resources"] == "dynamic"}
                return result
        except (GatewayError, ValueError, HTTPException):
            raise MCPError(code=-32602, message="Unknown or unavailable skill") from None

    async def resource_value(self, request, user, token, rows, uri, arguments=None, *, source="gateway"):
        from ..catalog.catalog_operations import operation

        state = self.app.state
        skill = uri.startswith("skill://")
        method = "resources/read" if source == "native" else "gateway_read_resource"
        async with (
            state.logs.resource_call(user, token, source=source, method=method,
                                      kind="skill" if skill else "resource", uri=uri) as log,
            operation(state.catalog, kind="call") as health,
        ):
            if skill:
                if arguments:
                    raise GatewayError("invalid_arguments", "Skill files do not take prompt arguments")
                row, value = await self._skill(request, user, token, rows, uri, read=True, log=log, health=health)
            else:
                row, value = await self._resource_value(request, user, token, rows, uri, arguments,
                                                        health=health, log=log)
            log.response(value)
            if source == "native":
                value.pop("skill", None)
                return row, types.ReadResourceResult.model_validate(value)
            return row, value

    async def _resource_value(self, request, user, token, rows, uri, arguments=None, *, health, log):
        candidate = next((r for r in rows if uri.startswith("mcp-manager://" + r.id + "/")), None)
        if not candidate:
            raise ValueError("Resource not authorized")
        catalog = self.app.state.catalog
        # Metadata listings deliberately defer encrypted config. Load only the
        # selected target before materializing credentials for its downstream.
        row = await catalog.get(candidate.id)
        if row.revision != candidate.revision:
            raise GatewayError("permission_revoked", "MCP configuration changed")
        await self.ensure(request, row)
        await health.bind(row, user.id if user else None)
        prefix = "mcp-manager://" + row.id + "/"
        original = uri[len(prefix):]
        log.target(row)
        if original.startswith("_embedded/"):
            log.target(row, kind="embedded", name=original)
            health.discard = True
            if not await self.embedded_injection_enabled():
                raise GatewayError("resource_not_found", "Temporary resource injection is disabled")
            if arguments:
                raise GatewayError("invalid_arguments", "arguments are supported only for prompt URIs")
            scope = await catalog.index_scope(row, user.id if user else None)
            namespace = self.resource_session(request, user, token)
            value = self.embedded.read(namespace, scope, uri)
            if value is None or row.mode == "disabled":
                raise GatewayError("resource_not_found", "Temporary resource expired or is not authorized in this session")
            await self.ensure(request, row)
            if (await catalog.index_scope(row, user.id if user else None) != scope
                    or self.resource_session(request, user, token) != namespace):
                raise GatewayError("credential_changed", "Temporary resource scope changed during read")
            if not await self.embedded_injection_enabled():
                raise GatewayError("resource_not_found", "Temporary resource injection is disabled")
            return row, value
        log.upstream(original)
        prompt_prefix = "prompt://" + row.slug + "/"
        if original.startswith(prompt_prefix):
            from ..protocol.prompt_resources import prompt_uri

            scope = await catalog.index_scope(row, user.id if user else None)
            indexed = await catalog.index.has_scope(scope)
            resource = await catalog.index.has_capability(scope, kind="resources", name=original) if indexed else next(
                (item for item in catalog.cached_view(row, user.id if user else None)["resources"]
                 if item["uri"] == original), None
            )
            if not resource:
                name = unquote(original[len(prompt_prefix):])
                log.target(row, kind="prompt", name=name)
                definition = await catalog.index.has_capability(scope, kind="prompts", name=name) if indexed else next(
                    (item for item in catalog.cached_view(row, user.id if user else None)["prompts"]
                     if item["name"] == name), None
                )
                if original != prompt_uri(row, name) or not definition:
                    raise GatewayError("prompt_not_found", "Prompt not found in authorized catalog")
                prompt = await self._get_prompt(
                    SimpleNamespace(request=request),
                    SimpleNamespace(name=alias(row.slug, name), arguments=arguments or {}),
                    health=health, log=log, user=user, token=token, target_id=row.id,
                )
                value = prompt.model_dump(mode="json", by_alias=True, exclude_none=True)
                text = await asyncio.to_thread(json.dumps, value, ensure_ascii=False)
                return row, dict(value, contents=[{"uri": uri, "mimeType": "application/json", "text": text}])
        if arguments:
            raise GatewayError("invalid_arguments", "arguments are supported only for prompt URIs")

        from .resource_discovery import describe_read

        await describe_read(log, catalog, row, user.id if user else None, health.scope, original)
        access = self.read_access(request, user, token, row)
        user_id = user.id if user else None
        spec, prepared = await catalog.prepare_scope(row, user_id, authorize=access)

        async def authorize_resource():
            await access()
            if await catalog.index_scope(row, user_id) != prepared:
                raise GatewayError("credential_changed", "Resource credentials changed during read")

        result = await self.app.state.runtime.perform(
            spec,
            self.lease(request, user, token).id, "read_resource", original,
            authorize=authorize_resource,
        )
        await authorize_resource()
        result = dict(result, contents=[
            dict(content, uri=prefix + content["uri"])
            for content in result.get("contents", [])
        ])
        return row, result

    async def read_resource_tool(self, request, user, token, rows, uri, arguments=None):
        row, result = await self.resource_value(request, user, token, rows, uri, arguments)
        return result_json({
            "mcp": {"id": row.id, "name": row.name, "slug": row.slug},
            **result,
        })

    async def native_resources_exposed(self):
        from ..database import get_setting

        return await get_setting(self.app.state.db, "exposeNativeResources", True) is True

    async def native_page(self, ctx, params, *, kind):
        from ..search.tool_index import fingerprint

        user, token, allowed = await self.principal(ctx.request)
        factories = {
            "tools": (types.ListToolsResult, "tools", types.Tool),
            "skills": (ListSkillsResult, "skills", Skill),
            "resources": (types.ListResourcesResult, "resources", types.Resource),
            "templates": (types.ListResourceTemplatesResult, "resourceTemplates", types.ResourceTemplate),
            "prompts": (types.ListPromptsResult, "prompts", types.Prompt),
        }
        result_type, field, entry_type = factories[kind]
        resource_listing = kind in {"resources", "templates", "prompts"}

        def hidden_page():
            items = [skills.guide_resource()] if kind == "resources" and self.guide_enabled() else []
            return result_type.model_validate({field: items, "ttlMs": 0, "cacheScope": "private"})

        if resource_listing and not await self.native_resources_exposed():
            return hidden_page()
        catalog = self.app.state.catalog
        rows = [row for row in await catalog.rows(ids=allowed, metadata_only=True) if row.mode != "disabled"]
        expected = await self.search_scope(ctx.request, user, token, rows)
        scopes = await catalog.index_scopes(rows, user.id if user else None)
        indexed = await catalog.index.get_summaries(scopes.values())
        temporary = await self.temporary_summaries(ctx.request, user, token, rows) if kind == "resources" else []
        guide = (skills.guide_catalog().skills[skills.GUIDE_URI]
                 if kind in {"skills", "resources"} and self.guide_enabled() else None)
        version = fingerprint([expected, "native", kind, temporary, guide.resources[0].digest if guide else None])
        cursor = getattr(params, "cursor", None)
        offset = decode_cursor(cursor, version, catalog.config.jwt_secret)
        # Session snapshots precede the built-in guide, then the upstream directory.
        leading = [(None, types.Resource.model_validate(value)) for _, value in temporary[offset:offset + 50]]
        if guide is not None and offset <= len(temporary) < offset + 50:
            leading.append((None, guide if kind == "skills" else types.Resource.model_validate(skills.guide_resource())))
        static_offset = max(0, offset - len(temporary) - int(guide is not None))
        static_limit = 50 - len(leading)
        legacy = [row for row in rows if row.id not in indexed
                  and catalog.cached_view(row, user.id if user else None)[kind]]
        by_id = {row.id: row for row in rows}
        generations = [item["generation"] for item in indexed.values() if item.get("generation")]
        if legacy:
            total, entries = await catalog.index.query_tool_entries(generations, kind=kind, limit=1001)
            records = [(by_id[entry.server_id], entry) for entry in entries]
            for row in legacy:
                cached = catalog.cached_view(row, user.id if user else None)
                records.extend((row, value) for value in cached[kind])
            if len(records) > 1000 or total > 1000:
                raise GatewayError("catalog_migration_required", "Legacy catalogs need explicit upgrade before large native listings")
            records.sort(key=lambda pair: (pair[0].slug, (
                pair[1].get("uri", pair[1].get("uriTemplate", pair[1].get("name", "")))
                if isinstance(pair[1], dict) else pair[1].original_name
            )))
            total, selected = len(records), records[static_offset:static_offset + static_limit]
        else:
            total, entries = await catalog.index.query_tool_entries(
                generations, kind=kind, offset=static_offset, limit=static_limit
            )
            selected = [(by_id[entry.server_id], entry) for entry in entries]
        total += len(temporary) + int(guide is not None)
        if cursor and offset >= total:
            raise GatewayError("invalid_cursor", "Native cursor is outside the result")
        def envelope(page):
            if kind == "skills":
                return ListSkillsResult(skills=page["items"], next_cursor=page["next_cursor"],
                                        ttl_ms=0, cache_scope="private")
            return result_type.model_validate({field: page["items"], "nextCursor": page["next_cursor"]})
        builder = await asyncio.to_thread(
            McpPageBuilder, total=total, offset=offset, limit=50, version=version,
            signing_key=catalog.config.jwt_secret, envelope=envelope,
        )
        for row, entry in leading + selected:
            if row is None:
                if not await asyncio.to_thread(builder.add, entry):
                    break
                continue
            original = dict(entry) if isinstance(entry, dict) else await catalog.index.get_definition(
                scopes[row.id], kind=kind, name=entry.original_name
            )
            if original is None:
                raise GatewayError("catalog_changed", "Catalog changed during native paging")
            if kind in {"tools", "prompts"}:
                original = dict(original, name=alias(row.slug, original["name"]))
            elif kind == "skills":
                original = skills.project(row.id, original)
            elif kind == "resources":
                original = dict(original, uri="mcp-manager://" + row.id + "/" + original["uri"])
            else:
                original = dict(original, uriTemplate="mcp-manager://" + row.id + "/" + original["uriTemplate"])
            value = await asyncio.to_thread(entry_type.model_validate, original)
            if not await asyncio.to_thread(builder.add, value):
                break
        await self.revalidate_search_scope(ctx.request, expected)
        if kind == "resources" and await self.temporary_summaries(ctx.request, user, token, rows) != temporary:
            raise GatewayError("catalog_changed", "Temporary resource catalog changed during paging")
        if resource_listing and not await self.native_resources_exposed():
            return hidden_page()
        if kind == "resources" and (guide is not None) != self.guide_enabled():
            raise GatewayError("permission_revoked", "Guide publication changed during listing")
        return builder.finish()

    async def list_resources(self, ctx, params):
        return await self.native_page(ctx, params, kind="resources")

    async def list_templates(self, ctx, params):
        return await self.native_page(ctx, params, kind="templates")

    async def read_resource(self, ctx, params):
        user, token, allowed = await self.principal(ctx.request)
        rows = await self.app.state.catalog.rows(ids=allowed, metadata_only=True)
        try:
            _row, result = await self.resource_value(ctx.request, user, token, rows, str(params.uri), source="native")
        except (GatewayError, ValueError, HTTPException) as exc:
            code = getattr(exc, "code", "invalid_request")
            message = str(getattr(exc, "detail", exc))
            raise MCPError(code=-32602 if code == "invalid_arguments" else -32000,
                           message=message, data={"code": code}) from None
        return result

    async def ensure(self, request, row):
        _, _, allowed = await self.principal(request)
        fresh = await self.app.state.catalog.get(row.id)
        if row.id not in allowed or fresh.revision != row.revision or fresh.mode == "disabled":
            raise GatewayError("permission_revoked", "MCP access revoked")

    async def list_prompts(self, ctx, params):
        return await self.native_page(ctx, params, kind="prompts")

    async def get_prompt(self, ctx, params):
        from ..catalog.catalog_operations import operation

        state = self.app.state
        user, token, _ = await self.principal(ctx.request)
        async with (
            state.logs.resource_call(user, token, source="native", method="prompts/get",
                                      kind="prompt", name=params.name) as log,
            operation(state.catalog, kind="call") as health,
        ):
            result = await self._get_prompt(ctx, params, health=health, log=log, user=user, token=token)
            log.event["response_summary"] = {"messages": len(result.messages)}
            return result

    async def _get_prompt(self, ctx, params, *, health, log, user, token, target_id=None):
        request = ctx.request
        current_user, current_token, allowed = await self.principal(request, target_id=target_id)
        if owner(current_user, current_token, request) != owner(user, token, request):
            raise GatewayError("permission_revoked", "Prompt access changed")
        catalog = self.app.state.catalog
        ref = await catalog.index.resolve_gateway_name(
            params.name, allowed, owner=user.id if user else "anonymous", kind="prompts"
        )
        expected_scope = None
        if ref:
            expected_scope = await catalog.index.get_generation_scope(ref.generation)
            row = await catalog.get(expected_scope.server_id)
            original_name = ref.original_name
            definition = await catalog.index.get_definition(expected_scope, kind="prompts", name=original_name)
            if definition is None:
                raise GatewayError("prompt_not_found", "Prompt catalog changed")
        else:
            candidates = [row for row in await catalog.rows(ids=allowed, metadata_only=True)
                          if params.name.startswith((row.id + "__", (row.slug + "__")[:47]))]
            matches = []
            for candidate in candidates:
                scope = await catalog.index_scope(candidate, user.id if user else None)
                if await catalog.index.has_scope(scope):
                    continue
                for prompt in catalog.cached_view(candidate, user.id if user else None)["prompts"]:
                    if alias(candidate.slug, prompt["name"]) == params.name:
                        matches.append((candidate, prompt))
            if len(matches) != 1:
                raise GatewayError("prompt_not_found", "Prompt not found in authorized catalog")
            candidate, definition = matches[0]
            original_name = definition["name"]
            row = await catalog.get(candidate.id)
        from ..protocol.prompt_resources import prompt_uri, validate_prompt_arguments

        user_id = user.id if user else None
        log.target(row, kind="prompt", name=original_name)
        log.upstream(prompt_uri(row, original_name))
        await health.bind(row, user_id)
        validate_prompt_arguments(definition, params.arguments or {})
        access = self.read_access(request, user, token, row)
        spec, scope = await catalog.prepare_read(
            row, user_id, expected_scope or health.scope, ref.generation if ref else None, access,
        )

        async def authorize():
            await access()
            if await catalog.index_scope(row, user_id) != scope:
                raise GatewayError("credential_changed", "Prompt credentials changed")
            if ref and await catalog.index.current_generation(scope) != ref.generation:
                raise GatewayError("permission_revoked", "Prompt publication changed")

        await authorize()
        result = await self.app.state.runtime.perform(
            spec, self.lease(request, user, token).id, "get_prompt",
            original_name, params.arguments or {}, authorize=authorize,
        )
        await authorize()
        return types.GetPromptResult.model_validate(result)


class MCPAuthMiddleware:
    def __init__(self, app, root_app, gateway):
        self.app, self.root_app, self.gateway = app, root_app, gateway

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].rstrip("/") not in {MCP_PATH, OAUTH_MCP_PATH}:
            return await self.app(scope, receive, send)
        scope["app"] = self.root_app
        request = Request(scope, receive)
        try:
            if scope["path"].rstrip("/") == OAUTH_MCP_PATH and not transport_allowed(request):
                raise HTTPException(400, "HTTPS or a matching private origin required")
            user, token, _ = await authenticate_token(request)
            identity = owner(user, token, request)
            explicit = request.headers.get("X-MCP-Manager-Lease")
            if explicit:
                self.root_app.state.runtime.check_lease(explicit, *identity)
            session = request.headers.get("Mcp-Session-Id")
            if session:
                bound = self.gateway.sessions.get(session)
                if not bound:
                    raise HTTPException(404, "Unknown MCP session; initialize again")
                if bound["owner"] != identity:
                    raise HTTPException(403, "MCP session belongs to another principal")
                if bound.get("endpoint", MCP_PATH) != scope["path"].rstrip("/"):
                    raise HTTPException(403, "MCP session belongs to another endpoint")
                bound["touched"] = time.monotonic()
        except (HTTPException, GatewayError) as exc:
            response = JSONResponse({"error": {"code": -32001, "message": str(getattr(exc, "detail", exc))}},
                                    status_code=getattr(exc, "status_code", 403))
            if response.status_code in (401, 403) and scope["path"].rstrip("/") == OAUTH_MCP_PATH:
                header = await challenge(self.root_app.state)
                if header:
                    response.headers["WWW-Authenticate"] = header + (
                        ', error="insufficient_scope"' if response.status_code == 403 else "")
            return await response(scope, receive, send)

        async def capture(message):
            if message["type"] == "http.response.start":
                headers = {k.lower(): v for k, v in message.get("headers", [])}
                sid = headers.get(b"mcp-session-id")
                if sid and sid.decode() not in self.gateway.sessions:
                    lease = self.root_app.state.runtime.create_lease(*identity, kind="retention")
                    session_owner = identity
                    if user is None and not request.headers.get("X-MCP-Manager-Client"):
                        session_owner = ("anonymous", "session:" + sid.decode())
                        lease.user_id, lease.token_id = session_owner
                    self.gateway.sessions[sid.decode()] = {
                        "owner": session_owner, "lease": lease.id, "explicit_lease": explicit,
                        "endpoint": scope["path"].rstrip("/"), "touched": time.monotonic()}
                if request.method == "DELETE" and session and message["status"] < 300:
                    self.gateway.embedded.release(("session", session))
                    bound = self.gateway.sessions.pop(session, None)
                    if bound:
                        await self.root_app.state.runtime.release(bound["lease"])
            await send(message)
        await self.app(scope, receive, capture)


def install_gateway(app):
    gateway = Gateway(app)
    protocol = ResourceServer(NAME, version=VERSION, on_list_tools=gateway.list_tools,
                      on_call_tool=gateway.call_tool, on_list_resources=gateway.list_resources,
                      on_list_resource_templates=gateway.list_templates, on_read_resource=gateway.read_resource,
                      on_list_prompts=gateway.list_prompts, on_get_prompt=gateway.get_prompt,
                      on_subscriptions_listen=gateway.resource_notifications.listen)
    apply_extensions(protocol, [Skills(list_skills=gateway.list_skills, get_skill=gateway.get_skill)])
    protocol.middleware.append(gateway.oauth_descriptors)
    protocol.middleware.append(gateway.resource_notifications.track_legacy)
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    endpoint = protocol.streamable_http_app(streamable_http_path=MCP_PATH, session_idle_timeout=None,
                                             transport_security=security)
    app.router.routes.extend(endpoint.router.routes)
    # OAuth clients connect here; sharing the ASGI app keeps one session
    # manager for both endpoints. Auth policy differs by path (see
    # authenticate_token and MCPAuthMiddleware).
    app.router.routes.append(Route(OAUTH_MCP_PATH, endpoint=endpoint.router.routes[0].endpoint))
    app.include_router(router)
    app.add_middleware(MCPAuthMiddleware, root_app=app, gateway=gateway)
    app.state.protocol, app.state.gateway = protocol, gateway
