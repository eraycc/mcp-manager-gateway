"""Two-stage authorization with browser-bound, one-time consent."""
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ..database import ApiToken, now
from ..identity.access import expired, revalidate_user
from ..persistence.mcp_oauth import Authorization, Code, Grant
from .clients import Invalid, matches, validate_scope
from .http import OAuthRoute, audit, body, limit
from .lifetimes import allows_refresh
from .policy import LOOPBACK, digest, issuer, require
from .policy import resource as oauth_resource
from .providers import provider_for

router = APIRouter(route_class=OAuthRoute)


def callback(params, **result):
    url = params["redirect_uri"]
    if "state" in params:
        result["state"] = params["state"]
    result["iss"] = params["issuer"]
    return url + ("&" if "?" in url else "?") + urlencode(result)


async def check_snapshot(state, session, client):
    settings = await require(state, session, client["kind"])
    await provider_for(client["client_id"]).revalidate(session, client)
    return settings


@router.get("/oauth/authorize")
async def authorize(request: Request):
    await limit(request)
    state = request.app.state
    query = request.query_params
    if len(query.multi_items()) != len(query) or len(request.url.query) > 8192:
        raise Invalid("invalid_request")
    client_id = query.get("client_id", "")
    await limit(request, client_id)
    client = await provider_for(client_id).identify(state, client_id, query.get("redirect_uri"))
    redirect = query.get("redirect_uri")
    if not matches(redirect, client["redirect_uris"]):
        raise Invalid("invalid_redirect_uri")
    params = {"issuer": issuer(state), "redirect_uri": redirect}
    if "state" in query:
        params["state"] = query["state"]
    challenge = query.get("code_challenge", "")
    resource = oauth_resource(state)
    try:
        if query.get("response_type") != "code":
            raise Invalid("unsupported_response_type")
        if query.get("code_challenge_method") != "S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
            raise Invalid("invalid_request")
        if query.get("resource", resource) != resource:
            raise Invalid("invalid_target")
        scope = validate_scope(query.get("scope", "mcp"), client["scope"].split())
    except Invalid as exc:
        return RedirectResponse(callback(params, error=exc.code), 302)
    rid, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    params.update(resource=resource, scope=scope, challenge=challenge, browser=digest(browser))
    async with state.db.locked() as session:
        await check_snapshot(state, session, client)
        session.add(Authorization(id=digest(rid), params=params, client_snapshot=client,
                                  expires_at=now() + timedelta(minutes=10)))
    response = RedirectResponse("/#/oauth-consent?request_id=" + rid, 302)
    response.set_cookie("mmg_auth_" + rid, browser, max_age=600, httponly=True, samesite="lax",
                        secure=params["issuer"].startswith("https:"))
    return response


async def pending(request, session, rid):
    if not isinstance(rid, str) or not re.fullmatch(r"[\w-]{43}", rid):
        raise Invalid("invalid_request")
    row = await session.get(Authorization, digest(rid))
    if (not row or row.consumed_at or expired(row.expires_at)
            or row.params["issuer"] != issuer(request.app.state)
            or not secrets.compare_digest(row.params["browser"], digest(request.cookies.get("mmg_auth_" + rid, "")))):
        raise Invalid("invalid_request")
    settings = await check_snapshot(request.app.state, session, row.client_snapshot)
    return row, settings


def grants(user, row):
    return select(Grant).where(Grant.user_id == user.id, Grant.status == "active",
                               Grant.client_id == row.client_snapshot["client_id"],
                               Grant.resource == row.params["resource"])


@router.get("/api/v1/oauth-consent")
async def preview(request: Request, request_id: str):
    async with request.app.state.db.session() as session:
        user = await revalidate_user(request, session)
        row, settings = await pending(request, session, request_id)
        previous = await session.scalar(grants(user, row).order_by(Grant.updated_at.desc()))
        client = row.client_snapshot
        host = urlsplit(row.params["redirect_uri"]).hostname
        return {"client_name": client["client_name"], "client_host": client.get("client_host") or
                    urlsplit(client["client_uri"]).hostname or client["client_id"], "redirect_host": host,
                    "loopback": host in LOOPBACK, "scope": row.params["scope"], "username": user.username,
                    "allow_refresh": ("refresh_token" in client["grant_types"] and allows_refresh(settings, row.params["scope"])),
                    "selected": previous.api_token_id if previous else None}


async def approve(session, user, row, token_id):
    token = await session.get(ApiToken, token_id) if isinstance(token_id, str) else None
    if not token or token.user_id != user.id or token.disabled or expired(token.expires_at):
        raise HTTPException(403, "Choose one of your own active tokens")
    params, client = row.params, row.client_snapshot
    grant = await session.scalar(grants(user, row).where(Grant.api_token_id == token.id))
    if not grant:
        grant = Grant(user_id=user.id, api_token_id=token.id, client_id=client["client_id"],
                      client_kind=client["kind"], status="active", resource=params["resource"])
        session.add(grant)
    grant.client_name_snapshot = client["client_name"]
    grant.client_host = client.get("client_host") or urlsplit(client["client_uri"]).hostname or ""
    grant.redirect_host = urlsplit(params["redirect_uri"]).hostname
    grant.scope, grant.updated_at = params["scope"], now()
    await session.flush()
    code = secrets.token_urlsafe(48)
    session.add(Code(code_hash=digest(code), client_id=grant.client_id, grant_id=grant.id,
                     allow_refresh="refresh_token" in client["grant_types"], redirect_uri=params["redirect_uri"],
                     code_challenge=params["challenge"], resource=grant.resource, scope=grant.scope,
                     expires_at=now() + timedelta(minutes=5)))
    return callback(params, code=code), grant.id


@router.post("/oauth/authorize/consent")
@router.post("/api/v1/oauth-consent")
async def consent(request: Request):
    data = await body(request)
    rid, decision = data.get("request_id"), data.get("decision")
    async with request.app.state.db.locked() as session:
        user = await revalidate_user(request, session)
        row, _ = await pending(request, session, rid)
        row.consumed_at = now()
        if decision == "approve":
            url, grant_id = await approve(session, user, row, data.get("api_token_id"))
        elif decision == "deny":
            url, grant_id = callback(row.params, error="access_denied"), None
        else:
            raise Invalid("invalid_request")
    await audit(request, "authorize", user.id, result=decision, grant_id=grant_id)
    if request.url.path.startswith("/api/"):
        return {"redirect": url}
    return RedirectResponse(url, 302)
