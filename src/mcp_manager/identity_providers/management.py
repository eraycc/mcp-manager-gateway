"""Administrator-only provider setup and discovery."""
import re

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select

from ..database import now, uid
from ..identity.access import admin_user, revalidate_user
from ..identity.oauth_common import issuer
from ..identity.token_secrets import encrypt_token_secret
from ..persistence.login_models import Binding, Provider
from .common import PrivateRoute, audit, limit, payload
from .platforms import ADMIN, RESERVED, admin_view, validate
from .protocol import discover

router = APIRouter(route_class=PrivateRoute)


@router.get(ADMIN)
async def list_providers(request: Request):
    state = request.app.state
    async with state.db.session() as session:
        await revalidate_user(request, session, require_admin=True)
        rows = await session.execute(select(Provider, func.count(Binding.id))
                                     .outerjoin(Binding, Provider.id == Binding.provider_id)
                                     .group_by(Provider.id).order_by(Provider.sort_order, Provider.slug))
        items = [admin_view(state, row, count) for row, count in rows]
    try:
        origin = issuer(state)
    except HTTPException:
        origin = ""
    return {"items": items, "origin": origin}


@router.post(ADMIN + "/discovery")
async def discovery(request: Request):
    await admin_user(request)
    await limit(request, "discovery")
    data = await payload(request)
    try:
        return await discover(data.get("discovery_url") or data.get("issuer"))
    except (ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(422, "无法读取可信的 OIDC 发现文档，请核对签发者和端点") from None


async def load(session, provider_id):
    row = await session.get(Provider, provider_id)
    if not row:
        raise HTTPException(404, "平台不存在")
    count = await session.scalar(select(func.count()).where(Binding.provider_id == row.id))
    return row, count


@router.get(ADMIN + "/{provider_id}")
async def detail(provider_id: str, request: Request):
    async with request.app.state.db.session() as session:
        await revalidate_user(request, session, require_admin=True)
        return admin_view(request.app.state, *await load(session, provider_id))


def apply(state, row, data, count):
    if data.pop("revision", row.revision) != row.revision:
        raise HTTPException(409, "配置已变更，请刷新后重试")
    row.name = data.pop("name", row.name)
    row.sort_order = data.pop("sort_order", row.sort_order)
    row.enabled = data.pop("enabled", row.enabled)
    if (not isinstance(row.name, str) or not 1 <= len(row.name.strip()) <= 64 or not row.name.isprintable()
            or type(row.sort_order) is not int or not -9999 <= row.sort_order <= 9999 or type(row.enabled) is not bool):
        raise HTTPException(422, "请检查名称、排序及启用状态")
    secret = data.pop("client_secret", "")
    if not isinstance(secret, str) or len(secret) > 4096 or (secret and not secret.strip()):
        raise HTTPException(422, "密钥格式不正确")
    if (not secret and row.client_secret_encrypted and row.preset_key in {"oidc", "custom"}
            and data.get("token_endpoint", row.settings.get("token_endpoint")) != row.settings.get("token_endpoint")):
        raise HTTPException(422, "变更令牌端点时请重新填写密钥")
    if secret:
        row.client_secret_encrypted = encrypt_token_secret(state.config, secret)
    if row.enabled:
        issuer(state)
    row.settings = validate(row, data, count)
    if row.settings["auth_style"] == "none":
        row.client_secret_encrypted = None
    row.revision, row.updated_at = uid(), now()


@router.post(ADMIN, status_code=201)
@router.patch(ADMIN + "/{provider_id}")
async def save(request: Request, provider_id: str | None = None):
    data = await payload(request)
    state = request.app.state
    creating = request.method == "POST"
    async with state.db.locked() as session:
        actor = await revalidate_user(request, session, require_admin=True)
        if creating:
            slug = data.pop("slug", "")
            if not isinstance(slug, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,47}", slug):
                raise HTTPException(422, "平台标识仅允许字母、数字和连字符")
            slug = slug.lower()
            if slug in RESERVED:
                raise HTTPException(422, "该标识已保留")
            if await session.scalar(select(Provider.id).where(Provider.slug == slug)):
                raise HTTPException(409, "平台标识已存在")
            row = Provider(slug=slug, name="", preset_key="custom", enabled=False, settings={}, sort_order=100)
            count = 0
            session.add(row)
        else:
            row, count = await load(session, provider_id)
        apply(state, row, data, count)
        await session.flush()
        result = admin_view(state, row, count)
    await audit(request, "provider.create" if creating else "provider.update", row.slug, actor.id)
    return result


@router.delete(ADMIN + "/{provider_id}")
async def remove(provider_id: str, request: Request):
    async with request.app.state.db.locked() as session:
        actor = await revalidate_user(request, session, require_admin=True)
        row, count = await load(session, provider_id)
        if row.preset_key != "custom" or count:
            raise HTTPException(409, "预设平台不可删除，自定义平台须先解除全部绑定")
        await session.delete(row)
    await audit(request, "provider.delete", row.slug, actor.id)
    return {"ok": True}
