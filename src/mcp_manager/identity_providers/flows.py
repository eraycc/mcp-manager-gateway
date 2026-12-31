"""Single-use OAuth callbacks, separate from the local account transaction."""
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select

from ..database import SystemSetting, User, now
from ..identity.access import expired, revalidate_user
from ..identity.identity import issue_session
from ..identity.oauth_common import digest
from ..identity.token_secrets import encrypt_token_secret
from ..persistence.login_models import Flow, Pending, Provider
from . import protocol
from .bindings import bind, by_subject, confirm, step_up
from .common import PrivateRoute, audit, limit, payload
from .platforms import ME, ROOT, callback, flag, options

FLOW_SECONDS = 30 * 60

router = APIRouter(route_class=PrivateRoute)
PENDING_COOKIE = "mmg_pending"


def destination(consent_id):
    return "/#/oauth-consent?request_id=" + consent_id if consent_id else "/#/dashboard"


def cookie(response, name, value, secure, seconds):
    response.set_cookie(name, value, max_age=seconds, httponly=True, secure=secure, samesite="lax", path="/")


async def login(session, user, request, response):
    days = await session.get(SystemSetting, "jwt_days")
    issue_session(session, request, response, user, days.value if days else 30)


async def available(session, row, revision=None):
    if (not row or not row.enabled or not await flag(session, "oauth_login_enabled")
            or revision is not None and revision != row.revision):
        raise HTTPException(400, "登录方式不可用或已变更，请重试")


@router.get(ROOT + "/{slug}/start")
@router.post(ME + "/{provider_id}/start")
async def start(request: Request, slug: str = "", provider_id: str = "", request_id: str = ""):
    state = request.app.state
    binding = request.method == "POST"
    await limit(request, "start", slug or provider_id)
    if request_id and not re.fullmatch(r"[a-zA-Z0-9_-]{43}", request_id):
        raise HTTPException(400, "无效授权请求")
    snapshot = await step_up(request, await payload(request)) if binding else None
    token = secrets.token_urlsafe(32)
    browser = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    async with state.db.locked() as session:
        actor = await confirm(request, session, snapshot) if binding else None
        row = (await session.get(Provider, provider_id) if binding else
               await session.scalar(select(Provider).where(Provider.slug == slug)))
        await available(session, row)
        flow = Flow(state_hash=digest(token), browser_hash=digest(browser), intent="bind" if binding else "login",
                    provider_id=row.id, revision=row.revision, user_id=actor.id if actor else None,
                    session_id=request.state.session_id if binding else None, nonce=secrets.token_urlsafe(32),
                    redirect_uri=callback(state, row.slug), consent_id=request_id if not binding else "",
                    expires_at=now() + timedelta(seconds=FLOW_SECONDS),
                    code_verifier_encrypted=encrypt_token_secret(state.config, verifier) if options(row).use_pkce else None)
        session.add(flow)
        url = protocol.authorization_url(row, flow, token, verifier)
    if binding:
        return {"url": url}
    response = RedirectResponse(url, 302)
    cookie(response, "mmg_login_" + token, browser, flow.redirect_uri.startswith("https:"), FLOW_SECONDS)
    return response


async def binding_actor(request, session, flow):
    actor = await revalidate_user(request, session)
    if actor.id != flow.user_id or request.state.session_id != flow.session_id:
        raise HTTPException(403, "绑定会话已更改，请重新发起")
    return actor


