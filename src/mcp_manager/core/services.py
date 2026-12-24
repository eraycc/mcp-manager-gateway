"""Service identity, ownership, runtime specifications and status defaults."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

FAILURE_DEFAULTS = {
    "runtime_status": "stopped",
    "startup_failure_count": 0,
    "last_startup_error_code": None,
    "last_startup_error": None,
    "last_startup_failure_at": None,
    "failure_scope": "global",
    "last_refresh_error_code": None,
    "last_refresh_error": None,
    "last_refresh_failure_at": None,
    "failed_gateway_names": [],
    "cache_stale": False,
}


@dataclass(frozen=True)
class ServerSpec:
    id: str
    transport: str
    config: dict
    mode: str = "lazy"
    isolation: str = "service"
    revision: int = 1
    credential_scope: str = ""
    credential_owner: str = ""
    credential_epoch: int | None = None
    name: str = ""


def catalog_owner(isolation: str, user_id: str | None) -> str:
    """Return the canonical catalog/runtime owner for an isolation policy."""
    return user_id or "anonymous" if isolation == "user" else "service"


def slug_base(name):
    """Build the stable, human-readable base used for generated service slugs."""
    value = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    return (value or "mcp")[:64].rstrip("-") or "mcp"


def validate_slug(slug):
    if not isinstance(slug, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", slug) or "__" in slug:
        raise ValueError("Slug must contain 1–64 ASCII letters, digits, hyphens or single underscores")


def alias(slug, name):
    result = slug + "__" + name
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", result):
        return result
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", result)
    return safe[:47] + "_" + hashlib.sha256(result.encode()).hexdigest()[:16]
