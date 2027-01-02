"""Per-call schema handoff to HTTP transports; SDK owns protocol header encoding."""
import json
from contextvars import ContextVar

from mcp.shared.inbound import find_invalid_x_mcp_header, mcp_param_headers, x_mcp_header_map

from ..core.errors import GatewayError

# A mutable holder lets the dispatch authorizer replace a schema after startup.
tool_context = ContextVar("mmg_tool_context", default=None)


def bridge_options():
    from .interactions import PROXY_MIDDLEWARE
    return {"middleware": PROXY_MIDDLEWARE}


def single_dispatch_method(client, method):
    # Client.call_tool in SDK 2.4 can re-list and resend on HEADER_MISMATCH.
    # A gateway must return that error to its caller. The public session API
    # still mirrors cached headers and validates results, without replay.
    if method in {"call_tool", "get_prompt", "read_resource"}:
        return getattr(getattr(client, "session", client), method)
    return getattr(client, method)


def validate_header_schema(schema):
    reason = find_invalid_x_mcp_header(schema)
    if reason is not None:
        raise GatewayError("invalid_arguments", "Invalid x-mcp-header annotation: " + reason)


async def mirror_tool_headers(request):
    context = tool_context.get()
    if not context or request.method != "POST":
        return
    version = request.headers.get("MCP-Protocol-Version", "")
    if version < "2026-07-28":
        return
    data = json.loads(request.content)
    if data.get("method") != "tools/call":
        return
    params = data.get("params") or {}
    if params.get("name") != context["name"]:
        return
    schema = context["tool"].get("inputSchema", {})
    validate_header_schema(schema)
    headers = mcp_param_headers(x_mcp_header_map(schema), params.get("arguments") or {})
    # Mutate only this request. Shared connection defaults must never carry call arguments.
    request.headers.update(headers)
