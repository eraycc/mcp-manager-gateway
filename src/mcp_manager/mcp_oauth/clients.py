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
from ..database import get_setting
from ..persistence.mcp_oauth import Client
from ..upstream_oauth.oauth_config import metadata_url
from ..upstream_oauth.oauth_http import OAuthHTTPTransport
from .policy import LOOPBACK, METHODS, SCOPES, checked_url, digest

DCR_LIMIT = 10000
DELETED_KINDS = {"dcr": "dcr_deleted", "preregistered": "pre_deleted"}
# Older SQLite databases may contain the long preregistered tombstone.
HIDDEN_KINDS = (*DELETED_KINDS.values(), "preregistered_deleted")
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
    if not isinstance(grants, list) or not 1 <= len(grants) <= 10 or not all(
            isinstance(g, str) and len(g) <= 128 for g in grants):
        raise Invalid()
    # Clients may advertise grant types MMG does not implement (ChatGPT lists
    # a jwt-bearer grant); grant the supported subset instead of rejecting
    # the whole client.
    grants = [g for g in GRANTS if g in grants]
    if (not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > 128
            or method not in METHODS or "authorization_code" not in grants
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


async def admit_dcr(session, data, settings):
    """Apply the same current policy to new, restored and cached registrations."""
    fields = validate(data, settings["mcp_oauth_dcr_allowed_redirect_hosts"])
    if await session.scalar(select(func.count()).where(Client.kind == "dcr")) >= DCR_LIMIT:
        raise Invalid()
    return fields


async def register(session, data, settings, owner=None):
    kind = "preregistered" if owner else "dcr"
    fields = validate(data) if owner else await admit_dcr(session, data, settings)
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


def document_fields(data, url):
    """Validate a CIMD document for exactly this client_id URL."""
    if not isinstance(data, dict) or data.get("client_id") != url or not data.get("client_name"):
        raise Invalid()
    offers = data.get("token_endpoint_auth_methods_supported", [])
    if not isinstance(offers, list) or "none" not in [*offers, data.get("token_endpoint_auth_method")]:
        raise Invalid()
    fields = validate(data | {"token_endpoint_auth_method": "none"})
    fields["client_name"] = fields.pop("name")
    return dict(fields, kind="cimd", client_id=url, client_host=urlsplit(url).hostname)


async def pinned_documents(state):
    """Admin-pinned CIMD documents keyed by exact client_id URL.

    Deployments whose egress cannot reach a client's metadata host (IP
    blocks, mainland China) can pin the document in the settings UI
    instead of fetching it. Pinning is per client_id, never per domain:
    the URL is the client identity.
    """
    db = getattr(state, "db", None)
    if db is None:
        return {}
    managed = await get_setting(db, "mcp_oauth_cimd_pinned", {})
    if not isinstance(managed, dict):
        return {}
    return {url: (doc, "managed") for url, doc in managed.items()}


async def cimd(state, url):
    try:
        if len(url) > 512 or "?" in url:
            raise Invalid()
        checked_url(url)
        metadata_url(url)
        pinned = (await pinned_documents(state)).get(url, (None, None))[0]
        if pinned is not None:
            # A pinned-but-invalid document fails closed below; never fall
            # back to fetching a different document than the admin pinned.
            data, ttl = pinned, 0
        else:
            cache = getattr(state, "cimd_cache", None)
            if cache is None:
                state.cimd_cache = cache = {}
            if url in cache and cache[url][0] > time.monotonic():
                return cache[url][1]
            data, ttl = await fetch_document(url)
        result = document_fields(data, url)
        if ttl:
            if len(cache) >= 256:
                del cache[next(iter(cache))]
            cache[url] = time.monotonic() + ttl, result
        return result
    except (ValueError, httpx.HTTPError, GatewayError, TimeoutError, RecursionError, OSError):
        raise Invalid("invalid_client") from None
