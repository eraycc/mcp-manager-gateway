"""Server policy and canonical identifiers. Never derive issuer from Host."""
import json

from fastapi import HTTPException
from sqlalchemy import delete, func, select

from ..core.endpoints import OAUTH_MCP_PATH
from ..database import ApiToken, SystemSetting
from ..identity.oauth_common import LOOPBACK, checked_url, digest, valid_host
from ..identity.oauth_common import issuer as identity_issuer
from ..persistence.mcp_oauth import Authorization, Grant
from ..persistence.oauth_grants import revoke_grants
from .origins import local_kind, transport_allowed, validate_origin

__all__ = ["LOOPBACK", "checked_url", "digest", "identity_issuer", "issuer", "transport_allowed", "valid_host"]

DEFAULTS = {
    "mcp_oauth_enabled": False,
    "mcp_oauth_allow_local": True,
    "mcp_oauth_cimd_enabled": True,
    "mcp_oauth_dcr_enabled": True,
    "mcp_oauth_preregistered_enabled": True,
    "mcp_oauth_access_token_ttl_seconds": 3600,
    "mcp_oauth_refresh_token_ttl_seconds": 2592000,
    "mcp_oauth_dcr_allowed_redirect_hosts": [],
    "mcp_oauth_cimd_pinned": {},
    # False (compatible): always issue refresh tokens. True (strict): only
    # when the granted scope contains offline_access.
    "mcp_oauth_require_offline_access": False,
}
RESOURCE_PATH = OAUTH_MCP_PATH
PRM = "/.well-known/oauth-protected-resource" + RESOURCE_PATH
METHODS = ["none", "client_secret_basic", "client_secret_post"]
SCOPES = ["mcp", "offline_access"]


def issuer(state):
    return validate_origin(state.config.public_url, checked_url)


def resource(state):
    return issuer(state) + RESOURCE_PATH


async def current(session):
    rows = await session.execute(
        select(SystemSetting.key, SystemSetting.value).where(SystemSetting.key.in_(DEFAULTS)))
    return DEFAULTS | dict(rows.all())


async def active_client_count(session, user_id):
    """Count a client once across the signed-in user's active token grants."""
    return await session.scalar(
        select(func.count(Grant.client_id.distinct()))
        .join(ApiToken, ApiToken.id == Grant.api_token_id)
        .where(Grant.user_id == user_id, ApiToken.user_id == user_id, Grant.status == "active")
    )


async def configure(state, session, data):
    if not data.keys() & DEFAULTS.keys():
        return []
    old = await current(session)
    values = old | data
    for key, default in DEFAULTS.items():
        if type(values[key]) is not type(default):
            raise HTTPException(422, "Invalid type for " + key)
    # No upper bound; 0 means the token never expires. Only a floor keeps
    # clients from being issued already-useless lifetimes.
    for key, floor in (("access", 60), ("refresh", 3600)):
        ttl = values[f"mcp_oauth_{key}_token_ttl_seconds"]
        if ttl != 0 and ttl < floor:
            raise HTTPException(422, "Invalid OAuth token lifetime")
    hosts = values["mcp_oauth_dcr_allowed_redirect_hosts"]
    if len(hosts) > 100 or not all(valid_host(h) for h in hosts):
        raise HTTPException(422, "Invalid DCR redirect host")
    pinned = values["mcp_oauth_cimd_pinned"]
    if not all(isinstance(k, str) and len(k) <= 512 and isinstance(v, dict)
               and len(json.dumps(v)) <= 8192 for k, v in pinned.items()):
        raise HTTPException(422, "Invalid pinned CIMD documents")
    if values["mcp_oauth_enabled"]:
        # Anonymous/token access on /mcp is independent: OAuth has its own
        # endpoint, so enabling it must not require token authentication.
        issuer(state)
    if old["mcp_oauth_enabled"] and not values["mcp_oauth_enabled"]:
        await session.execute(delete(Authorization))
        return await revoke_grants(session, "server_disabled")
    if old["mcp_oauth_allow_local"] and not values["mcp_oauth_allow_local"]:
        resources = await session.scalars(select(Grant.resource).where(Grant.status == "active").distinct())
        local = [url for url in resources if local_kind(url)]
        if local_kind(state.config.public_url):
            await session.execute(delete(Authorization))
        if local:
            return await revoke_grants(session, "local_disabled", Grant.resource.in_(local))
    return []


async def require(state, session, kind=None):
    settings = await current(session)
    if (settings["mcp_oauth_enabled"] is not True
            or (kind and not settings[f"mcp_oauth_{kind}_enabled"])):
        raise HTTPException(404, "OAuth unavailable")
    if local_kind(issuer(state)) and settings["mcp_oauth_allow_local"] is not True:
        raise HTTPException(404, "Local MCP OAuth disabled")
    return settings


async def challenge(state):
    async with state.db.session() as session:
        try:
            await require(state, session)
        except HTTPException:
            return None
    return f'Bearer resource_metadata="{issuer(state)}{PRM}", scope="mcp"'


async def disconnect(state, keys):
    for key in set(keys):
        for name in ("runtime", "gateway"):
            service = getattr(state, name, None)
            if service:
                await service.revoke(token_id=key)
