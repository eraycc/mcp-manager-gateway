"""Shared limits and audit fields for browser sign-in."""
import json

from fastapi import HTTPException
from fastapi.routing import APIRoute

from ..identity.identity import _rate_limiter, _request_ip


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        route = super().get_route_handler()

        async def handle(request):
            response = await route(request)
            response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                     "X-Frame-Options": "DENY"})
            return response

        return handle


async def payload(request, optional=False):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 65536:
            raise HTTPException(413, "Request too large")
        raw.extend(chunk)
    if optional and not raw:
        return {}
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "JSON required")
    try:
        result = json.loads(raw)
        if isinstance(result, dict):
            return result
    except (ValueError, RecursionError):
        pass
    raise HTTPException(422, "Invalid JSON")


async def limit(request, action, slug=""):
    rates = _rate_limiter(request)
    ip = _request_ip(request)
    await rates.check(("idp", action, ip), 60, 60, consume=True)
    await rates.check(("idp", action, ip, slug[:48]), 15, 60, consume=True)


async def audit(request, action, slug, actor=None, **details):
    await request.app.state.logs.audit("identity.oauth_" + action, actor, {"slug": slug, **details},
                                       target_type="identity_provider")
