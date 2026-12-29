"""FastAPI composition root and the single runtime owner."""
import asyncio
import contextlib
from contextlib import asynccontextmanager
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock, Timeout
from jsonschema import ValidationError
from sqlalchemy import select

from .api import audit_api, credentials_api, embedding_api, storage_api
from .audit.audit_context import AuditContextMiddleware
from .audit.logs import LogStore
from .bootstrap.database import Database
from .catalog import catalog_api
from .catalog.catalog import Catalog
from .config import PACKAGE_ROOT, Settings
from .core.errors import GatewayError
from .database import ApiToken, McpServer, User, get_setting, now
from .gateway import leases_api
from .gateway.runtime import Lease, Runtime, RuntimeCapacity
from .identity import identity
from .jobs.job_store import JobStore
from .jobs.jobs import Jobs
from .network import outbound_api
from .operations import operations_api
from .proposals import proposals
from .protocol.transports import connect, load_transport_plugins
from .search.embeddings import EmbeddingIndex
from .storage.storage_maintenance import StorageMaintenance
from .upstream_oauth import oauth_metadata
from .upstream_oauth.credentials import CredentialStore
from .upstream_oauth.oauth import OAuth
from .upstream_oauth.oauth import public_router as oauth_public_router
from .upstream_oauth.oauth import router as oauth_router


async def _reap_runtime(app):
    state = app.state
    await state.runtime.reap()
    if hasattr(state, "gateway"):
        await state.gateway.reap()


async def batch_authorization_state(db, leases):
    """Load each unique identity once and derive every lease's current MCP scope."""
    relevant = [
        lease for lease in leases
        if lease.token_id not in {"maintenance", "test", "diagnostic"}
        and lease.user_id
        and lease.user_id != "anonymous"
    ]
    if not relevant:
        return {}
    user_ids = {lease.user_id for lease in relevant}
    from .persistence.oauth_grants import active_keys
    token_ids = {lease.token_id.partition(":")[0] for lease in relevant if lease.token_id}
    async with db.session() as session:
        active = await active_keys(session, [lease.token_id for lease in relevant])
        users = {
            row.id: row
            for row in (
                await session.scalars(select(User).where(User.id.in_(user_ids)))
            ).all()
        }
        tokens = {
            row.id: row
            for row in (
                await session.scalars(select(ApiToken).where(ApiToken.id.in_(token_ids)))
            ).all()
        }
        enabled = set(
            (
                await session.scalars(
                    select(McpServer.id).where(McpServer.mode != "disabled")
                )
            ).all()
        )
    result = {}
    for lease in relevant:
        user = users.get(lease.user_id)
        key = lease.token_id or ""
        token = tokens.get(key.partition(":")[0]) if ":" not in key or key in active else None
        if (
            user is None
            or user.disabled
            or token is None
            or token.user_id != user.id
            or token.disabled
            or identity.expired(token.expires_at)
        ):
            result[lease.id] = None
            continue
        allowed = set(enabled)
        if user.role != "admin" and user.scope_mode != "all":
            allowed.intersection_update(user.mcp_ids)
        if token.scope_mode != "all":
            allowed.intersection_update(token.mcp_ids)
        result[lease.id] = allowed
    return result


async def _revoke_leases(app):
    """Revalidate active identities and immediately narrow revoked access."""
    state = app.state
    leases = list(state.runtime.leases.values())
    states = await batch_authorization_state(state.db, leases)
    for lease in leases:
        if lease.id not in states:
            continue
        allowed = states[lease.id]
        if allowed is None:
            await state.runtime.release(lease.id, reason="permission_revoked")
        else:
            await state.runtime.restrict_lease(lease.id, allowed)


