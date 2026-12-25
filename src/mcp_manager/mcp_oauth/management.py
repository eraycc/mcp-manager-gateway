"""Console queries and mutations. Never serialize credential or session records."""
import json
import math

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, func, or_, select

from ..database import ApiToken, SystemSetting, User, invalidate_setting_cache
from ..identity.access import revalidate_user
from ..identity.identity import owned_token
from ..persistence.mcp_oauth import Client, Code, Grant, Token
from ..persistence.oauth_grants import revoke_grants
from . import clients
from .http import OAuthRoute, audit, body
from .policy import disconnect, issuer, require

router = APIRouter(route_class=OAuthRoute)
CLIENTS = "/api/v1/oauth-mcp-clients"
GRANTS = "/api/v1/tokens/{token_id}/oauth-grants"


async def page_of(session, query, page, page_size):
    if page < 1 or page > 1000000 or not 1 <= page_size <= 100:
        raise HTTPException(422, "Invalid page")
    total = await session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = (await session.execute(query.offset((page - 1) * page_size).limit(page_size))).all()
    return rows, {"total": total, "page": page, "page_size": page_size, "total_pages": math.ceil(total / page_size)}


def contains(q, *columns):
    if len(q) > 200:
        raise HTTPException(422, "Search is too long")
    return or_(*(func.lower(column).contains(q.lower(), autoescape=True) for column in columns))


@router.get(CLIENTS)
async def registered(request: Request, q: str = "", kind: str = "", user: str = "",
                     page: int = 1, page_size: int = 20):
    state = request.app.state
    async with state.db.session() as session:
        await revalidate_user(request, session, require_admin=True)
        query = select(Client).where(Client.kind.not_in(("dcr_deleted", "preregistered_deleted"))).order_by(Client.created_at.desc(), Client.id)
        if kind:
            query = query.where(Client.kind == kind)

        def bound(*conditions):
            return select(Grant.client_id).join(User, Grant.user_id == User.id).join(
                ApiToken, (Grant.api_token_id == ApiToken.id) & (ApiToken.user_id == User.id)).where(
                Grant.status == "active", *conditions)

        if user:
            query = query.where(Client.client_id.in_(bound(User.username == user)))
        if q:
            query = query.where(or_(contains(q, Client.name, Client.client_id),
                                    Client.client_id.in_(bound(contains(q, User.username, ApiToken.name)))))
        rows, info = await page_of(session, query, page, page_size)
        ids = [row.client_id for row, in rows]
        bindings = {}
        for client_id, username, token_name, count in (await session.execute(
                select(Grant.client_id, User.username, ApiToken.name, func.count())
                .join(User, Grant.user_id == User.id)
                .join(ApiToken, (Grant.api_token_id == ApiToken.id) & (ApiToken.user_id == User.id))
                .where(Grant.client_id.in_(ids), Grant.status == "active")
                .group_by(Grant.client_id, User.username, ApiToken.name)
                .order_by(User.username, ApiToken.name))).all():
            bindings.setdefault(client_id, []).append(
                {"username": username, "token_name": token_name, "active_grants": count})
        info["users"] = list((await session.scalars(
            select(User.username).join(Grant, Grant.user_id == User.id)
            .where(Grant.status == "active").distinct().order_by(User.username))).all())
        info["items"] = [clients.describe(row) | {
            "active_grants": sum(b["active_grants"] for b in bindings.get(row.client_id, [])),
            "bindings": bindings.get(row.client_id, []),
            "created_at": row.created_at, "last_used_at": row.last_used_at,
        } for row, in rows]
    try:
        info["origin"] = issuer(state)
        info["ready"] = True
    except HTTPException:
        info.update(origin="", ready=False)
    return info


@router.get("/api/v1/oauth-mcp-grants")
async def authorizations(request: Request, q: str = "", kind: str = "", status: str = "active",
                         page: int = 1, page_size: int = 20):
    async with request.app.state.db.session() as session:
        await revalidate_user(request, session, require_admin=True)
        query = (select(Grant, User.username, ApiToken.name)
                 .join(User, Grant.user_id == User.id)
                 .join(ApiToken, (Grant.api_token_id == ApiToken.id) & (ApiToken.user_id == User.id))
                 .order_by(Grant.updated_at.desc(), Grant.id))
        if kind:
            query = query.where(Grant.client_kind == kind)
        if status:
            query = query.where(Grant.status == status)
        if q:
            query = query.where(contains(q, Grant.client_id, Grant.client_name_snapshot, User.username, ApiToken.name))
        rows, info = await page_of(session, query, page, page_size)
        info["items"] = [{
            "id": g.id, "client_id": g.client_id, "client_name": g.client_name_snapshot, "kind": g.client_kind,
            "client_host": g.client_host, "redirect_host": g.redirect_host, "username": username,
            "token_name": name, "api_token_id": g.api_token_id, "scope": g.scope, "status": g.status,
            "created_at": g.created_at, "last_used_at": g.last_used_at, "revoked_at": g.revoked_at,
            "reason": g.revoke_reason,
        } for g, username, name in rows]
    return info


