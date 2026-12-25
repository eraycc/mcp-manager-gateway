"""Server policy and canonical identifiers. Never derive issuer from Host."""
from fastapi import HTTPException
from sqlalchemy import delete, select

from ..database import SystemSetting
from ..identity.oauth_common import LOOPBACK, checked_url, digest, issuer, valid_host
from ..persistence.mcp_oauth import Authorization
from ..persistence.oauth_grants import revoke_grants

__all__ = ["LOOPBACK", "checked_url", "digest", "issuer", "valid_host"]

DEFAULTS = {
    "mcp_oauth_enabled": False,
    "mcp_oauth_cimd_enabled": True,
    "mcp_oauth_dcr_enabled": True,
    "mcp_oauth_preregistered_enabled": True,
    "mcp_oauth_access_token_ttl_seconds": 3600,
    "mcp_oauth_refresh_token_ttl_seconds": 2592000,
    "mcp_oauth_dcr_allowed_redirect_hosts": [],
}
PRM = "/.well-known/oauth-protected-resource/mcp"
METHODS = ["none", "client_secret_basic", "client_secret_post"]
SCOPES = ["mcp", "offline_access"]


async def current(session):
    keys = DEFAULTS | {"token_auth_enabled": True}
    rows = await session.execute(select(SystemSetting.key, SystemSetting.value).where(SystemSetting.key.in_(keys)))
    return keys | dict(rows.all())


async def configure(state, session, data):
    if not data.keys() & (DEFAULTS.keys() | {"token_auth_enabled"}):
        return []
    old = await current(session)
    values = old | data
    for key, default in DEFAULTS.items():
        if type(values[key]) is not type(default):
            raise HTTPException(422, "Invalid type for " + key)
    for key, lo, hi in (("access", 60, 3600), ("refresh", 3600, 7776000)):
        if not lo <= values[f"mcp_oauth_{key}_token_ttl_seconds"] <= hi:
            raise HTTPException(422, "Invalid OAuth token lifetime")
    hosts = values["mcp_oauth_dcr_allowed_redirect_hosts"]
    if len(hosts) > 100 or not all(valid_host(h) for h in hosts):
        raise HTTPException(422, "Invalid DCR redirect host")
    if values["mcp_oauth_enabled"]:
        issuer(state)
        if values["token_auth_enabled"] is not True:
            raise HTTPException(422, "MCP OAuth requires token authentication")
    if old["mcp_oauth_enabled"] and not values["mcp_oauth_enabled"]:
        await session.execute(delete(Authorization))
        return await revoke_grants(session, "server_disabled")
    return []


async def require(state, session, kind=None):
    settings = await current(session)
    if (settings["mcp_oauth_enabled"] is not True or settings["token_auth_enabled"] is not True
            or (kind and not settings[f"mcp_oauth_{kind}_enabled"])):
        raise HTTPException(404, "OAuth unavailable")
    issuer(state)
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
