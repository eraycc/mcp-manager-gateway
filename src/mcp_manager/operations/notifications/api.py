"""Admin-only endpoints. Only an explicit, audited reveal returns secrets."""
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select, update

from ...database import get_setting, now
from . import policy, providers
from .center import PENDING, budget, digest, uid


def channel_view(row):
    return {"id": row.id, "name": row.name, "type_id": row.type_id, "enabled": row.enabled, "revision": row.revision,
                "sort_order": row.sort_order, "retries": row.retries, "config": row.config, "has": row.secrets.get("has", {}),
                "failures": row.failures, "paused": row.paused, "last_test": row.last_test}


def check_revision(data, row):
    if data.get("revision") != row.revision:
        raise HTTPException(409, "配置已变化，请刷新后重试")


async def required(session, model, identity):
    item = await session.get(model, identity)
    if item is None:
        raise HTTPException(404, "记录不存在或已删除")
    return item


async def audit(request, action, actor, target="", **details):
    await request.app.state.logs.audit("notification." + action, actor.id, details, username=actor.username,
                                       target_type="notification", target_id=target,
                                       result=details.get("result", "success"))


async def save_channel(center, s, data, identity=None, *, preview=False):
    m = center.m
    row = await required(s, m.Channel, identity) if identity else None
    if row:
        check_revision(data, row)
    kind = row.type_id if row else data.get("type_id")
    name = data.get("name", row.name if row else "")
    enabled = data.get("enabled", row.enabled if row else False)
    retries = data.get("retries", row.retries if row else 3)
    if type(retries) is not int or not 0 <= retries <= 10:
        raise ValueError("重试次数须为 0 到 10 之间的整数")
    order = data.get("sort_order", row.sort_order if row else 0)
    if not isinstance(kind, str) or kind not in providers.REGISTRY:
        raise ValueError("渠道类型无效")
    if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 80:
        raise ValueError("渠道名称应为 1 至 80 个可打印字符")
    if type(enabled) is not bool or type(order) is not int or not -9999 <= order <= 9999:
        raise ValueError("排序为 -9999 到 9999 之间的整数，启用须为布尔值")
    try:
        previous = center.config(row) if row else {}
    except Exception:  # noqa: BLE001 - isolate provider and observer failures
        if data.get("reset") is not True:
            raise ValueError("无法解密旧配置，请明确选择重置后重新填写") from None
        previous = {}
    public, private = providers.channel_config(kind, data.get("config", {}), previous, data.get("clear", []), enabled)
    if not row or preview:
        row = m.Channel(id=uid(), type_id=kind, destination=uid(), failures=0, paused=False, last_test={})
        if not preview:
            s.add(row)
    if previous != public | private or row.enabled != enabled:
        row.destination, row.last_test = uid(), {}
    if not preview and row.sort_order != order and identity:
        await s.execute(update(m.Delivery).where(m.Delivery.target == identity, m.Delivery.status == "pending")
                        .values(priority=order))
    row.retries = retries
    row.enabled, row.name, row.sort_order = enabled, name.strip(), order
    row.revision, row.updated, row.config = uid(), now(), public
    row.secrets = center.state.catalog.seal(private) | {"has": {key: bool(val) for key, val in private.items()}}
    return row


async def timezone(db):
    return ZoneInfo(await get_setting(db, "timezone", "Asia/Shanghai"))


def filters(m, params, zone):
    e, d = m.Event, m.Delivery
    clauses = []
    if params.get("kind"):
        clauses.append(e.kind == params["kind"])
    if params.get("q"):
        clauses.append(e.title.contains(params["q"][:100], autoescape=True))
    details = []
    if params.get("channel"):
        details.append(d.target == params["channel"])
    if params.get("status"):
        status = params["status"]
        clauses.append(e.state.in_(("pending", "expanding")) if status == "pending" else e.state == status)
    if details:
        clauses.append(e.id.in_(select(d.event_id).where(*details)))
    for key in ("from", "to"):
        if params.get(key):
            stamp = datetime.fromisoformat(params[key])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=zone)
            stamp = stamp.astimezone(UTC)
            clauses.append(e.created >= stamp if key == "from" else e.created < stamp)
    return clauses


