"""Console and MCP authorization independent of route registration."""
import hashlib
import secrets
from datetime import UTC, datetime
from urllib.parse import urlsplit

import jwt
from fastapi import HTTPException, Request
from sqlalchemy import select

from ..audit.audit_context import bind_actor
from ..core.endpoints import MCP_PATH, OAUTH_MCP_PATH
from ..database import ApiToken, AuthSession, McpServer, SessionStore, User, get_setting, now

ISSUER = "mcp-manager"
AUDIENCE = "mcp-manager-console"


def expired(value):
    return value is not None and (value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)) <= now()


def public(obj):
    result = {c.name: getattr(obj, c.name) for c in obj.__table__.columns
              if not c.name.endswith(("_hash", "_encrypted")) and c.name not in {"password_hash", "token_hash", "token_secret", "auth_version", "service_order_customized"}}
    result = {key: value.replace(tzinfo=UTC) if isinstance(value, datetime) and value.tzinfo is None else value
              for key, value in result.items()}
    if isinstance(obj, User):
        result["has_password"] = bool(obj.password_hash)
    if isinstance(obj, ApiToken):
        result["secret_available"] = bool(obj.token_secret)
    return result


def origin_check(request):
    origin = request.headers.get("origin")
    if not origin:
        return

    def origin_key(value):
        try:
            parsed = urlsplit(value)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username or parsed.password or parsed.path not in {"", "/"}
                    or parsed.query or parsed.fragment):
                return None
            return parsed.scheme, parsed.hostname.lower(), parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError:
            return None

    # The console can be reached through localhost, LAN IPs or deployment domains.
    # PUBLIC_URL remains an optional external origin for reverse-proxy deployments.
    actual = str(request.url.replace(path="", query="", fragment=""))
    allowed = {origin_key(actual), origin_key(request.app.state.config.public_url)} - {None}
    if origin_key(origin) not in allowed:
        raise HTTPException(403, "Origin is not allowed")


async def revalidate_user(request: Request, session, *, require_admin: bool = False) -> User:
    """Reload the cookie actor in an existing transaction.

    Call immediately after acquiring db.locked(), before any mutation or
    privileged dispatch. Keep that lock through the authorized write, and use
    the returned actor for role/ownership checks. Do not nest db.locked() or
    set_setting() inside that transaction. This helper never commits.
    """
    try:
        payload = jwt.decode(request.cookies.get("mcp_session", ""), request.app.state.config.jwt_secret,
                             algorithms=["HS256"], issuer=ISSUER, audience=AUDIENCE,
                             options={"require": ["sub", "jti", "iss", "aud"]})
    except jwt.PyJWTError:
        raise HTTPException(401, "Login required")
    auth = await session.get(AuthSession, payload["jti"], populate_existing=True)
    user = await session.get(User, payload["sub"], populate_existing=True)
    if (not user or user.disabled or not auth or auth.revoked
            or auth.user_id != user.id or auth.auth_version != user.auth_version
            or expired(auth.expires_at)):
        raise HTTPException(401, "Session revoked or expired")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin_check(request)
        cookie, header = request.cookies.get("mcp_csrf"), request.headers.get("X-CSRF-Token")
        if not cookie or not header or not secrets.compare_digest(cookie, header):
            raise HTTPException(403, "CSRF token missing or invalid")
    if require_admin and user.role != "admin":
        raise HTTPException(403, "Administrator required")
    request.state.session_id = auth.id
    bind_actor(request, user)
    return user


def web_authorizer(request, *, require_admin=True):
    """Authorize at a local write transaction or immediately before dispatch."""
    async def authorize(session=None):
        if session is not None:
            return await revalidate_user(request, session, require_admin=require_admin)
        async with request.app.state.db.locked() as locked:
            return await revalidate_user(request, locked, require_admin=require_admin)
    return authorize


async def current_user(request: Request) -> User:
    async with request.app.state.db.session() as session:
        return await revalidate_user(request, session)


async def admin_user(request: Request) -> User:
    user = await current_user(request)
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    return user


def scope_limits(user, token=None):
    """Yield independent restrictions for SQL queries and in-memory snapshots."""
    if user.disabled:
        yield ()
        return
    if user.role != "admin" and user.scope_mode != "all":
        yield user.mcp_ids
    if token is not None and token.scope_mode != "all":
        yield token.mcp_ids


def active_principal(user, token):
    """The caller verifies ownership by join, lookup or matching user_id."""
    return bool(user and not user.disabled and token and not token.disabled and not expired(token.expires_at))


async def effective_mcp_ids(db: SessionStore, user: User, token: ApiToken | None = None,
                            *, target_id: str | None = None) -> set[str]:
    if user.disabled:
        return set()
    statement = select(McpServer.id).where(McpServer.mode != "disabled")
    if target_id is not None:
        statement = statement.where(McpServer.id == target_id)
    for ids in scope_limits(user, token):
        statement = statement.where(McpServer.id.in_(ids))
    async with db.session() as s:
        return set((await s.scalars(statement)).all())


async def authenticate_token(request: Request, *, target_id: str | None = None):
    """Authenticate an MCP caller, enforcing per-endpoint credential kinds.

    /mcp accepts static tokens (or anonymous access when enabled) and never
    OAuth tokens; /oauth/mcp accepts only OAuth access tokens and never
    falls back to anonymous. Other paths (leases, bridge) accept either.
    """
    db = request.app.state.db
    path = request.url.path.rstrip("/") or "/"
    header = request.headers.get("Authorization")
    if not header:
        if path == OAUTH_MCP_PATH or await get_setting(db, "token_auth_enabled", True):
            raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
        statement = select(McpServer.id).where(McpServer.mode != "disabled")
        if target_id is not None:
            statement = statement.where(McpServer.id == target_id)
        async with db.session() as s:
            ids = set((await s.scalars(statement)).all())
        if await get_setting(db, "anonymous_scope_mode", "selected") != "all":
            ids &= set(await get_setting(db, "anonymous_mcp_ids", []))
        return None, None, ids
    scheme, _, secret = header.partition(" ")
    if scheme.lower() != "bearer" or not secret:
        raise HTTPException(401, "Invalid bearer token")
    if (path == OAUTH_MCP_PATH) != secret.startswith("mmgo_") and path in {MCP_PATH, OAUTH_MCP_PATH}:
        raise HTTPException(401, "Invalid bearer token")
    digest = hashlib.sha256(secret.encode()).hexdigest()
    async with db.session() as s:
        token = await s.scalar(select(ApiToken).where(ApiToken.token_hash == digest))
        resolve = getattr(request.app.state, "resolve_oauth", None)
        if not token and secret.startswith("mmgo_") and resolve:
            token = await resolve(request, s, digest)
        user = await s.get(User, token.user_id) if token else None
        if not active_principal(user, token):
            raise HTTPException(401, "Token revoked or expired")
    return user, token, await effective_mcp_ids(db, user, token, target_id=target_id)


async def permitted(request, server_id, user):
    row = await request.app.state.catalog.get(server_id)
    if user.role != "admin" and server_id not in await effective_mcp_ids(request.app.state.db, user):
        raise HTTPException(404, "MCP not found")
    return row