@router.patch(CLIENTS + "/{client_id}")
@router.delete(CLIENTS + "/{client_id}")
async def modify(client_id: str, request: Request):
    state = request.app.state
    remove = request.method == "DELETE"
    data = {} if remove else await body(request)
    async with state.db.locked() as session:
        admin = await revalidate_user(request, session, require_admin=True)
        row = await session.get(Client, client_id)
        if not row:
            raise HTTPException(404, "Unknown client")
        if remove and row.kind in ("dcr", "preregistered"):
            # Tombstone: DCR clients (ChatGPT) cache their client_id and
            # never re-register, so keep the registration restorable on the
            # next authorize instead of failing invalid_client forever.
            # Grants are still revoked below; consent is required again.
            # A preregistered tombstone instead blocks the DCR auto-restore
            # path, so deleting one stays final.
            row.kind, row.disabled = row.kind + "_deleted", True
        elif remove:
            await session.delete(row)
        else:
            if type(data.get("disabled", False)) is not bool:
                raise clients.Invalid()
            if data.keys() - {"disabled"}:
                if row.kind != "preregistered" or data.keys() - {"disabled", "client_name", "redirect_uris", "scope"}:
                    raise clients.Invalid()
                fields = clients.validate(clients.describe(row) | data)
                for key, value in fields.items():
                    setattr(row, key, value)
            row.disabled = data.get("disabled", row.disabled)
        keys = []
        if remove or row.disabled or data.keys() - {"disabled"}:
            keys = await revoke_grants(session, "client_changed", Grant.client_id == row.client_id)
    await disconnect(state, keys)
    await audit(request, "client.delete" if remove else "client.update", admin.id, client_kind=row.kind)
    return {"ok": True}


@router.get(GRANTS)
async def bindings(token_id: str, request: Request):
    state = request.app.state
    async with state.db.session() as session:
        await require(state, session)
        actor = await revalidate_user(request, session)
        await owned_token(session, token_id, actor)
        rows = await session.scalars(select(Grant).where(Grant.api_token_id == token_id, Grant.status == "active"))
        items = [{"id": g.id, "client_name": g.client_name_snapshot, "kind": g.client_kind, "client_host": g.client_host,
                      "redirect_host": g.redirect_host, "scope": g.scope, "created_at": g.created_at,
                      "last_used_at": g.last_used_at} for g in rows]
    return {"items": items, "total": len(items)}


@router.delete(GRANTS + "/{grant_id}")
async def unbind(token_id: str, grant_id: str, request: Request):
    state = request.app.state
    async with state.db.locked() as session:
        actor = await revalidate_user(request, session)
        await owned_token(session, token_id, actor)
        keys = await revoke_grants(session, "unbound", Grant.api_token_id == token_id, Grant.id == grant_id)
        if not keys:
            raise HTTPException(404, "Unknown binding")
    await disconnect(state, keys)
    await audit(request, "grant.revoke", actor.id, grant_id=grant_id)
    return {"ok": True}


PINNED = "/api/v1/oauth-mcp-cimd-pinned"


def _pinned_item(url, document, source):
    try:
        fields = clients.document_fields(document, url)
    except clients.Invalid:
        fields = {"client_name": "", "redirect_uris": []}
    return {"client_id": url, "client_name": fields["client_name"],
            "redirect_uris": fields["redirect_uris"], "source": source}


@router.get(PINNED)
async def pinned(request: Request):
    state = request.app.state
    async with state.db.session() as session:
        await revalidate_user(request, session, require_admin=True)
    documents = await clients.pinned_documents(state)
    return {"items": [_pinned_item(url, doc, source)
                      for url, (doc, source) in sorted(documents.items())]}


@router.post(PINNED)
async def pin(request: Request):
    state = request.app.state
    data = await body(request)
    document = data.get("document")
    if not isinstance(document, dict) or len(json.dumps(document)) > 8192:
        raise clients.Invalid()
    url = document.get("client_id")
    if not isinstance(url, str) or len(url) > 512 or "?" in url:
        raise clients.Invalid()
    try:
        clients.checked_url(url)
        clients.metadata_url(url)
    except ValueError:
        raise clients.Invalid() from None
    item = _pinned_item(url, document, "managed")
    if not item["client_name"]:
        raise clients.Invalid()
    async with state.db.locked() as session:
        admin = await revalidate_user(request, session, require_admin=True)
        row = await session.get(SystemSetting, "mcp_oauth_cimd_pinned")
        managed = row.value if row and isinstance(row.value, dict) else {}
        value = managed | {url: document}
        if row:
            row.value = value
        else:
            session.add(SystemSetting(key="mcp_oauth_cimd_pinned", value=value))
    invalidate_setting_cache(state.db, ["mcp_oauth_cimd_pinned"])
    await audit(request, "cimd.pin", admin.id, client_host=url.split("/")[2])
    return item


@router.delete(PINNED)
async def unpin(request: Request, client_id: str = ""):
    state = request.app.state
    async with state.db.locked() as session:
        admin = await revalidate_user(request, session, require_admin=True)
        row = await session.get(SystemSetting, "mcp_oauth_cimd_pinned")
        managed = row.value if row and isinstance(row.value, dict) else {}
        if client_id not in managed:
            raise HTTPException(404, "Unknown pinned document")
        row.value = {k: v for k, v in managed.items() if k != client_id}
    invalidate_setting_cache(state.db, ["mcp_oauth_cimd_pinned"])
    await audit(request, "cimd.unpin", admin.id)
    return {"ok": True}


@router.delete("/api/v1/oauth-mcp-grants/{grant_id}")
async def delete_grant(grant_id: str, request: Request):
    """Delete one authorization record; the registered client stays.

    An active grant is revoked first (tokens die immediately), then the
    record and its credentials are purged.
    """
    state = request.app.state
    async with state.db.locked() as session:
        admin = await revalidate_user(request, session, require_admin=True)
        grant = await session.get(Grant, grant_id)
        if not grant:
            raise HTTPException(404, "Unknown grant")
        keys = await revoke_grants(session, "unbound", Grant.id == grant_id)
        await session.execute(delete(Token).where(Token.grant_id == grant_id))
        await session.execute(delete(Code).where(Code.grant_id == grant_id))
        await session.delete(grant)
    await disconnect(state, keys)
    await audit(request, "grant.delete", admin.id, grant_id=grant_id)
    return {"ok": True}
