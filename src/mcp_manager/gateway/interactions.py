"""Caller-facing MCP interactions. The runtime authenticates each continuation."""
import asyncio
import hashlib
import json
import secrets
from dataclasses import dataclass
from functools import wraps
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, SchemaError
from mcp import types
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from ..core.errors import GatewayError
from ..core.interaction import MIME, UI, Exchange, Features, current_exchange


def host_features(ctx):
    session = getattr(ctx, "session", None)
    caps = getattr(session, "client_capabilities", None)
    extensions = getattr(caps, "extensions", None) or {}
    ui = extensions.get(UI)
    mime = ui.get("mimeTypes") if isinstance(ui, dict) else None
    modes = []
    elicitation = getattr(caps, "elicitation", None)
    legacy = getattr(session, "protocol_version", None) not in MODERN_PROTOCOL_VERSIONS
    if elicitation is not None:
        if elicitation.form is not None or elicitation.url is None:
            modes.append("form")
        if elicitation.url is not None:
            modes.append("url")
    return Features(isinstance(mime, (tuple, list)) and MIME in mime, tuple(modes), legacy)


def request_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def interactive(fn):
    """The legacy host stays on its request. Modern hosts drive their own rounds."""
    @wraps(fn)
    async def wrapped(self, ctx, params):
        features = host_features(ctx)

        async def ask(p):
            if p.mode not in features.modes:
                raise GatewayError("unsupported_input", "Unsupported interaction mode")
            request_id = getattr(ctx, "request_id", None)
            if p.mode == "url":
                return await ctx.session.elicit_url(
                    p.message, str(p.url), p.elicitation_id or secrets.token_urlsafe(16), request_id)
            return await ctx.session.elicit_form(p.message, p.requested_schema, request_id)

        request = getattr(ctx, "request", None)
        path = request.scope.get("path") if hasattr(request, "scope") else "stdio"
        route = request_digest([fn.__name__, path, getattr(params, "name", None),
                                str(getattr(params, "uri", "")), getattr(params, "arguments", None) or {}])
        state = getattr(params, "request_state", None)
        answers = getattr(params, "input_responses", None)
        if (state is not None and (not state or len(state) > 128)) or (answers is not None and not state):
            raise GatewayError("invalid_continuation", "Missing continuation handle")
        meta = getattr(params, "meta", None)
        if hasattr(meta, "model_dump"):
            meta = meta.model_dump(by_alias=True, exclude_none=True)
        ui_meta = {k: v for k, v in (meta or {}).items() if k.startswith("ui/")} if isinstance(meta, dict) else {}
        for step in range(17):
            exchange = Exchange(features, route, state, answers, ask if features.legacy else None,
                                completed=getattr(getattr(ctx, "session", None), "send_elicit_complete", None),
                                extensions=ui_meta)
            token = current_exchange.set(exchange)
            try:
                result = await fn(self, ctx, params)
            finally:
                current_exchange.reset(token)
            if not isinstance(result, types.InputRequiredResult) or not features.legacy:
                return result
            state, answers = result.request_state, {}
            async with asyncio.timeout(300):
                for key, req in (result.input_requests or {}).items():
                    answers[key] = await ask(req.params)
            if not answers:
                answers = None
                await asyncio.sleep(min(0.1 * 2 ** step, 2))
        raise GatewayError("interaction_limit", "Too many rounds")
    return wrapped


def bridge_request(fn):
    @interactive
    async def forward(_, ctx, params):
        return await fn(ctx, params)

    @wraps(fn)
    async def wrapped(ctx, params):
        return await forward(None, ctx, params)
    return wrapped


@dataclass
class Pending:
    binding: tuple
    lease: str
    instance: str
    state: str | None
    requests: dict
    expires: float
    count: int


def validate_questions(requests, modes):
    for req in requests.values():
        if not isinstance(req, types.ElicitRequest) or req.params.mode not in modes:
            raise GatewayError("unsupported_input", "Client has not enabled this input mode")
        if req.params.mode == "form":
            # Elicitation supports an inline schema. Never resolve remote references.
            schema = req.params.requested_schema
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError:
                raise GatewayError("invalid_input_request", "Malformed form schema") from None
            if any(key in json.dumps(schema) for key in ('"$ref"', '"$dynamicRef"', '"$recursiveRef"')):
                raise GatewayError("unsupported_input", "Form schemas must be self-contained")
        if req.params.mode == "url":
            url = urlsplit(str(req.params.url))
            if url.scheme != "https" or not url.hostname or url.username is not None:
                raise GatewayError("unsupported_input", "Expected an HTTPS interaction URL")


def validate_answers(requests, answers):
    if requests.keys() != (answers or {}).keys():
        raise GatewayError("invalid_continuation", "Input response keys do not match")
    for key, req in requests.items():
        answer = answers[key]
        if not isinstance(answer, types.ElicitResult):
            raise GatewayError("invalid_continuation", "Invalid elicitation response")
        if req.params.mode == "form" and answer.action == "accept":
            schema = req.params.requested_schema
            if not Draft202012Validator(schema).is_valid(answer.content or {}):
                raise GatewayError("invalid_continuation", "Form response does not match requested fields")
        elif answer.content is not None:
            raise GatewayError("invalid_continuation", "Unexpected input content")


class Continuations:
    """Bounded single-loop table. No await between checking and consuming a ticket."""
    def __init__(self, clock):
        self.clock = clock
        self.pending = {}

    def discard(self, *, lease=None, instance=None):
        now = self.clock()
        for key, item in list(self.pending.items()):
            if item.expires <= now or item.lease == lease or item.instance == instance:
                del self.pending[key]

    def claim(self, exchange, lease, instance, operation, args):
        binding = (exchange.route, exchange.features, lease.user_id, lease.token_id,
                   lease.id, instance.key, instance.generation, operation, request_digest(args))
        if exchange.handle is not None:
            item = self.pending.get(exchange.handle)
            if item is None or item.binding != binding or item.expires <= self.clock():
                raise GatewayError("invalid_continuation", "Unknown, expired or mismatched continuation")
            validate_answers(item.requests, exchange.answers)
            del self.pending[exchange.handle]
            exchange.state, exchange.round, exchange.expires = item.state, item.count, item.expires
        return binding

    def issue(self, exchange, binding, lease, instance, result):
        self.discard()
        if (len(self.pending) >= 1024 or exchange.round >= 16
                or (exchange.expires and exchange.expires <= self.clock())
                or sum(p.lease == lease.id for p in self.pending.values()) >= 32
                or len(json.dumps(result, ensure_ascii=False).encode()) > 65536):
            raise GatewayError("interaction_limit", "Input round limit exceeded")
        required = types.InputRequiredResult.model_validate(result)
        questions = required.input_requests or {}
        if not questions and required.request_state is None:
            raise GatewayError("invalid_input_request", "Empty input request")
        validate_questions(questions, exchange.features.modes)
        key = secrets.token_urlsafe(32)
        self.pending[key] = Pending(binding, lease.id, instance.generation, required.request_state,
                                    questions, exchange.expires or self.clock() + 300, exchange.round + 1)
        return dict(result, requestState=key)
