"""Confirm a remote profile before creating a local account."""
import re
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import select

from ..database import User, now
from ..identity.access import expired, origin_check
from ..identity.identity import ProfilePatch, _password_call, check_email, commit_user
from ..identity.oauth_common import digest
from ..persistence.login_models import Pending, Provider
from .bindings import bind, by_subject
from .common import PrivateRoute, audit, limit, payload
from .flows import PENDING_COOKIE, available, destination, login
from .platforms import ROOT, flag

router = APIRouter(route_class=PrivateRoute)


async def pending(request, session):
    raw = request.cookies.get(PENDING_COOKIE, "")
    item = await session.scalar(select(Pending).where(Pending.token_hash == digest(raw)))
    if not item or item.consumed_at or expired(item.expires_at):
        raise HTTPException(400, "注册请求无效或已过期，请重新登录")
    row = await session.get(Provider, item.provider_id)
    await available(session, row, item.revision)
    if not await flag(session, "oauth_registration_enabled"):
        raise HTTPException(403, "第三方注册已关闭")
    return item, row


async def suggest(session, value):
    name = re.sub(r"\s+", "", value)[:56]
    if len(name) < 3 or not name.isprintable():
        name = "user"
    for i in range(12):
        candidate = name + (str(i) if i else "")
        if not await session.scalar(select(User.id).where(User.username == candidate)):
            return candidate
    return name + secrets.token_hex(4)


@router.get(ROOT + "/pending")
async def preview(request: Request):
    await limit(request, "preview")
    async with request.app.state.db.session() as session:
        item, row = await pending(request, session)
        info = item.profile_snapshot
        return info | {"username": await suggest(session, info["username"]), "provider": row.name,
                       "csrf": item.csrf_hash}


@router.post(ROOT + "/pending")
async def register(request: Request):
    origin_check(request)
    await limit(request, "register")
    data = await payload(request)
    csrf = data.pop("csrf", None)
    if not isinstance(csrf, str) or not csrf.isascii():
        raise HTTPException(403, "注册请求无效")
    try:
        if data.get("password") == "":
            data.pop("password")
        form = ProfilePatch.model_validate(data)
    except ValidationError:
        raise HTTPException(422, "请检查用户名、头像地址和密码长度") from None
    if not form.username:
        raise HTTPException(422, "请填写用户名")
    db = request.app.state.db
    async with db.session() as session:
        item, _ = await pending(request, session)
        if not secrets.compare_digest(csrf, item.csrf_hash):
            raise HTTPException(403, "注册请求已更改")
    encoded = await _password_call(request, "hash", form.password) if form.password else None
    async with db.locked() as session:
        item, row = await pending(request, session)
        if not secrets.compare_digest(csrf, item.csrf_hash):
            raise HTTPException(403, "注册请求已更改")
        if await by_subject(session, row, item.provider_user_id):
            raise HTTPException(409, "此账号已绑定，请重新登录")
        if not await session.scalar(select(User.id).where(User.role == "admin", User.disabled.is_(False))):
            raise HTTPException(403, "请先由管理员初始化")
        if await session.scalar(select(User.id).where(User.username == form.username)):
            raise HTTPException(409, "用户名已占用，可改用 " + await suggest(session, form.username))
        email = await check_email(session, form.email)
        actor = User(username=form.username, display_name=form.display_name, avatar_url=form.avatar_url,
                     email=email, password_hash=encoded, role="user")
        session.add(actor)
        await commit_user(session)
        await bind(session, actor, row, item.provider_user_id, item.profile_snapshot, login=True)
        item.consumed_at = now()
        response = JSONResponse({"redirect": destination(item.consent_id)})
        response.delete_cookie(PENDING_COOKIE)
        await login(session, actor, request, response)
    await audit(request, "register", row.slug, actor.id)
    return response