def page(params):
    try:
        number, size = int(params.get("page", 1)), int(params.get("size", 20))
    except (TypeError, ValueError):
        raise ValueError("分页参数无效") from None
    if not 1 <= number <= 10**7 or not 1 <= size <= 100:
        raise ValueError("分页参数超出范围")
    return (number-1)*size, size


def event_view(row):
    facts = row.facts
    status = None
    if row.kind == "scheduled_refresh":
        severity = facts.get("severity")
        if severity in ("warning", "error"):
            status = "failed" if facts.get("failed.number") else "incomplete"
            if "failed.number" not in facts:
                status = "failed"
        else:
            status = "recovered" if severity == "success" else "success"
    elif row.kind == "mcp_invalidated":
        status = facts.get("phase")
    elif row.kind == "login":
        status = "success"
    elif row.kind == "proposal":
        status = "submitted"
    view = {k: getattr(row, k) for k in ("id", "kind", "title", "state", "version", "created", "expires", "count")}
    return dict(view, event_status=status, object=facts.get("name") or None)


def delivery_view(row):
    view = {k: getattr(row, k) for k in ("id", "target", "name", "provider", "priority", "status",
                                          "attempt", "created", "available", "started", "finished", "via")}
    result = dict(row.result)
    return dict(view, notification=result.pop("notification", None), result=result)


