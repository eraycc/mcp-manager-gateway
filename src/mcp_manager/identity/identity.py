"""Cookie sessions, opaque API tokens and permission intersections."""
import asyncio
import hashlib
import heapq
import math
import secrets
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Literal
from urllib.parse import urlsplit

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from ..audit.audit_context import audited, bind_actor, enrich
from ..database import ApiToken, AuthSession, SystemSetting, User, get_setting, now, uid
from ..persistence.mcp_oauth import Grant
from ..persistence.oauth_grants import revoke_grants
from . import admin_sessions
from .access import (
    AUDIENCE,
    ISSUER,
    admin_user,
    current_user,
    effective_mcp_ids,
    expired,
    origin_check,
    public,
    revalidate_user,
)
from .token_secrets import decrypt_token_secret, encrypt_token_secret

router = APIRouter(prefix="/api/v1")
hasher = PasswordHasher()


class PasswordPoolBusy(RuntimeError):
    """Password work was rejected before entering the bounded queue."""


class PasswordWorkPool:
    """Run expensive password operations off-loop with a bounded submission queue."""

    def __init__(self, max_workers=2, max_waiters=32):
        self.max_workers = max(1, min(int(max_workers), 8))
        self.max_waiters = max(0, min(int(max_waiters), 128))
        self._capacity = self.max_workers + self.max_waiters
        self._pending = 0
        self._lock = asyncio.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="mmg-password",
        )

    async def _run(self, function, *args):
        async with self._lock:
            if self._pending >= self._capacity:
                raise PasswordPoolBusy("Password service is busy")
            self._pending += 1
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(self._executor, partial(function, *args))
        finally:
            async with self._lock:
                self._pending -= 1

    async def hash(self, value):
        return await self._run(hasher.hash, value)

    async def verify(self, value, encoded):
        return await self._run(verify_password, value, encoded)

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)


