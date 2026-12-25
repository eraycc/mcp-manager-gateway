"""Explicit client metadata allowlist and pinned, short-lived CIMD lookups."""
import asyncio
import json
import re
import secrets
import time
from urllib.parse import parse_qsl, urlsplit

import httpx
from sqlalchemy import func, select

from ..core.errors import GatewayError
from ..persistence.mcp_oauth import Client
from ..upstream_oauth.oauth_config import metadata_url
from ..upstream_oauth.oauth_http import OAuthHTTPTransport
from .policy import LOOPBACK, METHODS, SCOPES, checked_url, digest

GRANTS = ["authorization_code", "refresh_token"]


class Invalid(ValueError):
    def __init__(self, code="invalid_client_metadata"):
        self.code = code


def validate_scope(value, allowed=SCOPES):
    if not isinstance(value, str) or len(value) > 64:
        raise Invalid("invalid_scope")
    parts = value.split(" ")
    if "mcp" not in parts or not set(parts).issubset(allowed):
        raise Invalid("invalid_scope")
    return " ".join(scope for scope in SCOPES if scope in parts)


def redirect(url):
    try:
        parsed = checked_url(url)
        if any(key in {"code", "state", "iss", "error"} for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
            raise ValueError
        return parsed
    except ValueError:
        raise Invalid("invalid_redirect_uri") from None


def matches(uri, allowed):
    actual = redirect(uri)
    if uri in allowed:
        return True
    # Only a loopback port may differ. Preserve exact path, escaping and query.
    def without_port(value):
        return re.sub(r"^(https?://(?:localhost|127\.0\.0\.1|\[::1\])):\d+(?=/|\?|$)", r"\1", value)

    return actual.hostname in LOOPBACK and any(without_port(uri) == without_port(item) for item in allowed)


def validate(data, hosts=()):
    if not isinstance(data, dict):
        raise Invalid()
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not 1 <= len(uris) <= 20:
        raise Invalid("invalid_redirect_uri")
    for uri in uris:
        host = redirect(uri).hostname
        if hosts and host not in hosts:
            raise Invalid("invalid_redirect_uri")
    name = data.get("client_name", "OAuth client")
    method = data.get("token_endpoint_auth_method", "client_secret_basic")
    grants = data.get("grant_types", GRANTS)
    if (not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > 128
            or method not in METHODS or not isinstance(grants, list) or not 1 <= len(grants) <= 2
            or "authorization_code" not in grants or not all(g in GRANTS for g in grants)
            or data.get("response_types", ["code"]) != ["code"]):
        raise Invalid()
    for key in ("client_uri", "logo_uri"):
        if key in data and data[key] != "":
            try:
                checked_url(data[key])
            except ValueError:
                raise Invalid() from None
    return {"name": name, "redirect_uris": uris, "token_endpoint_auth_method": method,
                "scope": validate_scope(data.get("scope", "mcp offline_access")),
                "response_types": ["code"], "grant_types": grants,
                "client_uri": data.get("client_uri", ""), "logo_uri": data.get("logo_uri", "")}


def describe(row):
    return {"id": row.id, "client_id": row.client_id, "client_name": row.name, "client_uri": row.client_uri,
                "logo_uri": row.logo_uri, "kind": row.kind, "disabled": row.disabled, "redirect_uris": row.redirect_uris,
                "token_endpoint_auth_method": row.token_endpoint_auth_method, "scope": row.scope,
                "response_types": row.response_types, "grant_types": row.grant_types}


async def register(session, data, settings, owner=None):
    kind = "preregistered" if owner else "dcr"
    fields = validate(data, () if owner else settings["mcp_oauth_dcr_allowed_redirect_hosts"])
    if not owner and await session.scalar(select(func.count()).where(Client.kind == "dcr")) >= 10000:
        raise Invalid()
    secret = secrets.token_urlsafe(48) if fields["token_endpoint_auth_method"] != "none" else None
    row = Client(**fields, client_id="mmgc_" + secrets.token_urlsafe(32), created_by=owner, kind=kind,
                 client_secret_hash=digest(secret) if secret else None)
    session.add(row)
    await session.flush()
    result = describe(row)
    if secret:
        result.update(client_secret=secret, client_secret_expires_at=0)
    return result


async def fetch_document(url):
    async with asyncio.timeout(6), httpx.AsyncClient(
        transport=OAuthHTTPTransport(), timeout=4, trust_env=False, follow_redirects=False,
    ) as http, http.stream("GET", url, headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                          extensions={"oauth_public_only": True, "cimd": True}) as response:
        if (response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity"
                or response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
            raise Invalid()
        body = bytearray()
        async for chunk in response.aiter_raw(chunk_size=5121):
            if len(body) + len(chunk) > 5120:
                raise Invalid()
            body.extend(chunk)
        cache = response.headers.get("cache-control", "").lower()
        match = re.search(r"(?:^|,\s*)max-age=(\d{1,10})(?:,|$)", cache)
        ttl = 0 if "no-store" in cache or "no-cache" in cache else min(3600, int(match[1]) if match else 300)
        return json.loads(body), ttl


async def cimd(state, url):
    try:
        if len(url) > 512 or "?" in url:
            raise Invalid()
        checked_url(url)
        metadata_url(url)
        cache = getattr(state, "cimd_cache", None)
        if cache is None:
            state.cimd_cache = cache = {}
        if url in cache and cache[url][0] > time.monotonic():
            return cache[url][1]
        data, ttl = await fetch_document(url)
        if not isinstance(data, dict) or data.get("client_id") != url or not data.get("client_name"):
            raise Invalid()
        offers = data.get("token_endpoint_auth_methods_supported", [])
        if not isinstance(offers, list) or "none" not in [*offers, data.get("token_endpoint_auth_method")]:
            raise Invalid()
        fields = validate(data | {"token_endpoint_auth_method": "none"})
        fields["client_name"] = fields.pop("name")
        result = dict(fields, kind="cimd", client_id=url, client_host=urlsplit(url).hostname)
        if ttl:
            if len(cache) >= 256:
                del cache[next(iter(cache))]
            cache[url] = time.monotonic() + ttl, result
        return result
    except (ValueError, httpx.HTTPError, GatewayError, TimeoutError, RecursionError, OSError):
        raise Invalid("invalid_client") from None
