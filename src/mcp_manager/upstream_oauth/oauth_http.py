"""Route public OAuth requests without trusting destinations from remote metadata."""
import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

from ..core.errors import GatewayError
from ..network.outbound import OutboundTransport

# Fixed Hugging Face endpoints can use domain-policy proxies with TLS verification.
# Never apply this route to arbitrary hosts or paths supplied by OAuth metadata.
_HF_PROXY_REQUESTS = {
    ("GET", b"/mcp"),
    ("GET", b"/.well-known/oauth-protected-resource"),
    ("GET", b"/.well-known/oauth-protected-resource/mcp"),
    ("GET", b"/.well-known/oauth-authorization-server"),
    ("GET", b"/.well-known/openid-configuration"),
    ("POST", b"/oauth/register"),
    ("POST", b"/oauth/token"),
}


def _hugging_face_proxy_request(request):
    url = request.url
    return (url.scheme == "https" and url.host == "huggingface.co" and url.port in {None, 443}
            and not url.userinfo and (request.method, url.raw_path.split(b"?", 1)[0]) in _HF_PROXY_REQUESTS)


def _approved_domain_proxy_request(request, config, proxy):
    url = request.url
    return (config.get("oauth_domain_connect") and urlsplit(proxy).scheme in {"http", "https"}
            and url.scheme == "https" and url.port in {None, 443} and not url.userinfo
            and url.raw_host.decode("ascii").rstrip(".") in config["oauth_domain_hosts"])


async def resolve_addresses(host, port, timeout):
    try:
        records = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM),
            timeout=timeout,
        )
    except (OSError, TimeoutError):
        raise httpx.ConnectError("OAuth endpoint DNS resolution failed") from None
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    if not addresses or any(not ipaddress.ip_address(value).is_global for value in addresses):
        raise GatewayError("oauth_metadata_invalid", "Public OAuth metadata cannot access private network addresses")
    return addresses


class OAuthHTTPTransport(httpx.AsyncBaseTransport):
    """Keep Host/TLS identity while preventing DNS rebinding into private networks."""

    def __init__(self):
        # Pinned IPs can belong to multiple TLS hosts: never reuse across identities.
        self.inner = OutboundTransport(limits=httpx.Limits(max_keepalive_connections=0))

    async def handle_async_request(self, request):
        if not request.extensions.get("oauth_public_only"):
            return await self.inner.handle_async_request(request)

        route_url = str(request.url)
        config, routing = await self.inner.resolve_route(route_url)
        proxy = routing.get("proxy")
        if request.extensions.get("cimd") and config["ssl_verify"] == "insecure":
            raise httpx.ConnectError("CIMD requires verified HTTPS")
        # CIMD may use the proxy like other OAuth metadata: admin-approved
        # domains let the proxy resolve (egress that cannot reach the
        # client's metadata host), everything else keeps the pinned-IP
        # route below. TLS verification is required either way.
        if (proxy and config["ssl_verify"] != "insecure"
                and (_hugging_face_proxy_request(request) or _approved_domain_proxy_request(request, config, proxy))):
            return await self.inner.send_on_route(request, route_url, config, routing)

        host = request.url.host
        timeout = request.extensions.get("timeout", {}).get("connect")
        addresses = await resolve_addresses(host, request.url.port or 443, timeout or 8)
        for index, address in enumerate(addresses):
            pinned = httpx.Request(
                request.method, request.url.copy_with(host=address),
                headers=request.headers, stream=request.stream,
                extensions=request.extensions | {"sni_hostname": host, "outbound_original_url": route_url},
            )
            try:
                return await self.inner.send_on_route(pinned, route_url, config, routing)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                # Only connection establishment failures precede sending any POST bytes.
                if index == len(addresses) - 1:
                    raise
        raise httpx.ConnectError("OAuth endpoint DNS resolution failed")

    async def aclose(self):
        await self.inner.aclose()