async def _clean_instances(app):
    """Revalidate detached personal/session instances, including their token scope."""
    state = app.state
    instances = list(state.runtime.instances.values())
    ownership = {
        instance.key: (
            instance.spec.credential_owner
            if instance.spec.credential_owner not in {"", "service"}
            else instance.key[-1] if instance.spec.isolation == "user"
            else instance.admitted_user if instance.spec.isolation == "session"
            and instance.admitted_user != "anonymous"
            and not (instance.admitted_user == "system"
                     and instance.admitted_token in {"maintenance", "test", "diagnostic"}) else None
        )
        for instance in instances
    }
    owners = {owner for owner in ownership.values() if owner}
    async with state.db.session() as session:
        users = {
            row.id: row
            for row in (
                await session.scalars(select(User).where(User.id.in_(owners)))
            ).all()
        } if owners else {}
    session_instances = [i for i in instances if i.spec.isolation == "session"]
    authorization = await batch_authorization_state(state.db, [
        Lease(i.generation, i.admitted_user, i.admitted_token, None, 0)
        for i in session_instances
    ])
    anonymous_allowed = (await _anonymous_allowed(app)
                         if any(i.admitted_user == "anonymous" for i in session_instances) else set())
    for instance in instances:
        denied_session = False
        if instance.spec.isolation == "session":
            if instance.admitted_user == "anonymous":
                denied_session = instance.spec.id not in anonymous_allowed
            elif instance.generation in authorization:
                allowed = authorization[instance.generation]
                denied_session = allowed is None or instance.spec.id not in allowed
        owner = ownership[instance.key]
        if not owner:
            if denied_session:
                await state.runtime.stop_instance(instance, clear_refs=True, reason="permission_revoked")
            continue
        user = users.get(owner)
        denied = (
            not user or user.disabled
            or (
                user.role != "admin" and user.scope_mode != "all"
                and instance.spec.id not in user.mcp_ids
            )
        )
        if denied or denied_session:
            await state.runtime.stop_instance(instance, clear_refs=True, reason="permission_revoked")
            if instance.spec.credential_owner:
                state.runtime.credential_versions[(instance.spec.id, owner)] = None


async def _anonymous_allowed(app):
    state = app.state
    anonymous_allowed = set()
    if not await get_setting(state.db, "token_auth_enabled", True):
        anonymous_allowed = {
            row.id for row in await state.catalog.rows() if row.mode != "disabled"
        }
        if await get_setting(state.db, "anonymous_scope_mode", "selected") != "all":
            anonymous_allowed &= set(
                await get_setting(state.db, "anonymous_mcp_ids", [])
            )
    return anonymous_allowed


async def _restrict_anonymous(app):
    state = app.state
    anonymous_allowed = await _anonymous_allowed(app)
    for lease in list(state.runtime.leases.values()):
        if lease.user_id == "anonymous":
            await state.runtime.restrict_lease(lease.id, anonymous_allowed)


async def _scheduled_refresh_target(state, target):
    """Audit one scheduled attempt without changing refresh or failure accounting."""
    details = {"mcp_id": target["server_id"], "owner_id": target["user_id"] or "service", "trigger": "scheduled"}
    row, outcome = None, "unknown"
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        row = await state.catalog.get(target["server_id"])
        result = await state.catalog.refresh_target(target)
        if isinstance(result, dict):
            details.update({key: result[key] for key in
                            ("tool_count", "resource_count", "prompt_count", "template_count", "skill_count") if key in result})
        details["cache_status"] = "ready"
        outcome = "success"
        return result
    except asyncio.CancelledError:
        details["reason_code"] = "cancelled"
        raise
    except Exception as exc:
        outcome = "failure"
        details.update(error_type=type(exc).__name__,
                       reason_code=str(getattr(exc, "code", None) or getattr(exc, "status_code", "operation_failed")))
        if row is not None:
            # Cache inspection is best effort; an observer must not replace the refresh error.
            with contextlib.suppress(Exception):
                # Refresh the owner health view from primary authority before auditing.
                await state.catalog.index_scope(row, target["user_id"])
                cache = state.catalog.cached(row, target["user_id"])
                details.update(cache_status=cache["cache_status"], cache_stale=cache.get("cache_stale", False))
        raise
    finally:
        details["duration_ms"] = round((loop.time() - started) * 1000, 2)
        await state.logs.audit("mcp.refresh", None, details,
                               source="system", actor_type="system", target_type="mcp",
                               target_id=target["server_id"], target_name=row.name if row is not None else None,
                               result=outcome)