async def consume(request, slug, token):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        raise HTTPException(400, "登录请求无效")
    state = request.app.state
    async with state.db.locked() as session:
        flow = await session.scalar(select(Flow).where(Flow.state_hash == digest(token)))
        if not flow:
            raise HTTPException(400, "登录请求无效，请重新发起")
        if flow.consumed_at:
            raise HTTPException(400, "登录请求已处理，请勿重复提交；如未完成请重新发起")
        if expired(flow.expires_at):
            raise HTTPException(400, "登录请求已过期，请重新发起")
        row = await session.get(Provider, flow.provider_id)
        await available(session, row, flow.revision)
        if row.slug != slug or flow.redirect_uri != callback(state, row.slug):
            raise HTTPException(400, "登录平台或回调地址不匹配")
        if flow.intent == "bind":
            await binding_actor(request, session, flow)
        elif not secrets.compare_digest(flow.browser_hash, digest(request.cookies.get("mmg_login_" + token, ""))):
            raise HTTPException(400, "请在发起登录的浏览器中继续")
        flow.consumed_at = now()
    return row, flow


async def complete(request, provider, flow, subject, profile):
    state = request.app.state
    async with state.db.locked() as session:
        row = await session.get(Provider, provider.id)
        await available(session, row, flow.revision)
        if flow.intent == "bind":
            actor = await binding_actor(request, session, flow)
            await bind(session, actor, row, subject, profile)
            action = "bind"
            response = RedirectResponse("/#/profile", 302)
        elif link := await by_subject(session, row, subject):
            actor = await session.get(User, link.user_id)
            if not actor or actor.disabled:
                raise HTTPException(403, "账户不可用")
            await bind(session, actor, row, subject, profile, login=True)
            action = "login"
            response = RedirectResponse(destination(flow.consent_id), 302)
            await login(session, actor, request, response)
        else:
            if not await flag(session, "oauth_registration_enabled"):
                raise HTTPException(403, "尚未绑定。请先登录已有账户，在个人资料中绑定，或联系管理员。")
            raw = secrets.token_urlsafe(32)
            session.add(Pending(token_hash=digest(raw), csrf_hash=digest("csrf-" + raw), provider_id=row.id,
                                revision=row.revision, provider_user_id=subject, profile_snapshot=profile,
                                consent_id=flow.consent_id, expires_at=now() + timedelta(minutes=15)))
            response = RedirectResponse("/#/oauth-register", 302)
            cookie(response, PENDING_COOKIE, raw, flow.redirect_uri.startswith("https:"), 900)
            return response
    await audit(request, action, row.slug, actor.id)
    if action == "login" and (center := getattr(state, "notifications", None)):
        await center.login(request, actor, row.slug)
    return response


@router.get(ROOT + "/{slug}/callback")
async def finish(slug: str, request: Request):
    await limit(request, "callback", slug)
    query = request.query_params
    token = query.get("state", "")
    try:
        if len(query.multi_items()) != len(query):
            raise HTTPException(400, "登录参数重复")
        row, flow = await consume(request, slug, token)
        code = query.get("code")
        if not code or len(code) > 4096 or "error" in query:
            raise HTTPException(400, "登录已取消或授权码无效")
        if "iss" in query and query["iss"] != options(row).issuer:
            raise HTTPException(400, "签发者不匹配")
        subject, profile = await protocol.exchange(request.app.state, row, flow, code)
        response = await complete(request, row, flow, subject, profile)
        if flow.intent == "login":
            response.delete_cookie("mmg_login_" + token)
        return response
    except HTTPException as exc:
        status, message = exc.status_code, exc.detail
        failure = message
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError, KeyError, OverflowError) as exc:
        status, message = 400, "第三方认证失败，请重试或联系管理员核对配置"
        # Retain protocol diagnostics without auditing arbitrary exception text.
        reason = str(exc) if isinstance(exc, protocol.ExchangeError) else ""
        failure = reason if re.fullmatch(r"[A-Za-z0-9_+./-]{1,96}", reason) else type(exc).__name__
    await audit(request, "login_failed", slug[:48], result="rejected",
                reason_code=failure[:128], error_type=failure[:128])
    if "text/html" in request.headers.get("accept", ""):
        return RedirectResponse("/#/oauth-error?" + urlencode({"reason": message}), 302)
    raise HTTPException(status, message)


async def cleanup(db):
    async with db.locked() as session:
        for table in (Flow, Pending):
            await session.execute(delete(table).where(table.expires_at < now()))
