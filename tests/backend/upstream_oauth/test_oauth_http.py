"""OAuth metadata DNS checks pin the actual connection and retain TLS identity."""
import asyncio
import socket

import httpx
import pytest

from mcp_manager.core.errors import GatewayError
from mcp_manager.network import outbound
from mcp_manager.upstream_oauth import oauth_http


@pytest.mark.parametrize("addresses", [["127.0.0.1"], ["192.168.0.5"], ["::1"], ["8.8.8.8", "10.0.0.1"]])
async def test_public_metadata_rejects_private_or_mixed_dns(monkeypatch, addresses):
    async def resolve(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", resolve)
    with pytest.raises(GatewayError) as error:
        await oauth_http.resolve_addresses("metadata.example.com", 443, 1)
    assert error.value.code == "oauth_metadata_invalid"


async def test_dns_is_pinned_without_losing_host_or_certificate_identity(monkeypatch):
    transport = oauth_http.OAuthHTTPTransport()
    calls = []

    async def resolve(*args):
        return ["8.8.8.8"]

    async def send(request, route_url, config, routing):
        calls.append(request)
        return httpx.Response(200, json={})

    monkeypatch.setattr(oauth_http, "resolve_addresses", resolve)
    monkeypatch.setattr(transport.inner, "send_on_route", send)
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://metadata.example.com/path", extensions={"oauth_public_only": True})
        assert calls[0].url.host == "8.8.8.8"
        assert calls[0].headers["host"] == "metadata.example.com"
        assert calls[0].extensions["sni_hostname"] == "metadata.example.com"
    finally:
        await transport.aclose()


async def test_multi_address_fallback_is_limited_to_connection_establishment(monkeypatch):
    transport = oauth_http.OAuthHTTPTransport()
    calls = []

    async def resolve(*args):
        return ["8.8.8.8", "1.1.1.1"]

    async def send(request, route_url, config, routing):
        calls.append(request.url.host)
        if len(calls) == 1:
            raise httpx.ConnectError("unreachable")
        return httpx.Response(200, json={})

    monkeypatch.setattr(oauth_http, "resolve_addresses", resolve)
    monkeypatch.setattr(transport.inner, "send_on_route", send)
    async with httpx.AsyncClient(transport=transport) as client:
        await client.post("https://auth.example.com/register", json={}, extensions={"oauth_public_only": True})
    assert calls == ["8.8.8.8", "1.1.1.1"]


@pytest.mark.parametrize(("url", "proxy", "verify"), [
    ("https://huggingface.co/mcp?login", False, "default"),
    ("https://huggingface.co/mcp?login", True, "insecure"),
    ("https://huggingface.co:8443/mcp?login", True, "default"),
    ("https://huggingface.co/other", True, "default"),
    ("https://other.example/mcp?login", True, "default"),
])
async def test_domain_proxy_route_keeps_dns_validation_outside_verified_hugging_face_endpoints(
        monkeypatch, url, proxy, verify):
    transport = oauth_http.OAuthHTTPTransport()

    async def route(url):
        return {"ssl_verify": verify}, {"proxy": "http://proxy.example"} if proxy else {}

    async def private_dns(*args):
        raise GatewayError("oauth_metadata_invalid", "private address rejected")

    async def send(*args):
        pytest.fail("unvalidated request reached the proxy")

    monkeypatch.setattr(transport.inner, "resolve_route", route)
    monkeypatch.setattr(transport.inner, "send_on_route", send)
    monkeypatch.setattr(oauth_http, "resolve_addresses", private_dns)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(GatewayError, match="private address rejected"):
            await client.get(url, extensions={"oauth_public_only": True})


@pytest.mark.parametrize(("mode", "enabled", "url", "proxy", "verify", "bypass", "by_domain"), [
    ("manual", True, "https://auth.example.com/token", "http", "default", False, True),
    ("env", True, "https://auth.example.com/token", "https", "default", False, True),
    ("manual", False, "https://auth.example.com/token", "http", "default", False, False),
    ("manual", True, "https://auth.example.com/token", "http", "insecure", False, False),
    ("manual", True, "https://auth.example.com/token", "socks5", "default", False, False),
    ("env", True, "https://auth.example.com/token", "http", "default", True, False),
    ("manual", True, "https://sub.auth.example.com/token", "http", "default", False, False),
    ("manual", True, "https://auth.example.com:8443/token", "http", "default", False, False),
])
async def test_oauth_domain_proxy_opt_in(monkeypatch, mode, enabled, url, proxy, verify, bypass, by_domain):
    config = outbound.normalize_config({
        "enabled": True, "mode": mode, "host": "proxy.example.com", "scheme": proxy, "ssl_verify": verify,
    }) | {"oauth_domain_connect": enabled, "oauth_domain_hosts": ["auth.example.com"]}
    env = {"https": proxy + "://proxy.example.com:8080", "no": "auth.example.com" if bypass else ""}
    monkeypatch.setattr(outbound, "getproxies_environment", lambda: env)

    async def load():
        return config

    async def resolve(*args):
        assert not by_domain, "approved domain needed local DNS"
        return ["8.8.8.8"]

    async def send(request, route_url, config, routing):
        assert request.url.host == ("auth.example.com" if by_domain else "8.8.8.8")
        assert bool(routing.get("proxy")) is not bypass
        return httpx.Response(200)

    transport = oauth_http.OAuthHTTPTransport()
    monkeypatch.setattr(transport.inner, "loader", load)
    monkeypatch.setattr(transport.inner, "send_on_route", send)
    monkeypatch.setattr(oauth_http, "resolve_addresses", resolve)
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.post(url, extensions={"oauth_public_only": True})
    assert response.status_code == 200


@pytest.mark.parametrize("register", [False, True])
async def test_metadata_total_deadline_preserves_registration_unknown_outcome(monkeypatch, register):
    from mcp_manager.upstream_oauth import oauth_discovery

    async def handle(request):
        await asyncio.sleep(.1)
        return httpx.Response(200, json={})

    monkeypatch.setattr(oauth_discovery, "REQUEST_TIMEOUT", .01)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        expected = GatewayError if register else oauth_discovery.Unavailable
        with pytest.raises(expected) as error:
            await oauth_discovery.json_request(client, "https://auth.test/meta", "https://mcp.test/mcp",
                                               data={} if register else None)
    if register:
        assert error.value.code == "oauth_registration_unknown"


@pytest.mark.parametrize(("hosts", "by_domain"), [
    (["chatgpt.com"], True),   # admin-approved domain: proxy resolves, no local DNS
    ([], False),               # unapproved: pinned-IP route, proxy must not break CIMD
])
async def test_cimd_fetch_uses_approved_domain_proxy(monkeypatch, hosts, by_domain):
    """CIMD documents may be fetched through the outbound proxy.

    Servers whose egress cannot reach a client's metadata host (Cloudflare
    IP blocks, mainland China) rely on the existing OAuth-domain proxy
    allowlist; TLS verification stays on either way.
    """
    config = outbound.normalize_config({
        "enabled": True, "mode": "manual", "host": "proxy.example.com", "scheme": "http",
    }) | {"oauth_domain_connect": bool(hosts), "oauth_domain_hosts": hosts}

    async def load():
        return config

    async def resolve(*args):
        assert not by_domain, "approved domain needed local DNS"
        return ["8.8.8.8"]

    async def send(request, route_url, config, routing):
        assert request.url.host == ("chatgpt.com" if by_domain else "8.8.8.8")
        assert routing.get("proxy")
        return httpx.Response(200)

    transport = oauth_http.OAuthHTTPTransport()
    monkeypatch.setattr(transport.inner, "loader", load)
    monkeypatch.setattr(transport.inner, "send_on_route", send)
    monkeypatch.setattr(oauth_http, "resolve_addresses", resolve)
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get("https://chatgpt.com/oauth/client.json",
                                    extensions={"oauth_public_only": True, "cimd": True})
    assert response.status_code == 200