class IdentityRateLimiter:
    """Bounded in-memory sliding windows for unauthenticated identity endpoints."""

    def __init__(self, max_entries=10000, *, clock=None):
        self.max_entries = max(1, min(int(max_entries), 10000))
        self._entries = OrderedDict()
        self._expiries = []
        self._generation = 0
        self._clock = clock
        self._lock = asyncio.Lock()

    def _now(self):
        return self._clock() if self._clock is not None else asyncio.get_running_loop().time()

    def _purge(self, current):
        while self._expiries and self._expiries[0][0] <= current:
            _expires, generation, key = heapq.heappop(self._expiries)
            record = self._entries.get(key)
            if record is not None and record[2] == generation:
                del self._entries[key]

    async def check(self, key, limit, window, *, consume=False):
        limit = max(1, int(limit))
        window = max(1.0, float(window))
        current = self._now()
        async with self._lock:
            self._purge(current)
            record = self._entries.get(key)
            values = record[0] if record is not None else deque()
            cutoff = current - window
            while values and values[0] <= cutoff:
                values.popleft()
            if len(values) >= limit:
                retry_after = max(1, math.ceil(values[0] + window - current))
                raise HTTPException(
                    429,
                    "Too many identity attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            if consume:
                values.append(current)
            if not values:
                self._entries.pop(key, None)
                return
            self._generation += 1
            expires = values[-1] + window
            self._entries[key] = (values, expires, self._generation)
            self._entries.move_to_end(key)
            heapq.heappush(self._expiries, (expires, self._generation, key))
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    async def record(self, key, limit, window):
        await self.check(key, limit, window, consume=True)


def _request_ip(request):
    return (request.client.host if request.client else "unknown")[:64]


def _password_pool(request):
    pool = getattr(request.app.state, "password_pool", None)
    if pool is None:
        config = request.app.state.config
        pool = PasswordWorkPool(config.password_workers, config.password_waiters)
        request.app.state.password_pool = pool
    return pool


def _rate_limiter(request):
    limiter = getattr(request.app.state, "identity_rates", None)
    if limiter is None:
        limiter = IdentityRateLimiter(request.app.state.config.identity_rate_limit_entries)
        request.app.state.identity_rates = limiter
    return limiter


async def _password_call(request, method, *args):
    try:
        return await getattr(_password_pool(request), method)(*args)
    except PasswordPoolBusy as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": "1"}) from exc


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("expires_at", check_fields=False)
    @classmethod
    def expiry_utc(cls, value):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Register(Input):
    username: str = Field(min_length=3, max_length=64, pattern=r"^\S+$")
    email: str = Field(default="", max_length=254)
    password: str = Field(min_length=10, max_length=1024)


class Login(Input):
    username: str
    password: str


class UserCreate(Register):
    role: Literal["admin", "user"] = "user"
    disabled: bool = False
    scope_mode: Literal["selected", "all"] = "selected"
    mcp_ids: list[str] = Field(default_factory=list)


class ProfilePatch(Input):
    display_name: str | None = Field(default=None, max_length=128)
    avatar_url: str | None = Field(default=None, max_length=2048)

    @field_validator("avatar_url")
    @classmethod
    def valid_avatar(cls, value):
        if value:
            url = urlsplit(value)
            if (url.scheme != "https" or not url.hostname or url.username is not None
                    or "\\" in value or "#" in value or not value.isprintable()):
                raise ValueError("Avatar must be an HTTPS URL")
        return value

    username: str | None = Field(default=None, min_length=3, max_length=64, pattern=r"^\S+$")
    email: str | None = Field(default=None, max_length=254)
    current_password: str | None = None
    password: str | None = Field(default=None, min_length=10, max_length=1024)


class UserPatch(ProfilePatch):
    role: Literal["admin", "user"] | None = None
    disabled: bool | None = None
    scope_mode: Literal["selected", "all"] | None = None
    mcp_ids: list[str] | None = None


class Batch(Input):
    action: Literal["disable", "enable", "delete"]
    ids: list[str] = Field(min_length=1, max_length=500)


class TokenCreate(Input):
    name: str = Field(min_length=1, max_length=128)
    user_id: str | None = None
    scope_mode: Literal["selected", "all"] = "selected"
    mcp_ids: list[str] = Field(default_factory=list)
    discovery_mode: Literal["native", "discovery"] = "discovery"
    enable_resource_tools: bool = False
    enable_mcp_proposal: bool = False
    expires_at: datetime | None = None


class TokenPatch(Input):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    scope_mode: Literal["selected", "all"] | None = None
    mcp_ids: list[str] | None = None
    discovery_mode: Literal["native", "discovery"] | None = None
    enable_resource_tools: bool | None = None
    enable_mcp_proposal: bool | None = None
    expires_at: datetime | None = None
    disabled: bool | None = None


def verify_password(value, encoded):
    if not encoded:
        return False
    try:
        return hasher.verify(encoded, value)
    except VerificationError:
        return False


async def check_email(s, email, exclude=None):
    value = (email or "").strip()
    if value:
        statement = select(User.id).where(func.lower(func.trim(User.email)) == value.lower())
        if exclude:
            statement = statement.where(User.id != exclude)
        with s.no_autoflush:
            if await s.scalar(statement.limit(1)):
                raise HTTPException(409, "邮箱已被使用。可更换邮箱创建独立账户，或先登录原账户再绑定。")
    return value


async def commit_user(s):
    try:
        await s.flush()
    except IntegrityError:
        raise HTTPException(409, "Username already exists")


async def last_admin(s):
    count = await s.scalar(select(func.count()).select_from(User).where(
        User.role == "admin", User.disabled.is_(False)))
    if not count:
        raise HTTPException(409, "At least one enabled administrator is required")


async def remove_user(s, user):
    for prefix in ("oauth:", "credential:"):
        await s.execute(delete(SystemSetting).where(
            SystemSetting.key.startswith(prefix, autoescape=True),
            SystemSetting.key.endswith(":" + user.id, autoescape=True),
        ))
    await s.execute(delete(ApiToken).where(ApiToken.user_id == user.id))
    await s.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    await s.delete(user)


@router.get("/bootstrap")
async def bootstrap(request: Request):
    db = request.app.state.db
    async with db.session() as s:
        initialized = bool(await s.scalar(select(func.count()).select_from(User)))
    providers = getattr(request.app.state, "login_providers", None)
    return {"initialized": initialized,
            "oauth_providers": await providers(db) if initialized and providers else [],
            "oauth_registration_enabled": await get_setting(db, "oauth_registration_enabled", False),
            "mcp_oauth_enabled": await get_setting(db, "mcp_oauth_enabled", False),
            "registration_enabled": await get_setting(db, "registration_enabled", True),
            "title": await get_setting(db, "title", "MCP Manager")}


@router.post("/auth/register")
@audited("identity.register", target_type="user")
async def register(data: Register, request: Request):
    origin_check(request)
    db = request.app.state.db
    config = request.app.state.config
    await _rate_limiter(request).check(
        ("register", _request_ip(request)),
        config.registration_limit,
        config.registration_window,
        consume=True,
    )
    encoded = await _password_call(request, "hash", data.password)
    async with db.locked() as s:
        setting = await s.get(SystemSetting, "registration_enabled")
        if setting and not setting.value:
            raise HTTPException(403, "Registration is disabled")
        count = await s.scalar(select(func.count()).select_from(User))
        user = User(username=data.username, email=await check_email(s, data.email), password_hash=encoded,
                    role="admin" if count == 0 else "user")
        s.add(user)
        await commit_user(s)
        result = public(user)
    return result


@router.post("/auth/login")
@audited("identity.login", target_type="user")
async def login(data: Login, request: Request, response: Response):
    origin_check(request)
    db, config = request.app.state.db, request.app.state.config
    rate_key = ("login", _request_ip(request), data.username.casefold())
    await _rate_limiter(request).check(
        rate_key,
        config.login_failure_limit,
        config.login_failure_window,
    )
    days = await get_setting(db, "jwt_days", 30)
    async with db.session() as s:
        candidate = await s.scalar(select(User).where(User.username == data.username))
        snapshot = (
            candidate.id,
            candidate.password_hash,
            candidate.auth_version,
            candidate.disabled,
        ) if candidate else None
    verified = bool(
        snapshot
        and snapshot[1]
        and not snapshot[3]
        and await _password_call(request, "verify", data.password, snapshot[1])
    )
    if not verified:
        await _rate_limiter(request).record(
            rate_key,
            config.login_failure_limit,
            config.login_failure_window,
        )
        raise HTTPException(401, "Invalid username or password")
    async with db.locked() as s:
        user = await s.get(User, snapshot[0], populate_existing=True)
        if (
            user is None
            or user.disabled
            or user.password_hash != snapshot[1]
            or user.auth_version != snapshot[2]
        ):
            raise HTTPException(401, "Invalid username or password")
        issue_session(s, request, response, user, days)
        result = public(user)
    if center := getattr(request.app.state, "notifications", None):
        await center.login(request, user, "密码")
    return result


def issue_session(s, request, response, user, days):
    config = request.app.state.config
    expiry = now() + timedelta(days=float(days)) if days else None
    session = AuthSession(
        id=uid(), user_id=user.id, auth_version=user.auth_version, expires_at=expiry,
        ip_address=request.client.host[:64] if request.client else None,
        user_agent=(request.headers.get("user-agent") or "")[:1024] or None,
    )
    s.add(session)
    bind_actor(request, user)
    payload = {"sub": user.id, "jti": session.id, "iss": ISSUER, "aud": AUDIENCE, "iat": now()}
    if expiry:
        payload["exp"] = expiry
    encoded = jwt.encode(payload, config.jwt_secret, algorithm="HS256")
    csrf = secrets.token_urlsafe(32)
    max_age = int(float(days) * 86400) if days else 10 * 365 * 86400
    for name, value, http_only in (("mcp_session", encoded, True), ("mcp_csrf", csrf, False)):
        response.set_cookie(name, value, httponly=http_only, secure=config.cookie_secure,
                            samesite="lax", max_age=max_age, path="/")


CURRENT_USER = Depends(current_user)
ADMIN_USER = Depends(admin_user)


@router.post("/auth/logout")
@audited("identity.logout", target_type="user")
async def logout(request: Request, response: Response, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s)
        session = await s.get(AuthSession, request.state.session_id)
        session.revoked = True
    response.delete_cookie("mcp_session")
    response.delete_cookie("mcp_csrf")
    return {"ok": True}


@router.get("/me")
async def me(user=CURRENT_USER):
    return public(user)


@router.patch("/me")
@audited("user.update", target_type="user")
async def update_me(data: ProfilePatch, request: Request, user=CURRENT_USER):
    db = request.app.state.db
    values = data.model_dump(exclude_unset=True, exclude_none=True)
    password_snapshot = None
    encoded = None
    if data.password:
        async with db.session() as session:
            candidate = await session.get(User, user.id)
            password_snapshot = (candidate.password_hash, candidate.auth_version) if candidate else None
        if (
            password_snapshot is None
            or (password_snapshot[0] and (not data.current_password
                or not await _password_call(request, "verify", data.current_password, password_snapshot[0])))
        ):
            raise HTTPException(400, "Current password is incorrect")
        encoded = await _password_call(request, "hash", data.password)
    async with db.locked() as s:
        user = await revalidate_user(request, s)
        target = await s.get(User, user.id, populate_existing=True)
        if data.password:
            if (target.password_hash, target.auth_version) != password_snapshot:
                raise HTTPException(409, "Identity changed while updating password")
            target.password_hash = encoded
            target.auth_version += 1
            own = await s.get(AuthSession, request.state.session_id)
            own.auth_version = target.auth_version
        if "email" in values and values["email"] != target.email:
            values["email"] = await check_email(s, values["email"], target.id)
        for key in ("username", "email", "display_name", "avatar_url"):
            if key in values:
                setattr(target, key, values[key])
        await commit_user(s)
        return public(target)


@router.get("/me/sessions")
async def sessions(request: Request, user=CURRENT_USER):
    async with request.app.state.db.session() as s:
        rows = (await s.scalars(select(AuthSession).where(AuthSession.user_id == user.id))).all()
        return [dict(public(row), current=row.id == request.state.session_id,
                     active=not row.revoked and not expired(row.expires_at)
                     and row.auth_version == user.auth_version) for row in rows]


@router.post("/me/sessions/revoke-others")
@audited("identity.session.revoke", target_type="user")
async def revoke_other_sessions(request: Request, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        user = await revalidate_user(request, s)
        rows = (await s.scalars(select(AuthSession).where(
            AuthSession.user_id == user.id,
            AuthSession.id != request.state.session_id,
        ))).all()
        for item in rows:
            item.revoked = True
    return {"ok": True, "count": len(rows)}


@router.post("/me/sessions/delete-others")
@audited("identity.session.revoke", target_type="user")
async def delete_other_sessions(request: Request, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        user = await revalidate_user(request, s)
        rows = (await s.scalars(select(AuthSession).where(
            AuthSession.user_id == user.id,
            AuthSession.id != request.state.session_id,
        ))).all()
        for item in rows:
            await s.delete(item)
    return {"ok": True, "count": len(rows)}


@router.delete("/me/sessions/{session_id}")
@audited("identity.session.revoke", target_type="user")
async def revoke_session(session_id: str, request: Request, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        user = await revalidate_user(request, s)
        item = await s.get(AuthSession, session_id)
        if not item or item.user_id != user.id:
            raise HTTPException(404, "Session not found")
        item.revoked = True
    return {"ok": True}


@router.delete("/me/sessions/{session_id}/permanent")
@audited("identity.session.revoke", target_type="user")
async def delete_session(session_id: str, request: Request, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        user = await revalidate_user(request, s)
        item = await s.get(AuthSession, session_id)
        if not item or item.user_id != user.id:
            raise HTTPException(404, "Session not found")
        if item.id == request.state.session_id:
            raise HTTPException(409, "Cannot delete the current session")
        await s.delete(item)
    return {"ok": True}


def page_result(items, total, page, page_size):
    return {"items": [public(x) for x in items], "total": total, "page": page,
            "page_size": page_size, "total_pages": math.ceil(total / page_size)}


async def page_query(db, statement, model, page, page_size):
    if page < 1 or not 1 <= page_size <= 200:
        raise HTTPException(422, "page >= 1 and page_size between 1 and 200 required")
    async with db.session() as s:
        total = await s.scalar(select(func.count()).select_from(statement.subquery()))
        items = (await s.scalars(statement.order_by(model.created_at.desc(), model.id)
                                 .offset((page - 1) * page_size).limit(page_size))).all()
        return page_result(items, total, page, page_size)


@router.get("/users")
async def users(request: Request, q: str = "", page: int = 1, page_size: int = 20,
                role: str | None = None, disabled: bool | None = None, user=ADMIN_USER):
    statement = select(User)
    if q:
        statement = statement.where(or_(User.username.contains(q, autoescape=True),
                                       User.email.contains(q, autoescape=True)))
    if role:
        statement = statement.where(User.role == role)
    if disabled is not None:
        statement = statement.where(User.disabled == disabled)
    return await page_query(request.app.state.db, statement, User, page, page_size)


@router.get("/users/{user_id}/sessions")
async def user_sessions(user_id: str, request: Request, response: Response, user=ADMIN_USER,
                        page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
                        ids_only: bool = False):
    response.headers["Cache-Control"] = "no-store"
    async with request.app.state.db.session() as s:
        await revalidate_user(request, s, require_admin=True)
        return await admin_sessions.session_page(s, user_id, request.state.session_id, page, page_size, ids_only)


@router.post("/users/{user_id}/sessions/batch")
@audited("user.session.batch", target_type="user", id_param="user_id")
async def manage_user_sessions(user_id: str, data: admin_sessions.SessionBatch, request: Request,
                               response: Response, user=ADMIN_USER):
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s, require_admin=True)
        target = await s.get(User, user_id)
        if not target:
            raise HTTPException(404, "User not found")
        count = await admin_sessions.change_sessions(s, user_id, data)
        current_ended = request.state.session_id in data.ids
        enrich(target_name=target.username, details={"action": data.action, "count": count})
    if current_ended:
        response.delete_cookie("mcp_session")
        response.delete_cookie("mcp_csrf")
    return {"ok": True, "count": count, "current_ended": current_ended}


@router.post("/users/sessions/cleanup")
@audited("user.session.cleanup", target_type="user")
async def clean_user_sessions(data: admin_sessions.SelectedIds, request: Request, user=ADMIN_USER):
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s, require_admin=True)
        count = await admin_sessions.clean_inactive(s, data.ids)
        enrich(details={"ids": data.ids, "count": count})
    return {"ok": True, "count": count}


@router.post("/users")
@audited("user.create", target_type="user")
async def create_user(data: UserCreate, request: Request, user=ADMIN_USER):
    values = data.model_dump(exclude={"password"})
    encoded = await _password_call(request, "hash", data.password)
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s, require_admin=True)
        values["email"] = await check_email(s, values["email"])
        target = User(**values, password_hash=encoded)
        s.add(target)
        await commit_user(s)
        return public(target)


@router.post("/users/batch")
@audited("user.batch", target_type="user")
async def batch_users(data: Batch, request: Request, user=ADMIN_USER):
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s, require_admin=True)
        targets = (await s.scalars(select(User).where(User.id.in_(data.ids)))).all()
        revoked = await invalidate_users(s, targets) if data.action in {"delete", "disable"} else []
        for target in targets:
            if data.action == "delete":
                await remove_user(s, target)
            else:
                target.disabled = data.action == "disable"
                if target.disabled:
                    target.auth_version += 1
        await s.flush()
        await last_admin(s)
    for token_id in revoked:
        await revoke_token_leases(request, token_id)
    return {"ok": True, "count": len(targets)}


@router.patch("/users/{user_id}")
@audited("user.update", target_type="user", id_param="user_id")
async def patch_user(user_id: str, data: UserPatch, request: Request, user=ADMIN_USER):
    encoded = await _password_call(request, "hash", data.password) if data.password else None
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s, require_admin=True)
        target = await s.get(User, user_id)
        if not target:
            raise HTTPException(404, "User not found")
        old_role = target.role
        values = data.model_dump(exclude_unset=True, exclude_none=True, exclude={"current_password", "password"})
        enrich(details={"changed_fields": sorted(values), "changes": {
            key: {"old": getattr(target, key), "new": value} for key, value in values.items()
            if key in {"role", "disabled", "scope_mode", "mcp_ids"}}})
        if "email" in values and values["email"] != target.email:
            values["email"] = await check_email(s, values["email"], target.id)
        for key, value in values.items():
            setattr(target, key, value)
        if data.password:
            target.password_hash = encoded
        if data.password or "disabled" in values or "role" in values:
            target.auth_version += 1
        await commit_user(s)
        await last_admin(s)
        revoked = await invalidate_users(s, [target]) if target.disabled else []
        result = public(target)
    for token_id in revoked:
        await revoke_token_leases(request, token_id)
    if old_role != target.role:
        await request.app.state.logs.audit("user.role_change", user.id,
            {"old_role": old_role, "new_role": target.role}, target_type="user", target_id=user_id,
            target_name=target.username)
    return result


