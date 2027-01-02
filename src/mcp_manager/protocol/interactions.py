"""Proxy features are stamped after the SDK has added its connection metadata."""
from dataclasses import replace
from urllib.parse import urlsplit

from mcp import types

from ..core.interaction import CAPABILITIES, MIME, UI, Features, current_exchange


async def proxy_capabilities(message, call_next):
    exchange = current_exchange.get()
    profile = exchange.features if exchange else Features()
    # Catalog refresh needs the superset. Projection to a host happens after authorization.
    listing = message.method in ("tools/list", "resources/list")
    business = message.method in ("tools/call", "resources/read", "prompts/get")
    if message.method == "initialize":
        caps = dict(message.params.get("capabilities", {}))
    elif CAPABILITIES in message.meta:
        caps = dict(message.meta[CAPABILITIES])
    else:
        return await call_next(message)
    extensions = dict(caps.get("extensions") or {})
    if profile.apps or (listing and exchange is None) or message.method == "initialize":
        extensions[UI] = {"mimeTypes": [MIME]}
    if extensions:
        caps["extensions"] = extensions
    if business and profile.modes:
        caps["elicitation"] = profile.elicitation()
    elif message.method != "initialize":
        caps.pop("elicitation", None)
    if message.method == "initialize":
        message = replace(message, params={**message.params, "capabilities": caps})
    else:
        message = message.with_meta({CAPABILITIES: caps})
    return await call_next(message)


PROXY_MIDDLEWARE = [proxy_capabilities]


class LegacyRelay:
    """Only installed on an isolated legacy host connection, with one active call."""
    def __init__(self):
        self.ask = None
        self.completed = None
        self.modes = ()
        self.waiting = set()

    async def on_message(self, notification):
        if isinstance(notification, types.ElicitCompleteNotification):
            key = notification.params.elicitation_id
            if key in self.waiting and self.completed:
                self.waiting.remove(key)
                await self.completed(key)

    async def callback(self, ctx, params):
        if self.ask is None or params.mode not in self.modes:
            return types.ErrorData(code=-32602, message="No active interaction")
        if params.mode == "url":
            url = urlsplit(params.url)
            if not params.elicitation_id or url.scheme != "https" or not url.hostname or url.username is not None:
                return types.ErrorData(code=-32602, message="Invalid URL elicitation")
            if len(self.waiting) >= 32:
                return types.ErrorData(code=-32602, message="Too many outstanding URL requests")
            self.waiting.add(params.elicitation_id)
        result = await self.ask(params)
        if params.mode == "url" and result.action != "accept":
            self.waiting.discard(params.elicitation_id)
        return result
