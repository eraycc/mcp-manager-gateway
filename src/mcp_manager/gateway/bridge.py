"""A lightweight stdio client bridge; all children remain owned by the gateway."""
import asyncio
import contextlib
import logging

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.extensions.skills.server import Skills
from mcp.extensions.skills.types import GET_SKILL, LIST_SKILLS, GetSkillRequestParams, ListSkillsRequestParams
from mcp.server import apply_extensions
from mcp.server.stdio import stdio_server
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from ..about import NAME, VERSION
from ..core.interaction import current_exchange
from ..protocol.tool_headers import bridge_options, single_dispatch_method
from .interactions import bridge_request
from .protocol_errors import is_request_error
from .resource_notifications import ResourceNotifications, ResourceServer

logger = logging.getLogger(__name__)


class BridgeUpstream:
    """Own SDK contexts in one task and reconnect only before a new request."""

    def __init__(self, base, token):
        self.base, self.token = base, token
        self.queue = asyncio.Queue(maxsize=64)
        self.dispatch_limit = 64
        self.stale = False
        self.resource_notifications = ResourceNotifications()

    async def __aenter__(self):
        self.ready = asyncio.get_running_loop().create_future()
        self.task = asyncio.create_task(self.run())
        try:
            await self.ready
        except BaseException:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            raise
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type:
            self.task.cancel()
        else:
            await self.queue.put(None)
        await asyncio.gather(self.task, return_exceptions=True)

    async def heartbeat(self, http, lease_id, seconds, missed_heartbeats=3, detection_enabled=True):
        failures = 0
        while True:
            # Retain a bounded renewal interval for legacy or malformed zero packets.
            await asyncio.sleep(seconds if seconds > 0 else 90)
            try:
                response = await http.post("/gateway/v1/leases/" + lease_id + "/heartbeat")
                response.raise_for_status()
                settings = response.json() if response.content else {}
                seconds = settings.get("heartbeat_seconds", seconds)
                detection_enabled = settings.get("heartbeat_detection_enabled", detection_enabled)
                missed_heartbeats = settings.get("missed_heartbeats", missed_heartbeats)
                failures = 0
            except httpx.HTTPError:
                # Keep retrying heartbeats; the next business request gets a fresh
                # lease and MCP connection. Never replay a request already sent.
                failures += 1
                if detection_enabled and missed_heartbeats > 0 and failures >= missed_heartbeats:
                    self.stale = True

    async def forward_resource_events(self, events):
        try:
            async for event in events:
                await self.resource_notifications.publish(event)
        except Exception:
            # SDK stream failures reconnect before the next request.
            self.stale = True
            logger.warning("Bridge resource notification stream disconnected", exc_info=True)

    @contextlib.asynccontextmanager
    async def resource_events(self, client):
        capabilities = client.server_capabilities
        resources = bool(capabilities.resources and capabilities.resources.list_changed)
        prompts = bool(capabilities.prompts and capabilities.prompts.list_changed)
        if client.session.protocol_version not in MODERN_PROTOCOL_VERSIONS or not (resources or prompts):
            yield
            return
        async with client.listen(resources_list_changed=resources, prompts_list_changed=prompts) as events:
            task = asyncio.create_task(self.forward_resource_events(events))
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    @contextlib.asynccontextmanager
    async def connection(self):
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        async with httpx.AsyncClient(base_url=self.base, headers=headers, timeout=30, trust_env=False) as lease_http:
            response = await lease_http.post("/gateway/v1/leases")
            response.raise_for_status()
            lease = response.json()
            lease_id = lease["id"]
            headers["X-MCP-Manager-Lease"] = lease_id
            if lease.get("client_secret"):
                headers["X-MCP-Manager-Client"] = lease["client_secret"]
                lease_http.headers["X-MCP-Manager-Client"] = lease["client_secret"]
            task = asyncio.create_task(self.heartbeat(
                lease_http, lease_id, lease.get("heartbeat_seconds", 90), lease.get("missed_heartbeats", 3),
                detection_enabled=lease.get("heartbeat_detection_enabled", True)))
            try:
                async with (
                    httpx2.AsyncClient(
                        headers=headers,
                        timeout=300,
                        trust_env=False,
                    ) as http,
                    Client(
                        streamable_http_client(self.base + "/mcp", http_client=http),
                        extensions=[SkillsClientExtension()], cache=None, **bridge_options(),
                        read_timeout_seconds=300,
                    ) as client,
                    self.resource_events(client),
                ):
                    self.skills_enabled = SkillsClientExtension.identifier in (client.server_capabilities.extensions or {})
                    yield client
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                with contextlib.suppress(httpx.HTTPError):
                    await lease_http.delete("/gateway/v1/leases/" + lease_id)

    async def request(self, method, *args, **kwargs):
        if self.task.done():
            raise RuntimeError("Bridge connection closed")
        result = asyncio.get_running_loop().create_future()
        try:
            self.queue.put_nowait((result, method, args, kwargs, current_exchange.get()))
        except asyncio.QueueFull:
            raise RuntimeError("Bridge request queue is full; retry later") from None
        try:
            # The owner may die immediately after the queue check.
            await asyncio.wait({result, self.task}, return_when=asyncio.FIRST_COMPLETED)
            if result.done():
                return result.result()
            raise RuntimeError("Bridge connection closed")
        finally:
            if not result.done():
                result.cancel()

    async def dispatch(self, client, current, method, args, kwargs):
        try:
            exchange = current_exchange.get()
            if exchange and method in {"call_tool", "read_resource", "get_prompt"}:
                kwargs.update(allow_input_required=True, input_responses=exchange.answers,
                              request_state=exchange.handle, meta=exchange.extensions or None)
            result = await single_dispatch_method(client, method)(*args, **kwargs)
        except asyncio.CancelledError:
            if not current.done():
                current.set_exception(RuntimeError("Bridge connection closed"))
            raise
        except Exception as exc:  # noqa: BLE001 -- SDK request errors are forwarded to the caller.
            if not is_request_error(exc):
                self.stale = True
            if not current.done():
                current.set_exception(exc)
        else:
            if not current.done():
                current.set_result(result)

    async def run(self):
        current = None
        in_flight = set()
        try:
            async with contextlib.AsyncExitStack() as stack:
                client = await stack.enter_async_context(self.connection())
                self.ready.set_result(None)
                try:
                    while True:
                        if len(in_flight) >= self.dispatch_limit:
                            done, _pending = await asyncio.wait(
                                in_flight,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            in_flight.difference_update(done)
                        item = await self.queue.get()
                        if item is None:
                            await asyncio.gather(*in_flight, return_exceptions=True)
                            return
                        current, method, args, kwargs, exchange = item
                        if current.cancelled():
                            continue
                        try:
                            if self.stale:
                                # Finish already dispatched calls on their original
                                # connection. Only the new request uses the replacement.
                                await asyncio.gather(*in_flight, return_exceptions=True)
                                await stack.aclose()
                                self.stale = False
                                client = await stack.enter_async_context(self.connection())
                            if not current.cancelled():
                                token = current_exchange.set(exchange)
                                try:
                                    task = asyncio.create_task(self.dispatch(client, current, method, args, kwargs))
                                finally:
                                    current_exchange.reset(token)
                                current.add_done_callback(lambda fut, t=task: t.cancel() if fut.cancelled() else None)
                                in_flight.add(task)
                                task.add_done_callback(in_flight.discard)
                        except Exception as exc:  # noqa: BLE001 -- reconnect on SDK boundary failures.
                            self.stale = True
                            if not current.done():
                                current.set_exception(exc)
                        finally:
                            current = None
                finally:
                    for task in in_flight:
                        task.cancel()
                    await asyncio.gather(*in_flight, return_exceptions=True)
        except BaseException as exc:
            if not self.ready.done():
                self.ready.set_exception(exc)
            if current and not current.done():
                current.set_exception(RuntimeError("Bridge connection closed"))
            raise
        finally:
            while not self.queue.empty():
                item = self.queue.get_nowait()
                if item and not item[0].done():
                    item[0].set_exception(RuntimeError("Bridge connection closed"))


def create_bridge_server(upstream):
    @bridge_request
    async def tools(ctx, params):
        return await upstream.request("list_tools", cursor=params.cursor if params else None, cache_mode="bypass")

    @bridge_request
    async def call(ctx, params):
        return await upstream.request("call_tool", params.name, params.arguments or {})

    @bridge_request
    async def resources(ctx, params):
        return await upstream.request("list_resources", cursor=params.cursor if params else None, cache_mode="bypass")

    @bridge_request
    async def templates(ctx, params):
        return await upstream.request("list_resource_templates", cursor=params.cursor if params else None,
                                      cache_mode="bypass")

    @bridge_request
    async def read(ctx, params):
        return await upstream.request("read_resource", params.uri)

    @bridge_request
    async def prompts(ctx, params):
        return await upstream.request("list_prompts", cursor=params.cursor if params else None, cache_mode="bypass")

    @bridge_request
    async def prompt(ctx, params):
        return await upstream.request("get_prompt", params.name, params.arguments or {})

    notifications = upstream.resource_notifications
    server = ResourceServer(NAME, version=VERSION, on_list_tools=tools, on_call_tool=call,
                            on_list_resources=resources, on_list_resource_templates=templates,
                            on_read_resource=read, on_list_prompts=prompts, on_get_prompt=prompt,
                            on_subscriptions_listen=notifications.listen)
    if getattr(upstream, "skills_enabled", False):
        async def list_skills(ctx, params):
            return await upstream.request("request", LIST_SKILLS,
                                          ListSkillsRequestParams(cursor=params.cursor if params else None))

        async def get_skill(ctx, params):
            return await upstream.request("request", GET_SKILL, GetSkillRequestParams(uri=params.uri))

        apply_extensions(server, [Skills(list_skills=list_skills, get_skill=get_skill)])
    server.middleware.append(notifications.track_legacy)
    return server


async def run_bridge(url, token):
    base = url.rstrip("/").removesuffix("/mcp")
    async with BridgeUpstream(base, token) as upstream:
        server = create_bridge_server(upstream)
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())