@router.delete("/users/{user_id}")
@audited("user.delete", target_type="user", id_param="user_id")
async def delete_user(user_id: str, request: Request, user=ADMIN_USER):
    async with request.app.state.db.locked() as s:
        await revalidate_user(request, s, require_admin=True)
        target = await s.get(User, user_id)
        if not target:
            raise HTTPException(404, "User not found")
        enrich(target_name=target.username)
        revoked = await invalidate_users(s, [target])
        await remove_user(s, target)
        await s.flush()
        await last_admin(s)
    for token_id in revoked:
        await revoke_token_leases(request, token_id)
    return {"ok": True}


async def scope_check(db, owner, mode, ids):
    if mode == "selected" and not set(ids) <= await effective_mcp_ids(db, owner):
        raise HTTPException(403, "Token scope exceeds owner permissions")


def mint_token():
    secret = "mcpm_" + secrets.token_urlsafe(36)
    return secret, hashlib.sha256(secret.encode()).hexdigest(), secret[:16]


async def owned_token(s, token_id, user):
    token = await s.get(ApiToken, token_id)
    if not token or (user.role != "admin" and token.user_id != user.id):
        raise HTTPException(404, "Token not found")
    return token


@router.get("/tokens")
async def tokens(request: Request, q: str = "", page: int = 1, page_size: int = 20,
                 disabled: bool | None = None, view: Literal["mine", "all"] = "mine",
                 username: str = "", user_id: str | None = None, user=CURRENT_USER):
    if page < 1 or not 1 <= page_size <= 200:
        raise HTTPException(422, "page >= 1 and page_size between 1 and 200 required")
    statement = select(ApiToken, User.username).join(User, User.id == ApiToken.user_id)
    if view == "all":
        if user.role != "admin":
            raise HTTPException(403, "Administrator required for all token owners")
        if user_id:
            statement = statement.where(ApiToken.user_id == user_id)
        if username:
            statement = statement.where(func.lower(User.username).contains(username.lower(), autoescape=True))
    else:
        if username or user_id:
            raise HTTPException(422, "Owner filters require view=all")
        statement = statement.where(ApiToken.user_id == user.id)
    if q:
        statement = statement.where(ApiToken.name.contains(q, autoescape=True))
    if disabled is not None:
        statement = statement.where(ApiToken.disabled == disabled)
    db = request.app.state.db
    async with db.session() as session:
        total = await session.scalar(select(func.count()).select_from(statement.subquery()))
        rows = (await session.execute(
            statement.order_by(ApiToken.created_at.desc(), ApiToken.id)
            .offset((page - 1) * page_size).limit(page_size)
        )).all()
    result = {
        "items": [public(token) | {"username": owner_name} for token, owner_name in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": math.ceil(total / page_size),
    }
    if await get_setting(db, "mcp_oauth_enabled", False):
        async with db.session() as session:
            ids = [item["id"] for item in result["items"]]
            counts = dict((await session.execute(select(Grant.api_token_id, func.count()).where(
                Grant.api_token_id.in_(ids), Grant.status == "active").group_by(Grant.api_token_id))).all())
        for item in result["items"]:
            item["oauth_count"] = counts.get(item["id"], 0)
    logs = getattr(request.app.state, "logs", None)
    counts = await logs.token_counts([x["id"] for x in result["items"]]) if logs else {}
    for item in result["items"]:
        item.update(counts.get(item["id"], {"call_count": 0, "success_count": 0, "failed_count": 0}))
    return result


@router.post("/tokens")
@audited("token.create", target_type="token")
async def create_token(data: TokenCreate, request: Request, response: Response, user=CURRENT_USER):
    db = request.app.state.db
    async with db.locked() as s:
        user = await revalidate_user(request, s)
        owner_id = data.user_id or user.id
        if owner_id != user.id and user.role != "admin":
            raise HTTPException(403, "Cannot create tokens for another user")
        owner = await s.get(User, owner_id)
        if not owner or owner.disabled:
            raise HTTPException(400, "Token owner is unavailable")
        if data.enable_mcp_proposal and (user.role != "admin" or owner.role != "admin"):
            raise HTTPException(403, "Only administrators may create proposal-enabled tokens")
        await scope_check(db, owner, data.scope_mode, data.mcp_ids)
        secret, digest, prefix = mint_token()
        token = ApiToken(**data.model_dump(exclude={"user_id"}), user_id=owner_id,
                         token_hash=digest, token_secret=encrypt_token_secret(request.app.state.config, secret),
                         prefix=prefix)
        s.add(token)
        await s.flush()
        response.headers["Cache-Control"] = "no-store"
        return dict(public(token), token=secret)


async def invalidate_users(session, users):
    ids = [user.id for user in users]
    await revoke_grants(session, "owner_disabled", Grant.user_id.in_(ids))
    return list(await session.scalars(select(ApiToken.id).where(ApiToken.user_id.in_(ids))))


async def revoke_token_leases(request, token_id):
    state = request.app.state
    if hasattr(state, "runtime"):
        await state.runtime.revoke(token_id=token_id)
    if hasattr(state, "gateway"):
        await state.gateway.revoke(token_id=token_id)


@router.get("/tokens/{token_id}/secret")
@audited("token.secret.reveal", target_type="token", id_param="token_id")
async def reveal_token_secret(token_id: str, request: Request, response: Response, user=CURRENT_USER):
    async with request.app.state.db.locked() as session:
        user = await revalidate_user(request, session)
        token = await owned_token(session, token_id, user)
        secret = decrypt_token_secret(request.app.state.config, token.token_secret) if token.token_secret else None
        enrich(target_name=token.name)
    if secret is None:
        return JSONResponse(
            {
                "detail": "This legacy token secret cannot be recovered; rotate it once.",
                "code": "token_secret_unavailable",
            },
            status_code=409,
            headers={"Cache-Control": "no-store"},
        )
    response.headers["Cache-Control"] = "no-store"
    return {"token": secret}


@router.patch("/tokens/{token_id}")
@audited("token.update", target_type="token", id_param="token_id")
async def patch_token(token_id: str, data: TokenPatch, request: Request, user=CURRENT_USER):
    db = request.app.state.db
    async with db.locked() as s:
        user = await revalidate_user(request, s)
        token = await owned_token(s, token_id, user)
        owner = await s.get(User, token.user_id)
        values = data.model_dump(exclude_unset=True)
        if values.get("enable_mcp_proposal") and (user.role != "admin" or owner.role != "admin"):
            raise HTTPException(403, "Only administrators may enable MCP proposals")
        already_expired = expired(token.expires_at)
        scope_changed = ((data.scope_mode is not None and data.scope_mode != token.scope_mode)
                         or (data.mcp_ids is not None and set(data.mcp_ids) != set(token.mcp_ids)))
        enrich(target_name=token.name, details={"changed_fields": sorted(values), "changes": {
            key: {"old": getattr(token, key), "new": value} for key, value in values.items()
            if key in {"disabled", "scope_mode", "mcp_ids", "enable_resource_tools", "enable_mcp_proposal", "expires_at"}}})
        for key, value in values.items():
            if value is not None or key == "expires_at":
                setattr(token, key, value)
        if scope_changed:
            await scope_check(db, owner, token.scope_mode, token.mcp_ids)
        await s.flush()
        result = public(token)
        if already_expired or token.disabled or expired(token.expires_at):
            await revoke_grants(s, "token_disabled", Grant.api_token_id == token.id)
        revoke = (already_expired or token.disabled or expired(token.expires_at) or scope_changed
                  or "discovery_mode" in values or "enable_resource_tools" in values
                  or "enable_mcp_proposal" in values)
    if revoke:
        await revoke_token_leases(request, token_id)
    return result


@router.delete("/tokens/{token_id}")
@audited("token.delete", target_type="token", id_param="token_id")
async def delete_token(token_id: str, request: Request, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        user = await revalidate_user(request, s)
        token = await owned_token(s, token_id, user)
        enrich(target_name=token.name)
        await s.delete(token)
    await revoke_token_leases(request, token_id)
    return {"ok": True}


@router.post("/tokens/{token_id}/rotate")
@audited("token.rotate", target_type="token", id_param="token_id")
async def rotate_token(token_id: str, request: Request, response: Response, user=CURRENT_USER):
    async with request.app.state.db.locked() as s:
        user = await revalidate_user(request, s)
        token = await owned_token(s, token_id, user)
        await revoke_grants(s, "token_rotated", Grant.api_token_id == token.id)
        secret, token.token_hash, token.prefix = mint_token()
        token.token_secret = encrypt_token_secret(request.app.state.config, secret)
        result = dict(public(token), token=secret)
    await revoke_token_leases(request, token_id)
    response.headers["Cache-Control"] = "no-store"
    return result