async def _scheduled_refresh(app):
    state = app.state
    if not await get_setting(state.db, "refresh_enabled", False):
        state.refresh_next = None
        return
    trigger = CronTrigger.from_crontab(
        await get_setting(state.db, "refresh_cron", "0 3 * * *"),
        timezone=await get_setting(state.db, "timezone", "Asia/Shanghai"),
    )
    current = now()
    if state.refresh_next is None:
        state.refresh_next = trigger.get_next_fire_time(None, current)
    elif current >= state.refresh_next:
        targets = await state.catalog.refresh_targets()
        await state.jobs.submit(
            "mcp.scheduled_refresh", targets, lambda target: _scheduled_refresh_target(state, target)
        )
        state.refresh_next = trigger.get_next_fire_time(state.refresh_next, current)


async def _build_embeddings(app):
    from .search.embedding_config import load_embedding_config

    app.state.embeddings.schedule_pending_build(await load_embedding_config(app.state))


async def _log_retention(app):
    state = app.state
    loop = asyncio.get_running_loop()
    if loop.time() < state.retention_next:
        return
    # Reserve before yielding so a concurrent settings update can request another pass.
    state.retention_next = loop.time() + 3600
    try:
        days = await get_setting(state.db, "log_retention_days", 0)
        if days:
            from datetime import timedelta

            cutoff = now() - timedelta(days=days, microseconds=1)
            await state.logs.delete(to_time=cutoff.isoformat())
        audit_days = await get_setting(state.db, "audit_log_retention_days", 0)
        if audit_days:
            await state.logs.audits.retain(audit_days, at=now())
        from .maintenance.retention import run_startup_cache_cleanup

        if not state.cache_cleanup_done:
            await run_startup_cache_cleanup(state)
            state.cache_cleanup_done = True
        from .mcp_oauth.tokens import cleanup
        await cleanup(state.db)
        from .identity_providers.flows import cleanup as cleanup_logins
        await cleanup_logins(state.db)
    except Exception:
        state.retention_next = 0
        raise


MAINTENANCE_STEPS = (
    _reap_runtime,
    _revoke_leases,
    _clean_instances,
    _restrict_anonymous,
    _scheduled_refresh,
    _build_embeddings,
    _log_retention,
)


async def _maintenance_cycle(app):
    state = app.state
    for step in MAINTENANCE_STEPS:
        try:
            await step(app)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate maintenance steps
            with contextlib.suppress(Exception):
                await state.logs.audit(
                    "maintenance.error",
                    None,
                    {"step": step.__name__, "error_type": type(exc).__name__},
                )


async def maintenance(app):
    while True:
        await _maintenance_cycle(app)
        await asyncio.sleep(5)


