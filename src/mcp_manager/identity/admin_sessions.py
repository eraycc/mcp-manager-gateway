"""Owner-scoped console login history and bulk changes inside the identity lock."""
from math import ceil
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, delete, func, select, update

from ..database import AuthSession, User, now


class SelectedIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(min_length=1, max_length=500)


class SessionBatch(SelectedIds):
    action: Literal["revoke", "delete"]


def login_status():
    """Share the same eligibility rule across listing, revocation and cleanup."""
    valid_owner = select(User.id).where(
        User.id == AuthSession.user_id,
        User.disabled.is_(False),
        User.auth_version == AuthSession.auth_version,
    ).correlate(AuthSession).exists()
    return case(
        (AuthSession.revoked.is_(True), "revoked"),
        (AuthSession.expires_at <= now(), "expired"),
        (~valid_owner, "invalidated"),
        else_="active",
    )


async def session_page(session, user_id, current_id, page, page_size, ids_only):
    if not await session.get(User, user_id):
        raise HTTPException(404, "User not found")
    owner = AuthSession.user_id == user_id
    status = login_status()
    columns = [AuthSession.id]
    if ids_only:
        total = await session.scalar(select(func.count()).select_from(AuthSession).where(owner))
        active_count = None
    else:
        total, active_count = (await session.execute(
            select(func.count(), func.count(case((status == "active", 1))))
            .select_from(AuthSession).where(owner)
        )).one()
        columns.extend([AuthSession.ip_address, AuthSession.user_agent, AuthSession.created_at,
                        AuthSession.expires_at, AuthSession.revoked, status.label("status")])
    rows = (await session.execute(
        select(*columns).where(owner).order_by(AuthSession.created_at.desc(), AuthSession.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).mappings()
    items = []
    for row in rows:
        item = dict(row, current=row["id"] == current_id)
        if not ids_only:
            item["active"] = item["status"] == "active"
        items.append(item)
    return {"items": items, "total": total, "active_count": active_count, "page": page,
            "page_size": page_size, "total_pages": ceil(total / page_size)}


async def change_sessions(session, user_id, data):
    ids = set(data.ids)
    selected = (AuthSession.user_id == user_id, AuthSession.id.in_(ids))
    owned = set(await session.scalars(select(AuthSession.id).where(*selected)))
    if owned != ids:
        raise HTTPException(404, "Session not found")
    if data.action == "delete":
        stmt = delete(AuthSession).where(*selected)
    else:
        stmt = update(AuthSession).where(*selected, login_status() == "active").values(revoked=True)
    result = await session.execute(stmt.execution_options(synchronize_session=False))
    return result.rowcount


async def clean_inactive(session, user_ids):
    ids = set(user_ids)
    if set(await session.scalars(select(User.id).where(User.id.in_(ids)))) != ids:
        raise HTTPException(404, "User not found")
    stmt = delete(AuthSession).where(AuthSession.user_id.in_(ids), login_status() != "active")
    result = await session.execute(stmt.execution_options(synchronize_session=False))
    return result.rowcount
