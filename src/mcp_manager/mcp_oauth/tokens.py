"""Opaque, grant-bound access and rotating refresh credentials."""
import base64
import binascii
import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, unquote_plus

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from ..database import ApiToken, User, now, uid
from ..identity.access import expired
from ..persistence.mcp_oauth import Authorization, Client, Code, Grant, Token
from ..persistence.oauth_grants import revoke_grants
from .clients import Invalid, validate_scope
from .policy import current, digest
from .policy import resource as oauth_resource


async def resolve(request, session, hashed):
    settings = await current(session)
    if settings["mcp_oauth_enabled"] is not True:
        return None
    try:
        resource = oauth_resource(request.app.state)
    except HTTPException:
        return None
    row = (await session.execute(select(Token, Grant, ApiToken, User)
        .join(Grant, Grant.id == Token.grant_id).join(ApiToken, ApiToken.id == Grant.api_token_id)
        .join(User, User.id == Grant.user_id).where(
            Token.token_hash == hashed, Token.kind == "access", Token.revoked_at.is_(None),
            Token.expires_at > now(), Grant.status == "active", Token.resource == resource,
            Grant.resource == resource, ApiToken.user_id == User.id,
        ))).first()
    if not row:
        return None
    access, grant, token, user = row
    if user.disabled or token.disabled or expired(token.expires_at):
        return None
    if "mcp" not in access.scope.split() or "mcp" not in grant.scope.split():
        raise HTTPException(403, "Insufficient MCP scope")
    token.oauth_grant_id = grant.id
    request.state.oauth_grant_id = grant.id
    request.state.oauth_client_id = grant.client_id
    if not grant.last_used_at or grant.last_used_at < now() - timedelta(minutes=1):
        grant.last_used_at = access.last_used_at = now()
        await session.commit()
    return token


async def parse_credentials(request):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/x-www-form-urlencoded":
        raise Invalid("invalid_request")
    try:
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 16384:
                raise ValueError
            raw.extend(part)
        pairs = parse_qsl(raw.decode(), keep_blank_values=True, max_num_fields=24, errors="strict")
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError
    except ValueError:
        raise Invalid("invalid_request") from None
    method = "client_secret_post" if "client_secret" in data else "none"
    if "authorization" in request.headers:
        try:
            scheme, value = request.headers["authorization"].split()
            if scheme.lower() != "basic" or method != "none":
                raise ValueError
            auth = base64.b64decode(value, validate=True).decode().split(":", 1)
            client_id, secret = map(unquote_plus, auth)
            if data.get("client_id", client_id) != client_id:
                raise ValueError
            data.update(client_id=client_id, client_secret=secret)
            method = "client_secret_basic"
        except (ValueError, binascii.Error):
            raise Invalid("invalid_client") from None
    return data, method


def challenge_for(value):
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).decode().rstrip("=")


async def invalidate_family(session, family):
    await session.execute(update(Token).where(
        Token.family_id == family, Token.revoked_at.is_(None),
    ).values(revoked_at=now()))


async def exchange(session, data, settings, resource):
    """Return replay revocations without raising, so db.locked commits them."""
    refresh = data.get("grant_type") == "refresh_token"
    if refresh:
        old = await session.scalar(select(Token).where(
            Token.token_hash == digest(data.get("refresh_token", "")), Token.kind == "refresh"))
    elif data.get("grant_type") == "authorization_code":
        old = await session.scalar(select(Code).where(Code.code_hash == digest(data.get("code", ""))))
        verifier = data.get("code_verifier", "")
        if (not old or old.redirect_uri != data.get("redirect_uri") or old.client_id != data["client_id"]
                or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)
                or not secrets.compare_digest(challenge_for(verifier), old.code_challenge)):
            raise Invalid("invalid_grant")
    else:
        raise Invalid("unsupported_grant_type")
    if not old or old.resource != resource or data.get("resource", resource) != resource:
        raise Invalid("invalid_grant")
    grant = await session.get(Grant, old.grant_id)
    if (not grant or grant.status != "active" or grant.client_id != data["client_id"]
            or grant.resource != resource):
        raise Invalid("invalid_grant")
    user = await session.get(User, grant.user_id)
    token = await session.get(ApiToken, grant.api_token_id)
    if (not user or user.disabled or not token or token.user_id != user.id or token.disabled
            or expired(token.expires_at)):
        raise Invalid("invalid_grant")
    key = grant.api_token_id + ":" + grant.id
    if refresh and old.replaced_by:
        return None, grant, await revoke_grants(session, "refresh_reuse", Grant.id == grant.id)
    if not refresh and old.consumed_at:
        await invalidate_family(session, old.id)
        return None, grant, [key]
    if expired(old.expires_at) or (refresh and old.revoked_at):
        raise Invalid("invalid_grant")
    scope = validate_scope(data.get("scope", old.scope), set(old.scope.split()) & set(grant.scope.split()))
    family = old.family_id if refresh else old.id
    if refresh:
        old.revoked_at = now()
    else:
        old.consumed_at = now()
    access_ttl = settings["mcp_oauth_access_token_ttl_seconds"]
    # expires_in is advisory; a permanent token reports a nominal decade so
    # clients do not schedule an immediate refresh.
    result = {"token_type": "Bearer", "scope": scope, "expires_in": min(access_ttl, 315360000) if access_ttl else 315360000}
    for kind, prefix in (("access", "mmgo_"), ("refresh", "mmgr_")):
        if kind == "refresh" and not refresh and (not old.allow_refresh or (
                settings.get("mcp_oauth_require_offline_access")
                and "offline_access" not in scope.split())):
            continue
        plain = prefix + secrets.token_urlsafe(48)
        result[kind + "_token"] = plain
        ttl = settings[f"mcp_oauth_{kind}_token_ttl_seconds"]
        # 0 (or an absurdly large TTL) means no expiry; store a far-future
        # sentinel because the column is not nullable.
        expires = (now() + timedelta(seconds=ttl) if 0 < ttl < 253402300800
                   else datetime(9999, 12, 31, tzinfo=UTC))
        item = Token(id=uid(), grant_id=grant.id, kind=kind, token_hash=digest(plain),
                     family_id=family, parent_id=old.id if refresh else None, scope=scope,
                     resource=resource, expires_at=expires)
        session.add(item)
        if refresh and kind == "refresh":
            old.replaced_by = item.id
    return result, grant, []


async def revoke(session, data):
    item = await session.scalar(select(Token).where(Token.token_hash == digest(data.get("token", ""))))
    if item and not item.revoked_at:
        grant = await session.get(Grant, item.grant_id)
        if grant and grant.client_id == data["client_id"]:
            if item.kind == "refresh":
                await invalidate_family(session, item.family_id)
            else:
                item.revoked_at = now()
            return [grant.api_token_id + ":" + grant.id]
    return []


async def cleanup(db):
    async with db.locked() as session:
        instant = now()
        await session.execute(delete(Authorization).where(Authorization.expires_at < instant))
        # Retain replay evidence while descendants can still be valid.
        families = select(Token.family_id).where(Token.expires_at >= instant).distinct().subquery()
        alive = select(families.c.family_id)
        await session.execute(delete(Code).where(Code.expires_at < instant, Code.id.not_in(alive)))
        await session.execute(delete(Token).where(Token.expires_at < instant, Token.family_id.not_in(alive)))
        await session.execute(delete(Client).where(
            Client.kind.in_(("dcr", "dcr_deleted")), Client.created_at < instant - timedelta(days=30),
            ~select(Grant.id).where(Grant.client_id == Client.client_id).exists(),
        ))
