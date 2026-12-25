"""Grant state under the caller's identity lock. Disconnect after commit."""
from sqlalchemy import select, update

from .base import now
from .mcp_oauth import Grant, Token


async def revoke_grants(session, reason, *conditions):
    rows = (await session.scalars(select(Grant).where(Grant.status == "active", *conditions))).all()
    instant = now()
    for row in rows:
        row.status, row.revoked_at, row.revoke_reason = "revoked", instant, reason
    if rows:
        await session.execute(update(Token).where(
            Token.grant_id.in_([g.id for g in rows]), Token.revoked_at.is_(None),
        ).values(revoked_at=instant))
    return [g.api_token_id + ":" + g.id for g in rows]


async def active_keys(session, keys):
    ids = [key.partition(":")[2] for key in keys if key and ":" in key]
    if not ids:
        return set()
    return {token + ":" + grant for token, grant in await session.execute(
        select(Grant.api_token_id, Grant.id).where(Grant.id.in_(ids), Grant.status == "active")
    )}
