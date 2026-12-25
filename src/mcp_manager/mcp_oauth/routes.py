"""Public discovery and token endpoints, administrator and owner controls."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..identity.access import revalidate_user
from . import authorize, clients, management, tokens
from .http import OAuthRoute, audit, body, limit
from .policy import METHODS, PRM, SCOPES, disconnect, issuer, require, resource
from .providers import provider_for

router = APIRouter(route_class=OAuthRoute)
router.include_router(authorize.router)
router.include_router(management.router)


@router.get(PRM)
async def protected(request: Request):
    state = request.app.state
    async with state.db.session() as session:
        await require(state, session)
    origin = issuer(state)
    return {"resource": resource(state), "authorization_servers": [origin], "scopes_supported": ["mcp"],
                "bearer_methods_supported": ["header"]}


@router.get("/.well-known/oauth-authorization-server")
async def metadata(request: Request):
    state = request.app.state
    async with state.db.session() as session:
        settings = await require(state, session)
    origin = issuer(state)
    url = origin + "/oauth/"
    methods = METHODS if settings["mcp_oauth_preregistered_enabled"] or settings["mcp_oauth_dcr_enabled"] else ["none"]
    result = {"issuer": origin, "authorization_endpoint": url + "authorize", "token_endpoint": url + "token",
                  "revocation_endpoint": url + "revoke", "grant_types_supported": clients.GRANTS,
                  "response_types_supported": ["code"], "scopes_supported": SCOPES, "code_challenge_methods_supported": ["S256"],
                  "authorization_response_iss_parameter_supported": True, "token_endpoint_auth_methods_supported": methods}
    if settings["mcp_oauth_dcr_enabled"]:
        result["registration_endpoint"] = url + "register"
    if settings["mcp_oauth_cimd_enabled"]:
        result["client_id_metadata_document_supported"] = True
    return result


@router.post("/oauth/register")
@router.post(management.CLIENTS)
async def register(request: Request):
    state = request.app.state
    public = request.url.path == "/oauth/register"
    if public:
        await limit(request)
    data = await body(request)
    async with state.db.locked() as session:
        owner = None if public else (await revalidate_user(request, session, require_admin=True)).id
        settings = await require(state, session, "dcr" if public else "preregistered")
        result = await clients.register(session, data, settings, owner)
    await audit(request, "client.register" if public else "client.create", owner, client_kind=result["kind"])
    return JSONResponse(result, status_code=201)


@router.post("/oauth/token")
@router.post("/oauth/revoke")
async def token_endpoint(request: Request):
    state = request.app.state
    await limit(request)
    data, method = await tokens.parse_credentials(request)
    await limit(request, data.get("client_id", ""))
    async with state.db.locked() as session:
        settings = await require(state, session)
        await provider_for(data.get("client_id")).authenticate(session, data, method)
        if request.url.path == "/oauth/revoke":
            keys = await tokens.revoke(session, data)
            result, grant, action = {}, None, "revoke"
        else:
            result, grant, keys = await tokens.exchange(session, data, settings, resource(state))
            action = "refresh" if data.get("grant_type") == "refresh_token" else "issue"
    await disconnect(state, keys)
    await audit(request, "token." + action, grant_id=grant.id if grant else None,
                result="replay" if result is None else "ok")
    if result is None:
        raise clients.Invalid("invalid_grant")
    return result
