"""Bounded outbox, durable deduplication and per-channel fail-closed dispatch."""
import asyncio
import hashlib
import logging
import smtplib
import socket
import ssl
import time
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from sqlalchemy import delete, select

from ...database import get_setting, now
from . import policy, providers
from .refresh import RefreshObserver

LOG = logging.getLogger(__name__)
BACKOFF = (5, 20, 60, 120, 240, 300, 300, 300, 300, 300)
PENDING = ("pending", "sending")


def delivery_state(states):
    # A suppressed destination did not participate in delivery.
    attempts = states - {"suppressed"}
    if not attempts:
        return "suppressed"
    if "sending" in attempts:
        return "sending"
    if "pending" in attempts:
        return "pending"
    if attempts == {"accepted"}:
        return "accepted"
    if attempts & {"accepted", "partial"}:
        return "partial"
    return "unknown" if "unknown" in attempts else "failed"


def uid():
    return str(uuid4())


def digest(*fields):
    return hashlib.sha256(repr(fields).encode()).hexdigest()


def suppressed(reason):
    return {"status": "suppressed", "reason": reason}


async def budget(session, model, key, seconds, limit=1):
    """Call under db.locked. A denied attempt does not move the end time."""
    stamp = now()
    row = await session.get(model, key)
    if not row:
        row = model(id=key, expires=stamp, data={})
        session.add(row)
    if row.expires <= stamp:
        row.expires, row.count = stamp + timedelta(seconds=seconds), 0
    row.count += 1
    return row.count <= limit