def routes(m, admin, authorize, private_route, payload, limit):
    router = APIRouter(prefix="/api/v1/notifications", dependencies=[Depends(admin)], route_class=private_route)

    async def data(request):
        await limit(request, "notification", digest(request.url.path))
        return await payload(request, optional=True)

    @router.get("/providers")
    async def providers_list():
        return list(providers.REGISTRY.values())

    @router.get("/channels")
    async def channels(request: Request):
        offset, size = page(request.query_params)
        c = m.Channel
        query = select(c)
        if q := request.query_params.get("q"):
            query = query.where(c.name.contains(q[:80], autoescape=True))
        async with request.app.state.db.session() as s:
            total = await s.scalar(select(func.count()).select_from(query.subquery()))
            rows = await s.scalars(query.order_by(c.sort_order, c.name, c.id).limit(size).offset(offset))
            return {"total": total, "items": [channel_view(row) for row in rows]}

    @router.get("/channels/{identity}")
    async def channel(request: Request, identity: str):
        async with request.app.state.db.session() as s:
            return channel_view(await required(s, m.Channel, identity))

    @router.post("/channels/{identity}/reveal")
    async def reveal(request: Request, identity: str):
        body = await data(request)
        center = request.app.state.notifications
        async with center.db.session() as s:
            actor = await authorize(request)(s)
            row = await required(s, m.Channel, identity)
            check_revision(body, row)
            try:
                values = center.state.catalog.unseal(row.secrets)
            except Exception:  # noqa: BLE001 - do not expose cryptographic errors
                raise ValueError("密钥解密失败，请重新填写") from None
        await audit(request, "channel.reveal", actor, identity, provider=row.type_id)
        return JSONResponse(values, headers={"Cache-Control": "no-store"})

    @router.post("/channels", status_code=201)
    @router.patch("/channels/{identity}")
    async def save(request: Request, identity: str | None = None):
        body = await data(request)
        center = request.app.state.notifications
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            row = await save_channel(center, s, body, identity)
        await audit(request, "channel.update" if identity else "channel.create", actor, row.id,
                    enabled=row.enabled, provider=row.type_id, revision=row.revision, sort_order=row.sort_order,
                    allow_private=row.config.get("allow_private", False))
        center.wakeup.set()
        return channel_view(row)

    @router.delete("/channels/{identity}")
    async def remove(request: Request, identity: str):
        body = await data(request)
        center = request.app.state.notifications
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            row = await required(s, m.Channel, identity)
            check_revision(body, row)
            await s.delete(row)
        center.wakeup.set()
        await audit(request, "channel.delete", actor, identity, provider=row.type_id)
        return {"deleted": True}

    @router.post("/test")
    async def test_unsaved(request: Request):
        body = await data(request)
        center = request.app.state.notifications
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            identity = body.get("id")
            if identity is not None and not isinstance(identity, str):
                raise ValueError("渠道编号无效")
            row = await save_channel(center, s, dict(body, enabled=True), identity, preview=True)
            if not await budget(s, m.Window, digest("test", identity or actor.id), 10):
                raise HTTPException(429, "请等待 10 秒再测试")
        result = await test_message(center, row)
        await audit(request, "channel.test", actor, identity or "unsaved", provider=row.type_id,
                    result="success" if result["status"] == "accepted" else "failure", reason_code=result.get("reason"))
        return result

    async def test_message(center, row):
        started = now().astimezone(await timezone(center.db))
        message = {"title": "MMG · 渠道测试", "content": "这是一条管理员发起的测试消息。",
                       "event_type": "test", "severity": "info", "timestamp": started.isoformat()}
        result = await center.send(row, message, uid())
        result.update(at=started.isoformat(), elapsed_ms=round((now()-started).total_seconds()*1000))
        return result

    @router.post("/channels/{identity}/test")
    async def test(request: Request, identity: str):
        body = await data(request)
        center = request.app.state.notifications
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            row = await required(s, m.Channel, identity)
            check_revision(body, row)
            try:
                config = center.config(row)
            except Exception:  # noqa: BLE001 - isolate provider and observer failures
                raise ValueError("密钥解密失败，请重新填写") from None
            providers.channel_config(row.type_id, {}, config, [], True)
            if not await budget(s, m.Window, digest("test", identity), 10):
                raise HTTPException(429, "每个渠道 10 秒内只能测试一次")
        result = await test_message(center, row)
        async with center.db.locked() as s:
            current = await s.get(m.Channel, identity)
            if current and row.revision == current.revision:
                current.last_test = result
                if result["status"] == "accepted":
                    current.failures, current.paused = 0, False
            else:
                result["stale"] = True
        await audit(request, "channel.test", actor, identity, provider=row.type_id,
                    result="success" if result["status"] == "accepted" else "failure", reason_code=result.get("reason"))
        return result

    @router.get("/policy")
    async def read(request: Request):
        async with request.app.state.db.session() as s:
            ctrl = await s.get(m.Control, "default")
            doc = (await s.get(m.Policy, ctrl.active)).document
            return dict(policy.resolved(doc), version=ctrl.active, revision=ctrl.revision, paused=ctrl.paused,
                        history_limit=ctrl.history_limit, templates=policy.TEMPLATES,
                        labels=policy.TITLES, variables=policy.VARIABLES, refresh_fields=policy.REFRESH_FIELDS)

    @router.get("/policy/history")
    async def history(request: Request):
        async with request.app.state.db.session() as s:
            ctrl = await s.get(m.Control, "default")
            rows = await s.scalars(select(m.Policy).where(m.Policy.retired.is_(False)).order_by(
                (m.Policy.id == ctrl.active).desc(), m.Policy.created.desc(), m.Policy.id.desc()))
            return [{"version": v.id, "created": v.created, "document": policy.resolved(v.document),
                     "active": v.id == ctrl.active} for v in rows]

    @router.put("/policy/history")
    @router.delete("/policy/history/{identity}")
    async def manage_history(request: Request, identity: str | None = None):
        center = request.app.state.notifications
        body = await data(request)
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            ctrl = await s.get(m.Control, "default")
            check_revision(body, ctrl)
            if request.method == "DELETE":
                if identity == ctrl.active:
                    raise HTTPException(409, "当前生效策略不可删除")
                previous = await required(s, m.Policy, identity)
                if previous.retired:
                    raise HTTPException(404, "策略已删除")
                previous.retired = True
                action = "policy.delete"
            else:
                value = body.get("history_limit")
                if type(value) is not int or not 1 <= value <= 100:
                    raise ValueError("最多保留策略数应为 1 到 100 之间的整数")
                ctrl.history_limit = value
                action = "policy.retention"
            await center.trim_history(s, ctrl)
            ctrl.revision = uid()
        await audit(request, action, actor, identity or ctrl.active, count=ctrl.history_limit)
        return {"revision": ctrl.revision, "history_limit": ctrl.history_limit}

    @router.post("/policy/publish")
    @router.post("/pause")
    @router.post("/resume")
    async def change(request: Request):
        center = request.app.state.notifications
        action = request.url.path.split("/")[-1]
        body = await data(request)
        document = {k: v for k, v in body.items() if k not in {
            "history_limit", "templates", "labels", "variables", "refresh_fields", "paused", "version", "revision"}}
        if action not in ("pause", "resume"):
            document = policy.validate(document)
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            ctrl = await s.get(m.Control, "default")
            check_revision(body, ctrl)
            if action == "publish":
                ctrl.active = uid()
                s.add(m.Policy(id=ctrl.active, created=now(), document=document, actor=actor.id))
                await center.trim_history(s, ctrl)
            else:
                ctrl.paused = action == "pause"
                if ctrl.paused:
                    await s.execute(update(m.Delivery).where(m.Delivery.status == "pending")
                                    .values(status="suppressed", finished=now(), result={"reason": "paused"}))
                    for row in await s.scalars(select(m.Event).where(m.Event.state.in_(PENDING))):
                        await center.aggregate(s, row)
                    for row in await s.scalars(select(m.Event).where(m.Event.state == "expanding")):
                        row.facts = dict(row.facts, _reason="paused")
            ctrl.revision = uid()
        if action == "publish":
            center.current = document
        center.wakeup.set()
        await audit(request, "policy." + action, actor, ctrl.active, revision=ctrl.revision)
        return {"revision": ctrl.revision, "version": ctrl.active, "paused": ctrl.paused}

    @router.get("/health")
    async def health(request: Request):
        center = request.app.state.notifications
        async with center.db.session() as s:
            d = m.Delivery
            pending, oldest = (await s.execute(select(func.count(), func.min(d.created)).where(
                d.status.in_(PENDING)))).one()
            counts = dict((await s.execute(select(d.status, func.count()).where(
                d.created >= now()-timedelta(hours=24)).group_by(d.status))).all())
            circuits = await s.scalar(select(func.count()).select_from(m.Channel).where(m.Channel.paused.is_(True)))
        return {"timezone": (await timezone(center.db)).key,
                "heartbeat": center.heartbeat, "errors": center.errors, "counts": counts, "pending": pending,
                    "oldest": oldest, "circuits": circuits}

    @router.get("/events")
    async def events(request: Request):
        offset, size = page(request.query_params)
        query = select(m.Event).where(*filters(m, request.query_params, await timezone(request.app.state.db)))
        async with request.app.state.db.session() as s:
            total = await s.scalar(select(func.count()).select_from(query.subquery()))
            rows = (await s.scalars(query.order_by(m.Event.created.desc(), m.Event.id).offset(offset).limit(size))).all()
            return {"total": total, "items": [event_view(r) for r in rows]}

    @router.get("/events/{identity}")
    async def details(request: Request, identity: str):
        offset, size = page(request.query_params)
        async with request.app.state.db.session() as s:
            row = await required(s, m.Event, identity)
            d = m.Delivery
            total = await s.scalar(select(func.count()).select_from(d).where(d.event_id == identity))
            items = await s.scalars(select(d).where(d.event_id == identity).order_by(
                d.priority, d.name, d.target, d.attempt.desc()).offset(offset).limit(size))
            deliveries = [delivery_view(v) for v in items]
            # Older attempts did not store snapshots. Only show explicitly labelled reconstructions.
            if any(v["started"] and not v["notification"] for v in deliveries):
                saved = await s.get(m.Policy, row.version)
                if saved:
                    center = request.app.state.notifications
                    zone = (await timezone(center.db)).key
                    for attempt in deliveries:
                        if attempt["started"] and not attempt["notification"]:
                            msg = center.message(row, attempt["target"], saved.document, zone)
                            attempt["notification"] = {"title": msg["title"], "content": msg["content"]}
                            attempt["reconstructed"] = True
            return dict(event_view(row), facts={k: v for k, v in row.facts.items() if not k.startswith("_")},
                        total=total, deliveries=deliveries)

    @router.post("/deliveries/{identity}/resend", status_code=202)
    async def resend(request: Request, identity: str):
        body = await data(request)
        center = request.app.state.notifications
        key = body.get("key")
        if not isinstance(key, str) or not 8 <= len(key) <= 128:
            raise ValueError("重发需要操作标识")
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            d = m.Delivery
            original = await required(s, d, identity)
            ref = digest("resend", actor.id, identity, key)
            if existing := await s.scalar(select(d).where(d.request_id == ref)):
                return delivery_view(existing)
            channel = await required(s, m.Channel, original.target)
            event = await required(s, m.Event, original.event_id)
            ctrl = await s.get(m.Control, "default")
            settings = (await s.get(m.Policy, ctrl.active)).document["events"][event.kind]
            if (ctrl.paused or not channel.enabled or channel.paused or channel.destination != original.destination
                    or policy.decide(settings, channel.id, event.facts)[0] or event.expires <= now()
                    or original.status in PENDING):
                raise HTTPException(409, "目标已变更、记录过期或配置不允许重发")
            if original.status in {"accepted", "unknown", "partial"} and body.get("confirm") is not True:
                raise HTTPException(409, "可能重复发送，请确认")
            previous = await s.scalar(select(d).where(d.event_id == event.id, d.target == channel.id)
                                      .order_by(d.attempt.desc()).limit(1))
            if previous.id != original.id:
                raise HTTPException(409, "已有更新的投递，请刷新")
            item = d(id=uid(), target=channel.id, name=channel.name, destination=channel.destination,
                     provider=channel.type_id, event_id=event.id, via=identity, created=now(), available=now(),
                     attempt=original.attempt+1, request_id=ref, result={}, status="pending", priority=channel.sort_order)
            s.add(item)
            await center.aggregate(s, event)
        center.wakeup.set()
        await audit(request, "resend", actor, item.id, provider=item.provider)
        return delivery_view(item)

    @router.post("/events/delete-preview")
    @router.post("/events/delete")
    async def erase(request: Request):
        body = await data(request)
        zone = await timezone(request.app.state.db)
        center = request.app.state.notifications
        async with center.db.locked() as s:
            actor = await authorize(request)(s)
            if request.url.path.endswith("-preview"):
                selected = body.get("ids", [])
                excluded = body.get("exclude", [])
                params = body.get("filters", {})
                if (not isinstance(selected, list) or not isinstance(excluded, list)
                        or not all(isinstance(x, str) for x in selected + excluded)
                        or not isinstance(params, dict) or not all(isinstance(v, str) for v in params.values())):
                    raise ValueError("无效的筛选条件")
                query = select(m.Event.id).where(*filters(m, params, zone))
                if body.get("all") is not True:
                    query = query.where(m.Event.id.in_(selected))
                ids = list(await s.scalars(query.where(m.Event.id.not_in(excluded)).limit(1001)))
                token = uid()
                s.add(m.Window(id=digest("delete", actor.id, token), expires=now()+timedelta(minutes=3),
                               count=0, data={"ids": ids[:1000]}))
                return {"token": token, "count": min(1000, len(ids)), "more": len(ids)>1000}
            snapshot = await required(s, m.Window, digest("delete", actor.id, body.get("token")))
            if snapshot.expires <= now() or body.get("confirm") is not True:
                raise HTTPException(409, "删除确认已过期")
            d, e = m.Delivery, m.Event
            ids = snapshot.data["ids"]
            safe = list(await s.scalars(select(e.id).where(e.id.in_(ids),
                e.id.not_in(select(d.event_id).where(d.status == "sending")))))
            await s.execute(delete(d).where(d.event_id.in_(safe)))
            await s.execute(delete(e).where(e.id.in_(safe)))
            await s.delete(snapshot)
        await audit(request, "records.delete", actor, count=len(safe))
        return {"deleted": len(safe), "skipped": len(ids)-len(safe)}

    return router
