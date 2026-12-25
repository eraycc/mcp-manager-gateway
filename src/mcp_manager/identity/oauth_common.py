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
    value = state.config.public_url
    try:
        parsed = checked_url(value)
        if (len(value) > 500 or parsed.path not in ("", "/") or "?" in value
                or (parsed.hostname in LOOPBACK and not getattr(state.config, "mcp_oauth_development", False))):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "OAuth requires a public HTTPS origin in PUBLIC_URL") from None
    return value.removesuffix("/")
