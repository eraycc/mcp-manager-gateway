"""One bounded diagnostic event per explicit read. No bodies or argument values."""
import asyncio
import base64
import binascii
import logging
import re
import time
from contextlib import asynccontextmanager

from ..core.errors import GatewayError


def safe_uri(value):
    """Keep resource addresses intact except for explicitly credential-bearing components."""
    from urllib.parse import unquote_plus

    def parameter(match):
        key = unquote_plus(match[2]).casefold().replace("-", "_")
        if key in {"token", "access_token", "refresh_token", "id_token", "api_key", "apikey", "password",
                   "secret", "client_secret", "authorization", "signature", "sig", "x_amz_signature",
                   "x_goog_signature", "x_amz_security_token"}:
            return match[1] + match[2] + "=[REDACTED]"
        return match[0]

    value = re.sub(r"(://[^/?#:@]*:)[^/?#@]*@", r"\1[REDACTED]@", value[:8192])
    # Keep ordinary projected URLs byte-for-byte. The encoded origin can itself contain a credential.
    parts = value.split("/", 5)
    if len(parts) == 6 and parts[0] == "skill:" and parts[3]:
        try:
            origin = base64.urlsafe_b64decode(parts[3] + "=" * (-len(parts[3]) % 4)).decode()
        except (binascii.Error, ValueError):
            origin = ""
        if "://" in origin and safe_uri(origin) != origin:
            parts[3] = "[REDACTED]"
            value = "/".join(parts)
    return re.sub(r"([?&#;])([^=&#;?]+)=([^&#;]*)", parameter, value)[:8192]


class ResourceCall:
    def __init__(self, user, token, *, source, method, kind, uri="", name=""):
        self.event = {
            "user_id": user.id if user else None, "username": user.username if user else "anonymous",
            "token_id": token.id if token else None, "token_name": token.name if token else "",
            "source": source, "method": method, "call_kind": kind, "status": "running",
            "resource_uri": safe_uri(uri) or None, "target_name": safe_uri(name)[:256] or None,
        }

    def target(self, row, *, kind=None, name=None):
        self.event.update(mcp_id=row.id, mcp_name=row.name)
        if kind:
            self.event["call_kind"] = kind
        if name:
            self.event["target_name"] = safe_uri(name)[:256]

    def upstream(self, uri):
        self.event["upstream_uri"] = safe_uri(uri)

    def template(self, row, item):
        self.target(row, kind="template", name=item["name"])
        self.event["uri_template"] = safe_uri(item["uriTemplate"])

    def response(self, value):
        if value.get("resultType") == "input_required":
            self.event["status"] = "input_required"
            return
        if "messages" in value:
            summary = {"messages": len(value["messages"])}
        elif "contents" in value:
            items = value["contents"]
            summary = {"contents": len(items), "binary_items": sum("blob" in i for i in items),
                       "text_chars": sum(len(i.get("text") or "") for i in items)}
            if self.event["call_kind"] == "skill" and isinstance(value.get("skill"), dict):
                summary["verified"] = value["skill"].get("verified") is True
        else:
            summary = {"text_chars": len(value.get("text", "")), "truncated": value.get("truncated", False),
                       "verified": value.get("verified")}
        self.event["response_summary"] = summary


@asynccontextmanager
async def resource_call(store, user, token, **metadata):
    call = ResourceCall(user, token, **metadata)
    event = call.event
    started = time.monotonic()
    async with store.gate.async_operation():
        event["id"] = await store.append(event)
        try:
            yield call
        except asyncio.CancelledError:
            event.update(status="cancelled", error_code="cancelled")
            raise
        except Exception as exc:
            code = exc.code if isinstance(exc, GatewayError) else "invalid_request" if isinstance(
                exc, ValueError) else "request_failed"
            # Downstream messages can echo the document, arguments or a signed URL.
            category = type(exc).__name__
            if isinstance(exc, GatewayError) and code in {"startup_failed", "connection_error"}:
                for label in ("ConnectError", "ConnectTimeout", "ReadTimeout", "ProxyError", "SSLError"):
                    if label in str(exc):
                        category = label
                        break
            event.update(status="outcome_unknown" if code == "outcome_unknown" else "gateway_error",
                         error_code=code, error_type=category)
            raise
        else:
            if event.get("status") != "input_required":
                event["status"] = "success"
        finally:
            event["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
            try:
                await asyncio.shield(store.append(event))
            except Exception:
                logging.getLogger(__name__).exception("Final resource log write failed")
