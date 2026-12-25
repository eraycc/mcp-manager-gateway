"""Shared request bounds, audit fields and OAuth protocol errors."""
import json
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from ..identity.identity import _rate_limiter, _request_ip
from .clients import Invalid
from .policy import digest


def _https_ok(request):
    if request.url.scheme == "https":
        return True
    config = request.app.state.config
    if config.mcp_oauth_development and request.url.hostname in {"localhost", "127.0.0.1", "::1"}:
        return True
    # Behind a TLS-terminating proxy the app sees plain http when the proxy
    # omits X-Forwarded-Proto. PUBLIC_URL is the operator-declared canonical
    # origin (the issuer is already derived from it, never from Host), so a
    # request for that host is the public HTTPS endpoint even if the
    # internal hop is http. A foreign Host over http is still rejected.
    public = urlsplit(config.public_url)
    return public.scheme == "https" and request.url.hostname == public.hostname


class OAuthRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def dispatch(request):
            if request.url.path.startswith("/oauth/") and not _https_ok(request):
                raise HTTPException(400, "HTTPS required")
            try:
                response = await handler(request)
            except Invalid as exc:
                basic = exc.code == "invalid_client" and "authorization" in request.headers
                response = JSONResponse({"error": exc.code}, status_code=401 if basic else 400,
                                        headers={"WWW-Authenticate": "Basic"} if basic else {})
            response.headers.update({"Cache-Control": "no-store", "Pragma": "no-cache",
                                     "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})
            return response

        return dispatch


async def audit(request, action, user=None, **details):
    await request.app.state.logs.audit("mcp_oauth." + action, user, details, target_type="mcp_oauth")


async def limit(request, client=None):
    endpoint = request.url.path
    bucket = ("mcp_oauth", endpoint)
    limiter = _rate_limiter(request)
    if client is None:
        await limiter.check((*bucket, "ip", _request_ip(request)), 20 if endpoint == "/oauth/register" else 120,
                            60, consume=True)
    else:
        await limiter.check((*bucket, "client", digest(client)), 240, 60, consume=True)


async def body(request):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "JSON required")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 49152:
            raise HTTPException(413, "Request too large")
        raw.extend(chunk)
    try:
        values = json.loads(raw)
        if not isinstance(values, dict):
            raise Invalid("invalid_request")
        return values
    except (ValueError, RecursionError):
        raise Invalid("invalid_request") from None
