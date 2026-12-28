"""Canonical public origin and opaque identifiers shared by OAuth roles."""
import hashlib
import ipaddress
import re
from urllib.parse import urlsplit

from fastapi import HTTPException

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def valid_host(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        return False
    if value in LOOPBACK:
        return True
    try:
        address = ipaddress.ip_address(value)
        return address.is_global and not address.is_multicast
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
    """Validate the configured MMG return origin separately from outbound provider URLs."""
    value = state.config.public_url
    try:
        if (not isinstance(value, str) or len(value) > 500 or not value.isascii()
                or any(c in value for c in "?#%\\") or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
            raise ValueError
        parsed = urlsplit(value)
        host = parsed.hostname
        if (parsed.scheme not in {"http", "https"} or not host or parsed.username is not None
                or parsed.path not in ("", "/") or parsed.port == 0 or parsed.netloc.endswith(":")):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if len(host) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                          for label in host.split(".")):
                raise ValueError from None
        else:
            if address.is_unspecified or address.is_multicast:
                raise ValueError
    except ValueError:
        raise HTTPException(422, "PUBLIC_URL must be an HTTP or HTTPS origin without a path") from None
    return value.removesuffix("/")
