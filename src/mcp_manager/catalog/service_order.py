"""Persistent console service order shared by listing and insert-style moves."""
from fastapi import HTTPException
from sqlalchemy import and_, delete, func, insert, select, update

from ..database import McpGlobalOrder, McpServer, McpUserOrder


def visible_services(actor, *, enabled_only=False):
    filters = []
    if actor.role != "admin" and actor.scope_mode != "all":
        filters.append(McpServer.id.in_(actor.mcp_ids))
    if enabled_only:
        filters.append(McpServer.mode != "disabled")
    return filters


def service_positions(actor, *, personal):
    customized = personal and actor.service_order_customized
    if customized:
        rank = McpUserOrder.sort_index
        join = and_(McpUserOrder.service_id == McpServer.id, McpUserOrder.user_id == actor.id)
        model = McpUserOrder
        # Newly accessible services follow the saved sequence, independent of later admin moves.
        order = (rank.is_(None), rank, McpServer.created_at, McpServer.id)
    else:
        rank = McpGlobalOrder.sort_index
        join = McpGlobalOrder.service_id == McpServer.id
        model = McpGlobalOrder
        order = (rank.is_not(None), rank, McpServer.created_at.desc(), McpServer.id)
    return (
        select(
            McpServer.id,
            func.row_number().over(order_by=order).label("sort_index"),
            func.count().over().label("order_total"),
        )
        .outerjoin(model, join)
        .where(*visible_services(actor, enabled_only=personal))
        .subquery()
    )


async def move_service(session, actor, *, personal, service_id, position):
    positions = service_positions(actor, personal=personal)
    ids = list(await session.scalars(select(positions.c.id).order_by(positions.c.sort_index)))
    if service_id not in ids:
        raise HTTPException(404, "MCP not found")
    if not 1 <= position <= len(ids):
        raise HTTPException(422, f"Position must be between 1 and {len(ids)}")
    ids.remove(service_id)
    ids.insert(position - 1, service_id)
    rows = [{"service_id": item, "sort_index": index} for index, item in enumerate(ids, 1)]
    if personal:
        actor.service_order_customized = True
        await session.execute(delete(McpUserOrder).where(McpUserOrder.user_id == actor.id))
        for row in rows:
            row["user_id"] = actor.id
        await session.execute(insert(McpUserOrder), rows)
    else:
        await session.execute(delete(McpGlobalOrder))
        await session.execute(insert(McpGlobalOrder), rows)
    return {"sort_index": position}


async def prepend_service(session, service_id):
    await session.execute(update(McpGlobalOrder).values(sort_index=McpGlobalOrder.sort_index + 1))
    session.add(McpGlobalOrder(service_id=service_id, sort_index=1))


async def remove_global_position(session, service_id):
    position = await session.get(McpGlobalOrder, service_id)
    if position is not None:
        await session.execute(
            update(McpGlobalOrder)
            .where(McpGlobalOrder.sort_index > position.sort_index)
            .values(sort_index=McpGlobalOrder.sort_index - 1)
        )
