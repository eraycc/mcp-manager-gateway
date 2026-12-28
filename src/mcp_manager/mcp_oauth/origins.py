"""MCP issuer classification. Only explicitly configured private origins may use HTTP."""
import ipaddress
from urllib.parse import urlsplit

from fastapi import HTTPException

PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


def _address_kind(host):
    if host == "localhost":
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_loopback:
        return "loopback"
    if any(ip in network for network in PRIVATE):
        return "lan"
    return None


def local_kind(url):
    return _address_kind(urlsplit(url).hostname)


def validate_origin(value, checked_url):
    try:
        parts = urlsplit(value)
        if (len(value) > 500 or not value.isascii() or parts.path not in ("", "/")
                or any(c in value for c in "?#%\\") or any(ord(c) <= 32 or ord(c) == 127 for c in value)
                or parts.scheme not in ("https", "http") or parts.username is not None
                or parts.netloc.endswith(":") or parts.port == 0):
            raise ValueError
        if not _address_kind(parts.hostname):
            checked_url(value)
    except (TypeError, ValueError):
        raise HTTPException(422, "PUBLIC_URL must be an HTTPS origin or a loopback/private IP origin") from None
    return value.removesuffix("/")


def transport_allowed(request):
    # Only the ASGI server processes forwarding headers from trusted proxies.
    # Never infer transport security from the Host header.
    try:
        origin = urlsplit(request.app.state.config.public_url)
        kind = _address_kind(origin.hostname)
        if not kind:
            return request.url.scheme == "https"
        peer = _address_kind(request.client.host) if request.client else None
        if not peer or (kind == "loopback" and peer != "loopback"):
            return False
        default_port = 443 if origin.scheme == "https" else 80
        return (request.url.scheme == origin.scheme and request.url.hostname == origin.hostname
                and (request.url.port or default_port) == (origin.port or default_port))
    except ValueError:
        return False
