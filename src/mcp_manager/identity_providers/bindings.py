"""Account links with one identity per user/provider and recent authentication."""
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select

from ..database import AuthSession, User, now
from ..identity.access import revalidate_user
from ..identity.identity import _password_call
from ..persistence.login_models import Binding, Provider
from .common import PrivateRoute, audit, limit, payload
from .platforms import ME, enabled, visible

router = APIRouter(route_class=PrivateRoute)
USERS = "/api/v1/users/{user_id}/oauth-bindings"


async def bound_platform_count(session, user_id):
    """One binding per user and platform, including links to disabled providers."""
    return await session.scalar(
        select(func.count()).select_from(Binding).where(Binding.user_id == user_id)
    )


async def step_up(request, data):
    # Password verification happens before locking. Check the same actor,
    # session and password version again in the write transaction.
    async with request.app.state.db.session() as session:
        user = await revalidate_user(request, session)
        auth = await session.get(AuthSession, request.state.session_id)
        snapshot = user.id, auth.id, user.auth_version
    await limit(request, "confirm", user.id)
    if user.password_hash:
        password = data.get("current_password")
        if (not isinstance(password, str) or not 1 <= len(password) <= 1024
                or not await _password_call(request, "verify", password, user.password_hash)):
            raise HTTPException(403, "请确认当前密码")
    elif auth.created_at < now() - timedelta(minutes=10):
        raise HTTPException(403, "请重新登录，在 10 分钟内完成操作")
    return snapshot


async def confirm(request, session, snapshot):
    user = await revalidate_user(request, session)
    if (user.id, request.state.session_id, user.auth_version) != snapshot:
        raise HTTPException(403, "登录状态已变更")
    return user


async def by_subject(session, provider, subject):
    return await session.scalar(select(Binding).where(
        Binding.provider_id == provider.id, Binding.provider_user_id == subject))


async def bind(session, user, provider, subject, profile, *, login=False):
    existing = await by_subject(session, provider, subject)
    if existing and existing.user_id != user.id:
        raise HTTPException(409, "该第三方账号已绑定，无法转移")
    item = existing or await session.scalar(select(Binding).where(
        Binding.provider_id == provider.id, Binding.user_id == user.id))
    if not item:
        item = Binding(user_id=user.id, provider_id=provider.id)
        session.add(item)
    item.provider_user_id, item.snapshot, item.updated_at = subject, profile, now()
    if login:
        item.last_login_at = now()


@router.get(ME)
@router.get(USERS)
async def overview(request: Request, user_id: str | None = None):
    admin = "user_id" in request.path_params
    async with request.app.state.db.session() as session:
        actor = await revalidate_user(request, session, require_admin=admin)
        target = await session.get(User, user_id) if admin else actor
        if not target:
            raise HTTPException(404, "用户不存在")
        available = {p.id: visible(p) for p in await enabled(session)}
        items = []
        rows = await session.execute(select(Binding, Provider).join(Provider).where(Binding.user_id == target.id))
        for link, provider in rows:
            items.append({"id": link.id, "provider_id": provider.id, "provider": visible(provider),
                          "active": provider.id in available, "provider_user_id": link.provider_user_id,
                          "created_at": link.created_at, "last_login_at": link.last_login_at,
                          **{"provider_" + k: v for k, v in link.snapshot.items()}})
            available.pop(provider.id, None)
        return {"items": items, "available": [] if admin else list(available.values()),
                "has_password": bool(target.password_hash)}


@router.delete(ME + "/{binding_id}")
@router.delete(USERS + "/{binding_id}")
async def unbind(binding_id: str, request: Request, user_id: str | None = None):
    admin = "user_id" in request.path_params
    data = await payload(request, optional=True)
    snapshot = None if admin else await step_up(request, data)
    async with request.app.state.db.locked() as session:
        actor = (await revalidate_user(request, session, require_admin=True)
                 if admin else await confirm(request, session, snapshot))
        target = await session.get(User, user_id) if admin else actor
        item = await session.get(Binding, binding_id)
        if not target or not item or item.user_id != target.id:
            raise HTTPException(404, "绑定不存在")
        if not target.password_hash:
            ids = [p.id for p in await enabled(session)]
            remaining = await session.scalar(select(Binding.id).where(
                Binding.user_id == target.id, Binding.id != item.id, Binding.provider_id.in_(ids)))
            if not remaining and not (admin and actor.id != target.id and data.get("confirm_lockout") is True):
                raise HTTPException(409, "这是最后一种可用登录方式，请先设置密码或绑定其他平台")
        platform = await session.get(Provider, item.provider_id)
        await session.delete(item)
    await audit(request, "unbind", platform.slug, actor.id, user_id=target.id, result="admin" if admin else "self")
    return {"ok": True}