class Center:
    def __init__(self, state, models, transport):
        self.state, self.m, self.transport = state, models, transport
        self.db = state.db
        self.wakeup = asyncio.Event()
        self.active = {}
        self.current = policy.defaults()
        self.errors = 0
        self.heartbeat = None
        self.cleanup_at = 0
        self.worker = None
        self.closing = False
        self.refresh = RefreshObserver(self)

    async def start(self):
        m = self.m
        async with self.db.locked() as s:
            control = await s.get(m.Control, "default")
            if not control:
                s.add(m.Policy(id="initial", document=self.current, created=now(), actor="system"))
                s.add(m.Control(id="default", active="initial", paused=False, revision=uid()))
            else:
                self.current = (await s.get(m.Policy, control.active)).document
                await self.trim_history(s, control)
        self.worker = asyncio.create_task(self.run(), name="mmg-notifications")

    async def trim_history(self, session, control):
        p = self.m.Policy
        await session.flush()
        older = select(p.id).where(p.retired.is_(False), p.id != control.active).order_by(
            p.created.desc(), p.id.desc()).offset(control.history_limit - 1)
        for identity in await session.scalars(older):
            (await session.get(p, identity)).retired = True
        await self.purge_retired(session)

    async def purge_retired(self, session):
        # Pending work and valid manual retries must still render the original policy.
        await session.flush()
        p, e = self.m.Policy, self.m.Event
        needed = select(e.id).where(e.version == p.id, (e.expires > now()) |
                                    e.state.in_(("expanding", *PENDING))).exists()
        await session.execute(delete(p).where(p.retired.is_(True), ~needed).execution_options(synchronize_session=False))

    async def close(self):
        # A cancelled BEGIN IMMEDIATE may still acquire a SQLite write lock on its DB thread.
        # Stop admission first, then let bounded sends and their final transactions finish.
        self.closing = True
        self.wakeup.set()
        if self.worker:
            await asyncio.gather(self.worker, return_exceptions=True)
        if self.active:
            done, pending = await asyncio.wait(self.active.values(), timeout=20)
            for task in pending:
                task.cancel()
            await asyncio.gather(*done, *pending, return_exceptions=True)
            self.active.clear()

    def enabled(self, kind):
        return self.current["events"][kind]["enabled"]

    def fault(self, exc):
        self.errors += 1
        LOG.warning("Notification operation failed (%s)", type(exc).__name__)

    async def emit(self, kind, source, facts, *, subject=None, only=None, skip=None):
        if not self.enabled(kind):
            return
        try:
            async with asyncio.timeout(2):
                return await self.enqueue(kind, source, facts, subject, only, skip)
        except Exception as exc:  # noqa: BLE001 - isolate provider and observer failures
            self.fault(exc)

    async def enqueue(self, kind, source, facts, subject, only, skip):
        m = self.m
        async with self.db.locked() as s:
            control = await s.get(m.Control, "default")
            doc = (await s.get(m.Policy, control.active)).document
            rule = doc["events"][kind]
            if not rule["enabled"]:
                return
            query = select(m.Channel.id, m.Channel.destination, m.Channel.name, m.Channel.type_id, m.Channel.sort_order).where(
                m.Channel.enabled.is_(True))
            if not rule["all_channels"]:
                query = query.where(m.Channel.id.in_(rule["targets"]))
            targets = [list(r) for r in await s.execute(query.order_by(m.Channel.sort_order, m.Channel.name, m.Channel.id))
                       if (only is None or r.id in only) and (not skip or r.id not in skip)]
            if not targets:
                return
            stamp = now()
            if not await budget(s, m.Window, digest("source", kind, source), 8*86400):
                return
            reason = "paused" if control.paused else ""
            if not reason and not await budget(s, m.Window, digest("global"), 60, doc["max_batches"]):
                reason = "global_limit"
            scope = digest(kind, subject or source)
            if reason:
                group = await s.get(m.Window, digest("storm", kind, reason))
                if group and group.expires > stamp:
                    previous = await s.get(m.Event, group.data["id"])
                    if previous:
                        previous.count += 1
                        return
            identity = uid()
            if reason:
                await s.merge(m.Window(id=digest("storm", kind, reason), expires=stamp+timedelta(seconds=60),
                                       data={"id": identity}, count=1))
            safe = dict(facts, _targets=targets, _reason=reason, _scope=scope)
            s.add(m.Event(id=identity, kind=kind, title=(policy.TITLES[kind] + " " + facts.get("name", ""))[:200],
                          facts=safe, version=control.active, state="expanding", cursor="", count=1,
                          created=stamp, expires=stamp+timedelta(minutes=doc["expiry_minutes"])))
        self.wakeup.set()
        return identity

    async def expand(self):
        m = self.m
        async with self.db.session() as s:
            identity = await s.scalar(select(m.Event.id).where(m.Event.state == "expanding").order_by(
                m.Event.created, m.Event.id).limit(1))
        if not identity:
            return False
        async with self.db.locked() as s:
            event = await s.get(m.Event, identity)
            if not event or event.state != "expanding":
                return False
            settings = (await s.get(m.Policy, event.version)).document["events"][event.kind]
            offset = int(event.cursor or 0)
            targets = event.facts["_targets"]
            for target, destination, name, kind, priority in targets[offset:offset+40]:
                reason, matched = policy.decide(settings, target, event.facts)
                reason = event.facts["_reason"] or reason
                if not reason and settings["cooldown"] and not await budget(
                        s, m.Window, digest("cool", target, event.facts["_scope"]), settings["cooldown"]):
                    reason = "cooldown"
                result = suppressed(reason) if reason else {}
                if matched.get("rule"):
                    result["rule"] = matched["rule"]
                s.add(m.Delivery(id=uid(), event_id=identity, target=target, destination=destination,
                                 provider=kind, priority=priority, name=name, result=result, attempt=1, request_id=uid(), via="",
                                 created=now(), available=now(), status="suppressed" if reason else "pending",
                                 finished=now() if reason else None))
            event.cursor = str(offset + 40)
            if offset + 40 >= len(targets):
                event.state = "pending"
                await self.aggregate(s, event)
        return True

    async def aggregate(self, s, event):
        if event.state == "expanding":
            return
        await s.flush()
        d = self.m.Delivery
        states = set({target: status for target, status in await s.execute(
            select(d.target, d.status).where(d.event_id == event.id).order_by(d.attempt))}.values())
        event.state = delivery_state(states)

    def config(self, channel):
        return channel.config | self.state.catalog.unseal(channel.secrets)

    def message(self, event, target, doc, timezone):
        _, settings = policy.decide(doc["events"][event.kind], target, event.facts)
        origin = (self.state.config.public_url or "").rstrip("/")
        parsed = urlsplit(origin)
        route = {"login": "profile", "proposal": "proposals"}.get(event.kind, "mcps")
        url = (origin + "/#/" + route if parsed.scheme == "https" and parsed.hostname and not parsed.username
               and not parsed.query and not parsed.fragment and parsed.path in ("", "/")
               and parsed.hostname not in ("localhost", "::1", "127.0.0.1") else "")
        return policy.render(event.kind, event.facts, settings, event.created, timezone, url)

    async def send(self, channel, message, identity):
        fail = providers.failure
        try:
            config = self.config(channel)
            kind = channel.type_id
            async with asyncio.timeout(15 if kind == "smtp" else int(config.get("timeout") or 10)):
                if kind == "smtp":
                    total, refused = await self.transport.mail_send(config, message)
                    return {"status": "partial" if refused else "accepted", "accepted_count": total-refused,
                                "rejected_count": refused, "message": providers.ERRORS["partial"] if refused else ""}
                spec = providers.build(kind, config, message, identity)
                status, data = await self.transport.http_send(self.state, config, spec)
                return providers.parse(kind, status, data, config)
        except smtplib.SMTPAuthenticationError as exc:
            return fail("auth", provider_code=exc.smtp_code)
        except smtplib.SMTPResponseException as exc:
            return fail("provider", provider_code=exc.smtp_code)
        except smtplib.SMTPRecipientsRefused:
            return fail("provider")
        except socket.gaierror as exc:
            return fail("dns", retryable=exc.errno in (socket.EAI_AGAIN, 11002))
        except httpx.ConnectTimeout:
            return fail("network", retryable=True)
        except (TimeoutError, httpx.TimeoutException):
            return fail("timeout")
        except (httpx.ProxyError, httpx.InvalidURL):
            return fail("proxy")
        except ssl.SSLError:
            return fail("tls")
        except (httpx.ConnectError, ConnectionRefusedError) as exc:
            if "CERTIFICATE" in str(exc).upper() or "SSL" in str(exc).upper():
                return fail("tls")
            return fail("network", retryable=True)
        except (httpx.HTTPError, OSError):
            return fail("interrupted")
        except ValueError:
            return fail("address")
        except Exception:  # noqa: BLE001 - isolate provider and observer failures
            return fail("invalid_config")

    async def dispatch(self, identity):
        timezone = await get_setting(self.db, "timezone", "Asia/Shanghai")
        m = self.m
        async with self.db.locked() as s:
            item = await s.get(m.Delivery, identity)
            if not item or item.status != "pending":
                return
            channel = await s.get(m.Channel, item.target)
            event = await s.get(m.Event, item.event_id)
            control = await s.get(m.Control, "default")
            doc = (await s.get(m.Policy, event.version)).document
            current = (await s.get(m.Policy, control.active)).document
            rule = current["events"][event.kind]
            reason = ""
            if control.paused:
                reason = "paused"
            elif event.expires <= now():
                reason = "expired"
            elif not channel or not channel.enabled:
                reason = "channel_disabled"
            elif channel.destination != item.destination:
                reason = "destination_changed"
            elif channel.paused:
                reason = "circuit_open"
            elif policy.decide(dict(rule, enabled=True), item.target, event.facts)[0]:
                reason = "unsubscribed"
            if reason:
                item.status, item.result, item.finished = "suppressed", suppressed(reason), now()
                await self.aggregate(s, event)
                return
            if not await budget(s, m.Window, digest("send"), 60, current["max_sends"]):
                item.available = now() + timedelta(seconds=10)
                return
            try:
                c = self.config(channel)
                key = digest(channel.type_id, c.get("url") or c.get("token") or channel.id)
            except Exception:  # noqa: BLE001 - isolate provider and observer failures
                key = digest(channel.id)
            minute_limit = 20
            if not await budget(s, m.Window, key, 60, minute_limit):
                item.available = now() + timedelta(seconds=5)
                return
            try:
                message = self.message(event, item.target, doc, timezone)
            except (ValueError, KeyError) as exc:
                self.fault(exc)
                item.status, item.finished, item.result = "failed", now(), providers.failure("invalid_config")
                await self.aggregate(s, event)
                return
            # Commit only the rendered text before I/O. Never persist provider credentials or request bodies.
            item.result = dict(item.result, notification={"title": message["title"], "content": message["content"]})
            item.status, item.started = "sending", now()
            if event.state != "expanding":
                event.state = "sending"
        start = time.monotonic()
        try:
            result = await self.send(channel, message, identity)
        except Exception as exc:  # noqa: BLE001 - isolate provider and observer failures
            self.fault(exc)
            result = providers.failure("invalid_config")
        result.update(elapsed_ms=round((time.monotonic()-start)*1000),
                      route_mode=channel.config.get("proxy_mode", "follow_system") if channel.type_id != "smtp" else "direct")
        async with self.db.locked() as s:
            delivery = await s.get(m.Delivery, identity)
            if not delivery or delivery.status != "sending":
                return
            delivery.status, delivery.result, delivery.finished = result["status"], delivery.result | result, now()
            current_channel = await s.get(m.Channel, item.target)
            auto = item.result.get("auto", 0)
            retry = (current_channel and current_channel.enabled and current_channel.destination == item.destination
                     and result.get("retryable") and auto < min(current_channel.retries, channel.retries)
                     and not (await s.get(m.Control, "default")).paused)
            delay = max(BACKOFF[auto], result.get("retry_after", 0)) if retry else 0
            if retry and delay < (event.expires-now()).total_seconds():
                s.add(m.Delivery(id=uid(), event_id=event.id, target=channel.id, destination=item.destination,
                                 provider=channel.type_id, name=channel.name, priority=current_channel.sort_order,
                                 result={"auto": auto+1}, attempt=item.attempt+1, request_id=uid(), via=item.id,
                                 created=now(), available=now()+timedelta(seconds=delay), status="pending"))
            elif current_channel and current_channel.destination == item.destination:
                current_channel.failures = 0 if result["status"] == "accepted" else current_channel.failures + 1
                if current_channel.failures >= current["failure_limit"]:
                    current_channel.paused = True
            await self.aggregate(s, await s.get(m.Event, item.event_id))

    async def maintain(self):
        m, stamp = self.m, now()
        async with self.db.locked() as s:
            await self.purge_retired(s)
            interrupted = (await s.scalars(select(m.Delivery).where(
                m.Delivery.status == "sending", m.Delivery.started < stamp-timedelta(minutes=2)).limit(50))).all()
            for item in interrupted:
                item.status, item.finished, item.result = "unknown", stamp, item.result | providers.failure("interrupted")
                await self.aggregate(s, await s.get(m.Event, item.event_id))
            for table, condition in (
                (m.Window, m.Window.expires < stamp),
                (m.Event, (m.Event.created < stamp-timedelta(days=self.current["retention_days"])) &
                 m.Event.state.not_in(("expanding", *PENDING)))):
                ids = list(await s.scalars(select(table.id).where(condition).limit(250)))
                if ids:
                    if table == m.Event:
                        await s.execute(delete(m.Delivery).where(m.Delivery.event_id.in_(ids)))
                    await s.execute(delete(table).where(table.id.in_(ids)))

    async def run(self):
        while not self.closing:
            self.wakeup.clear()
            self.heartbeat = now()
            try:
                for target, task in list(self.active.items()):
                    if task.done():
                        self.active.pop(target)
                        if not task.cancelled() and task.exception():
                            self.fault(task.exception())
                if time.monotonic() >= self.cleanup_at:
                    await self.maintain()
                    self.cleanup_at = time.monotonic()+60
                try:
                    await self.refresh.poll()
                except Exception as exc:  # noqa: BLE001 - do not starve unrelated channels
                    self.refresh.pending = True
                    self.fault(exc)
                more = await self.expand()
                d = self.m.Delivery
                if not self.closing and len(self.active) < 8:
                    async with self.db.session() as s:
                        rows = (await s.execute(select(d.id, d.target).where(
                            d.status == "pending", d.available <= now(), d.target.not_in(list(self.active))
                        ).order_by(d.priority, d.name, d.target, d.available, d.id).limit(64))).all()
                    for identity, target in rows:
                        if self.closing:
                            break
                        if target in self.active:
                            continue
                        task = asyncio.create_task(self.dispatch(identity))
                        task.add_done_callback(lambda _: self.wakeup.set())
                        self.active[target] = task
                        if len(self.active) == 8:
                            break
                if more:
                    continue
            except Exception as exc:  # noqa: BLE001 - isolate provider and observer failures
                self.fault(exc)
            try:
                await asyncio.wait_for(self.wakeup.wait(), timeout=1 if any(
                    v["enabled"] for v in self.current["events"].values()) else 30)
            except TimeoutError:
                pass

    async def login(self, request, actor, method):
        if not self.enabled("login"):
            return
        import ipaddress
        ip = ""
        if request.client:
            try:
                address = ipaddress.ip_address(request.client.host)
                ip = str(ipaddress.ip_network((address, 24 if address.version == 4 else 48), strict=False))
            except ValueError:
                pass
        await self.emit("login", uid(), {"name": actor.username, "role": actor.role, "method": method, "ip": ip},
                        subject=actor.id)

    async def proposal(self, rows, user):
        if rows and self.enabled("proposal"):
            names = "、".join(v.public_name[:80] for v in rows[:10])
            await self.emit("proposal", rows[0].id, {"name": user.username, "count": len(rows), "details": names},
                            subject=user.id)
