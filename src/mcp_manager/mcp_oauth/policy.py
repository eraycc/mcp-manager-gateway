"""Server policy and canonical identifiers. Never derive issuer from Host."""
import hashlib
import ipaddress
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import delete, select

from ..database import SystemSetting
from ..persistence.mcp_oauth import Authorization
from ..persistence.oauth_grants import revoke_grants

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
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def valid_host(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        return False
    if value in LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(value).is_global
    except ValueError:
        return ("." in value and not value.endswith((".local", ".localhost", ".internal"))
                and value.split(".")[-1].isalpha()
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                        for label in value.split(".")))


def checked_url(url):
    if (not isinstance(url, str) or len(url) > 2048 or not url.isascii() or "#" in url
            or "\\" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url)):
        raise ValueError
    parsed = urlsplit(url)
    host = parsed.hostname
    if (not valid_host(host) or parsed.username is not None or parsed.port == 0
            or parsed.netloc.endswith(":") or "%" in parsed.netloc
            or not (parsed.scheme == "https" or (parsed.scheme == "http" and host in LOOPBACK))):
        raise ValueError
    return parsed


def issuer(state):
    value = state.config.public_url
    try:
        parsed = checked_url(value)
        if (len(value) > 500 or parsed.path not in ("", "/") or "?" in value
                or (parsed.hostname in LOOPBACK and not getattr(state.config, "mcp_oauth_development", False))):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "MCP OAuth requires a public HTTPS origin in PUBLIC_URL") from None
    return value.removesuffix("/")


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
