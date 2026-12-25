"""Bounded outbound requests with pinned public IPs and verified TLS."""
import asyncio
import ipaddress
import json

import httpx

from ..core.errors import GatewayError
from ..upstream_oauth.oauth_http import resolve_addresses
from .platforms import public_url


class ExchangeError(ValueError):
    pass


async def request_json(url, *, data=None, params=None, headers=None, wechat=False):
    # Use the transport directly. The high-level HTTPX client logs full URLs,
    # including query credentials required by the WeChat website API.
    try:
        public_url(url)
        target = httpx.URL(url)
        async with asyncio.timeout(10):
            addresses = await resolve_addresses(target.host, target.port or 443, 4)
            if any(ipaddress.ip_address(ip).is_multicast for ip in addresses):
                raise ExchangeError
            request = httpx.Request(
                "POST" if data is not None else "GET", target, params=params, data=data,
                headers={"Accept": "application/json", "Accept-Encoding": "identity",
                         "User-Agent": "MCP-Manager"} | (headers or {}),
            )
            request.url = request.url.copy_with(host=addresses[0])
            request.extensions["sni_hostname"] = target.host
            async with httpx.AsyncHTTPTransport(trust_env=False) as transport:
                response = await transport.handle_async_request(request)
                try:
                    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if (response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity"
                            or not (mime == "application/json" or mime.endswith("+json")
                                    or (wechat and mime == "text/plain"))):
                        raise ExchangeError
                    raw = bytearray()
                    async for chunk in response.aiter_raw():
                        if len(raw) + len(chunk) > 262144:
                            raise ExchangeError
                        raw.extend(chunk)
                    value = json.loads(raw)
                    if not isinstance(value, (dict, list)):
                        raise ExchangeError
                    return value
                finally:
                    await response.aclose()
    except (GatewayError, httpx.HTTPError, OSError, ValueError, TypeError, RecursionError, TimeoutError):
        raise ExchangeError from None