def create_app(config=None):
    config = config or Settings()

    async def stop_maintenance(task):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    @asynccontextmanager
    async def lifespan(app):
        state = app.state
        async with contextlib.AsyncExitStack() as resources:
            # Close background owners before their repositories, and repositories
            # before runtime/log/database dependencies, including partial startup.
            base = await resources.enter_async_context(contextlib.AsyncExitStack())
            stores = await resources.enter_async_context(contextlib.AsyncExitStack())
            workers = await resources.enter_async_context(contextlib.AsyncExitStack())
            lock = FileLock(str(Path(config.data_dir) / "runtime.lock"))
            try:
                lock.acquire(timeout=0)
            except Timeout:
                raise RuntimeError("Another MCP Manager runtime already owns this data directory") from None
            base.callback(lock.release)
            state.db = Database(config)
            base.push_async_callback(state.db.close)
            await state.db.initialize(runtime_guard=lock)
            from .storage.storage_governance import initialize_policy
            await initialize_policy(state.db)
            state.logs = LogStore(config.data_dir)
            base.push_async_callback(state.logs.close)
            state.password_pool = identity.PasswordWorkPool(
                max_workers=config.password_workers,
                max_waiters=config.password_waiters,
            )
            base.callback(state.password_pool.close)
            state.identity_rates = identity.IdentityRateLimiter(
                max_entries=config.identity_rate_limit_entries,
            )
            from .network.outbound import _current_loader, load_config

            outbound_token = _current_loader.set(lambda: load_config(state))
            base.callback(_current_loader.reset, outbound_token)
            load_transport_plugins()
            @asynccontextmanager
            async def outbound_connect(spec):
                token = _current_loader.set(lambda: load_config(state))
                try:
                    async with connect(spec) as connection:
                        yield connection
                finally:
                    _current_loader.reset(token)

            state.runtime = Runtime(
                outbound_connect,
                capacity=RuntimeCapacity(
                    global_calls=config.runtime_global_calls,
                    user_calls=config.runtime_user_calls,
                    mcp_calls=config.runtime_mcp_calls,
                    queued_calls=config.runtime_queued_calls,
                    global_instances=config.runtime_global_instances,
                    user_instances=config.runtime_user_instances,
                    per_instance_waiters=config.runtime_instance_waiters,
                    queue_timeout=config.runtime_queue_timeout,
                ),
            )
            base.push_async_callback(state.runtime.close)
            state.catalog = Catalog(state.db, state.runtime, state.logs, config)
            stores.push_async_callback(state.catalog.close)
            state.jobs = Jobs(store=JobStore(state.db, state.catalog.artifacts, signing_key=config.jwt_secret))
            workers.push_async_callback(state.jobs.close)
            state.catalog.jobs = state.jobs
            state.credentials = CredentialStore(state.catalog)
            state.catalog.credentials = state.credentials
            state.embeddings = EmbeddingIndex(
                config.data_dir,
                db=state.db,
                artifacts=state.catalog.artifacts,
            )
            stores.callback(state.embeddings.store.close)
            workers.push_async_callback(state.embeddings.close_builds)
            state.oauth = OAuth(state.catalog, state.credentials)
            state.catalog.oauth = state.oauth
            state.runtime.on_starting = state.catalog.connection_starting
            state.runtime.on_connect = state.catalog.connection_ready
            state.runtime.on_start_failure = state.catalog.start_failed
            state.runtime.on_auth_failure = state.oauth.mark_reauth_spec
            state.runtime.on_lifecycle = state.logs.audit
            state.refresh_next = None
            state.retention_next = 0
            state.cache_cleanup_done = False
            from .maintenance.retention import cache_changed

            state.catalog.on_cache_change = lambda server_id: cache_changed(state, server_id)
            state.catalog.index.on_publish = state.catalog.on_cache_change
            state.storage = StorageMaintenance(state)
            from .storage.storage_governance import StorageGovernance
            state.storage_governance = StorageGovernance(state)
            workers.push_async_callback(state.storage_governance.close)
            await state.storage_governance.refresh()
            await state.storage.startup()
            from .maintenance.storage_governor import StorageGovernor

            state.storage_governor = StorageGovernor(state)
            workers.push_async_callback(state.storage_governor.close)
            state.storage_governor.start()
            await state.jobs.start()
            state.cors_origins = await get_setting(state.db, "cors_origins", ["*"])
            state.allowed_hosts = await get_setting(state.db, "allowed_hosts", ["*"])
            from zoneinfo import ZoneInfo

            state.logs.timezone = ZoneInfo(await get_setting(state.db, "timezone", "Asia/Shanghai"))
            state.runtime.idle_seconds = await get_setting(state.db, "idle_seconds", 86400)
            state.runtime.connection_ttl_seconds = await get_setting(state.db, "connection_ttl_seconds", 43200)
            bridge_settings = operations_api.normalize_bridge_settings({
                "bridge_heartbeat_seconds": await get_setting(state.db, "bridge_heartbeat_seconds", 90),
                "bridge_missed_heartbeats": await get_setting(state.db, "bridge_missed_heartbeats", 3),
            })
            state.runtime.bridge_heartbeat_seconds = bridge_settings["bridge_heartbeat_seconds"]
            state.runtime.bridge_missed_heartbeats = bridge_settings["bridge_missed_heartbeats"]
            state.catalog.startup_failure_threshold = await get_setting(
                state.db, "startup_failure_threshold", 3
            )
            if hasattr(state, "protocol"):
                state.protocol.publish_skills = await get_setting(state.db, "publishSkills", True) is True
                state.protocol.publish_mmg_guide = await get_setting(state.db, "publishMmgGuide", True) is True
                await resources.enter_async_context(state.protocol.session_manager.run())
            eager = {
                row.id
                for row in await state.catalog.rows()
                if row.mode == "eager"
            }
            targets = [target for target in await state.catalog.refresh_targets()
                       if target["server_id"] in eager]
            if targets:
                await state.jobs.submit("mcp.startup", targets, state.catalog.warm_target)
            task = asyncio.create_task(maintenance(app))
            workers.push_async_callback(stop_maintenance, task)
            state.ready = True
            try:
                yield
            finally:
                state.ready = False

    app = FastAPI(title="MCP Manager", lifespan=lifespan)
    from .identity_providers import bindings, flows, registration
    from .identity_providers.management import router as providers_router
    from .identity_providers.platforms import bootstrap as login_providers
    app.state.login_providers = login_providers
    app.state.bound_platform_count = bindings.bound_platform_count
    for login_router in (providers_router, bindings.router, flows.router, registration.router):
        app.include_router(login_router)
    from .mcp_oauth.routes import router as inbound_router
    from .mcp_oauth.tokens import resolve
    app.state.resolve_oauth = resolve
    app.include_router(inbound_router)
    app.state.config = config
    app.state.ready = False

    @app.exception_handler(GatewayError)
    async def gateway_error(request: Request, exc):
        busy = exc.code in {"busy", "queue_timeout", "storage_busy", "staging_capacity",
                            "inventory_rebuilding", "wal_pressure"}
        return JSONResponse(
            {"detail": str(exc), "code": exc.code, **exc.details},
            status_code=429 if busy else 507 if exc.code in {
                "storage_low_space", "cache_capacity", "durable_capacity", "index_capacity"} else 502,
            headers={"Retry-After": "1"} if busy else None,
        )

    @app.exception_handler(ValueError)
    async def value_error(request: Request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(ZoneInfoNotFoundError)
    async def timezone_error(request: Request, exc):
        return JSONResponse({"detail": "Unknown timezone"}, status_code=422)

    @app.exception_handler(ValidationError)
    async def schema_error(request: Request, exc):
        return JSONResponse({"detail": exc.message}, status_code=422)

    @app.get("/healthz")
    async def health():
        return {"ok": True}

    @app.get("/readyz")
    async def ready():
        return JSONResponse({"ready": app.state.ready}, status_code=200 if app.state.ready else 503)

    for router in (
        identity.router,
        catalog_api.router,
        credentials_api.router,
        operations_api.router,
        audit_api.router,
        leases_api.router,
        storage_api.router,
        oauth_router,
        oauth_metadata.router,
        oauth_public_router,
        embedding_api.router,
        outbound_api.router,
        proposals.router,
    ):
        app.include_router(router)
    try:
        from .gateway.gateway import install_gateway
        install_gateway(app)
    except ModuleNotFoundError as exc:
        if exc.name != "mcp_manager.gateway.gateway":
            raise
    from .cors import GatewayCORSMiddleware
    app.add_middleware(GatewayCORSMiddleware, root_app=app)
    app.add_middleware(AuditContextMiddleware)
    from .network.outbound import OutboundContextMiddleware
    app.add_middleware(OutboundContextMiddleware, root_app=app)
    frontend = PACKAGE_ROOT / "static"
    if frontend.exists():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="console")
    return app
