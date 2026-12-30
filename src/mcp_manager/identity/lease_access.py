"""Bulk authorization checks for active leases and detached session instances."""
from sqlalchemy import select

from ..database import ApiToken, McpServer, User
from .access import active_principal, scope_limits


async def lease_scopes(session, leases, active_grants):
    """Use one query per entity type regardless of lease count."""
    user_ids = {lease.user_id for lease in leases}
    token_ids = {lease.token_id.partition(":")[0] for lease in leases if lease.token_id}
    users = {row.id: row for row in await session.scalars(select(User).where(User.id.in_(user_ids)))}
    tokens = {row.id: row for row in await session.scalars(select(ApiToken).where(ApiToken.id.in_(token_ids)))}
    enabled = set(await session.scalars(select(McpServer.id).where(McpServer.mode != "disabled")))
    result = {}
    for lease in leases:
        user = users.get(lease.user_id)
        key = lease.token_id or ""
        token = tokens.get(key.partition(":")[0]) if ":" not in key or key in active_grants else None
        if not active_principal(user, token) or token.user_id != user.id:
            result[lease.id] = None
            continue
        result[lease.id] = enabled.intersection(*scope_limits(user, token))
    return result
