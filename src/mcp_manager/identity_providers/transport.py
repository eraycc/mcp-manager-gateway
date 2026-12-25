"""Bounded outbound requests with pinned public IPs and verified TLS."""
import asyncio
import ipaddress
import json
import zlib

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
                    encoding = response.headers.get("content-encoding", "identity").strip().lower()
                    if response.status_code != 200:
                        raise ExchangeError(f"http_{response.status_code}")
                    if encoding not in ("identity", "gzip", "deflate"):
                        raise ExchangeError("encoding_" + encoding[:32])
                    if not (mime == "application/json" or mime.endswith("+json")
                            or (wechat and mime == "text/plain")):
                        raise ExchangeError("mime_" + (mime[:48] or "none"))
                    raw = bytearray()
                    async for chunk in response.aiter_raw():
                        if len(raw) + len(chunk) > 262144:
                            raise ExchangeError("too_large")
                        raw.extend(chunk)
                    # Some edges (Telegram's JWKS) gzip despite identity.
                    # Decompress with a hard cap so a hostile endpoint cannot
                    # expand a small payload into unbounded memory.
                    if encoding in ("gzip", "deflate"):
                        wbits = 31 if encoding == "gzip" else zlib.MAX_WBITS
                        raw = zlib.decompressobj(wbits).decompress(bytes(raw), 262145)
                    if len(raw) > 262144:
                        raise ExchangeError("too_large")
                    value = json.loads(raw)
                    if not isinstance(value, (dict, list)):
                        raise ExchangeError("not_json_object")
                    return value
                finally:
                    await response.aclose()
    except ExchangeError:
        raise
    except (GatewayError, httpx.HTTPError, OSError, ValueError, TypeError, RecursionError, TimeoutError) as exc:
        raise ExchangeError("transport_" + type(exc).__name__) from None
