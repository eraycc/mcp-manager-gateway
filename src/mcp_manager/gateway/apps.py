"""Project UI resources without probing servers or exposing arbitrary read routes."""
import base64
import hashlib
import hmac
import json

from ..core.errors import GatewayError
from ..core.interaction import MIME

PREFIX = "ui://mmg/"


def ui_uri(value):
    return isinstance(value, str) and value.startswith("ui://") and len(value) <= 8192


def project_uri(uri, server_id, scope, secret):
    if not ui_uri(uri):
        raise GatewayError("invalid_ui", "Invalid MCP App resource URI")
    key = base64.urlsafe_b64encode(uri.encode()).rstrip(b"=").decode()
    message = json.dumps([server_id, scope, key], ensure_ascii=False, separators=(",", ":")).encode()
    mac = hmac.digest(secret.encode(), message, hashlib.sha256).hex()
    return f"{PREFIX}{server_id}/{mac}/{key}"


def resolve_uri(uri, server_id, scope, secret):
    try:
        key = uri.rsplit("/", 1)[1]
        if len(key) > 44000:
            raise ValueError
        raw = base64.b64decode(key + "=" * (-len(key) % 4), altchars=b"-_", validate=True).decode()
        if ui_uri(raw) and uri.isascii() and hmac.compare_digest(uri, project_uri(raw, server_id, scope, secret)):
            return raw
    except (ValueError, IndexError):
        pass
    raise GatewayError("invalid_ui", "Unknown or stale MCP App resource")


def project_tool(tool, project):
    meta = dict(tool.get("_meta") or {})
    ui = dict(meta.get("ui") or {}) if isinstance(meta.get("ui"), dict) else {}
    legacy = meta.pop("ui/resourceUri", None)
    uri = ui.get("resourceUri", legacy)
    if not project or (legacy and legacy != uri) or (uri is not None and not ui_uri(uri)):
        meta.pop("ui", None)
        meta.pop("openai/outputTemplate", None)
    elif uri:
        external = project(uri)
        meta["ui"] = dict(ui, resourceUri=external)
        if legacy:
            meta["ui/resourceUri"] = external
        if meta.get("openai/outputTemplate") == uri:
            meta["openai/outputTemplate"] = external
    return dict(tool, _meta=meta or None)


def app_content(result, external, original):
    contents = result.get("contents", [])
    if len(contents) != 1 or str(contents[0].get("uri")) != original or contents[0].get("mimeType") != MIME:
        raise GatewayError("invalid_ui", "MCP App returned a different resource or unsupported MIME type")
    return dict(result, contents=[dict(contents[0], uri=external)])
