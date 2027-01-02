"""Summarize completed jobs by ordinal without decoding redacted item labels."""
from contextvars import ContextVar
from datetime import datetime

from sqlalchemy import select

from ...database import now
from . import policy

_current = ContextVar("notification_refresh", default=None)


class RefreshObserver:
    def __init__(self, center):
        self.center = center
        self.pending = True

    async def submit(self, operation):
        center = self.center
        state = center.state
        snapshot = {"disabled": [], "names": {}, "missing": 0, "items": []}
        try:
            async with center.db.session() as session:
                has_target = await session.scalar(select(center.m.Channel.id).where(
                    center.m.Channel.enabled.is_(True)).limit(1))
        except Exception as exc:  # noqa: BLE001 - still run the scheduled job
            center.fault(exc)
            has_target = False
        if not has_target:
            targets = await state.catalog.refresh_targets()
            await state.jobs.submit("mcp.scheduled_refresh", targets, operation)
            return
        targets = await state.catalog.refresh_targets(snapshot=snapshot)
        run_id = None
        snapshot["items"] = [t["server_id"] for t in targets]

        async def created(identity):
            nonlocal run_id
            try:
                async with center.db.locked() as s:
                    s.add(center.m.Run(id=identity, plan=snapshot, created=now()))
                run_id = identity
                self.pending = True
                center.wakeup.set()
            except Exception as exc:  # noqa: BLE001 - isolate provider and observer failures
                center.fault(exc)

        async def target(value):
            info = {}
            token = _current.set(info)
            try:
                return await operation(value)
            finally:
                _current.reset(token)
                if info and run_id:
                    try:
                        async with center.db.locked() as s:
                            run = await s.get(center.m.Run, run_id)
                            if run:
                                key = "opened" if info.get("phase") == "opened" else "recovered"
                                run.plan = {**run.plan, key: [*run.plan.get(key, []), value["server_id"]]}
                    except Exception as exc:  # noqa: BLE001 - never replace the original refresh result
                        center.fault(exc)

        try:
            await state.jobs.submit("mcp.scheduled_refresh", targets, target, on_created=created)
        except Exception:
            await center.emit("scheduled_refresh", "rejected-" + now().isoformat(),
                              dict(summarize(snapshot, {}, None), severity="error", notes="调度未受理，请检查后台作业容量",
                                   details="调度未受理，请检查后台作业容量"),
                              subject="rejected")
            raise

    async def transition(self, scope, name, old, new, sequence):
        try:
            await self._transition(scope, name, old, new, sequence)
        except Exception as exc:  # noqa: BLE001 - isolate provider and observer failures
            self.center.fault(exc)

    async def _transition(self, scope, name, old, new, sequence):
        center = self.center
        context = _current.get()
        if context is not None and not new and old.get("last_refresh_failure_at"):
            context["recovered"] = True
        if not center.enabled("mcp_invalidated"):
            return
        opened = new.get("invalidated") and not old.get("invalidated")
        recovered = (old.get("invalidated") and not new.get("invalidated")
                     and old.get("cache_error_code") not in {"auth_required", "oauth_failed"}
                     and old.get("startup_failure_count", 0))
        if not opened and not recovered:
            return
        phase = "opened" if opened else "recovered"
        count = (new if opened else old)["startup_failure_count"]
        source = (scope.server_id, scope.owner, scope.revision, scope.credential_generation, phase, sequence)
        details = (f"连续失败 {count} 次，阈值 {center.state.catalog.startup_failure_threshold}，"
                   + new.get("last_startup_error_code", "unknown") if opened else "可用性已恢复")
        facts = {"name": name[:100], "count": count, "phase": phase, "severity": "error" if opened else "success",
                     "details": details + (" · 用户作用域" if scope.owner != "service" else " · 服务作用域")}
        skip = []
        if context is not None and center.enabled("scheduled_refresh"):
            context["phase"] = phase
            if recovered:
                context["recovered"] = True
            rule = center.current["events"]["scheduled_refresh"]
            # Failure runs need an edge as well, since Jobs stores only the diagnostic for a failed item.
            if not rule["rules"]:
                skip = None if rule["all_channels"] else rule["targets"]
        if skip is not None:
            await center.emit("mcp_invalidated", source, facts, skip=skip)

    async def poll(self):
        if not self.pending:
            return
        c = self.center
        self.pending = False
        async with c.db.session() as s:
            runs = (await s.scalars(select(c.m.Run).order_by(c.m.Run.created).limit(20))).all()
        if not runs:
            return
        self.pending = True
        store = c.state.jobs.store
        for run in runs:
            job = await store.get_status(run.id)
            if job and job["status"] in ("queued", "running"):
                continue
            items = run.plan["items"]
            results = {}
            for index in range(len(items)):
                result = await store.get_result(run.id, index) if job else None
                if result:
                    results[index] = result
            summary = summarize(run.plan, results, job)
            if summary["severity"] != "info" or c.current["events"]["scheduled_refresh"]["every"]:
                await c.emit("scheduled_refresh", run.id, summary)
            async with c.db.locked() as s:
                current = await s.get(c.m.Run, run.id)
                if current:
                    await s.delete(current)


def summarize(plan, results, job):
    groups = {}
    names = plan["names"]
    for i, server in enumerate(plan["items"]):
        groups.setdefault(server, []).append(results.get(i, {}))
    sections = {key: [] for key in policy.REFRESH_GROUPS}
    sections["disabled"] = plan["disabled"]
    recovered = set(plan.get("recovered", []))
    for server, rows in groups.items():
        name = names[server]
        failures = [r for r in rows if r and not r.get("ok") and not r.get("cancelled") and not r.get("outcome_unknown")]
        if failures:
            code = str(failures[0].get("code") or "operation_failed")[:48]
            sections["failed"].append(f"{name}（{len(failures)}/{len(rows)} · {code}）")
        elif any(not r.get("ok") for r in rows):
            sections["incomplete"].append(name)
        elif server in recovered:
            sections["recovered"].append(name)
        else:
            sections["success"].append(name)
    notes = []
    if plan.get("opened"):
        notes.append(f"其中新失效 {len(set(plan['opened']))} 个")
    if plan["missing"]:
        notes.append("无有效授权主体 " + str(plan["missing"]))
    interrupted = not job or job["status"] in ("interrupted", "failed", "cancelled")
    if interrupted:
        notes.append("作业未正常完成")
    failed = interrupted or sections["failed"] or sections["incomplete"]
    facts = {"count": len(groups), "notes": "\n".join(notes), "duration": "",
             "severity": "warning" if failed else "success" if sections["recovered"] else "info"}
    if job:
        duration = datetime.fromisoformat(job["updated_at"]) - datetime.fromisoformat(job["created_at"])
        facts["duration"] = f"耗时 {duration.total_seconds():.1f} 秒"
    for key, values in sections.items():
        facts[key + ".number"] = len(values)
        facts[key + ".details"] = detail_lines(values)
    facts["details"] = policy.refresh_text(policy.REFRESH_SUMMARY, facts)
    return facts


def detail_lines(values):
    lines = []
    length = 0
    for i, value in enumerate(values):
        line = "• " + " ".join(value.splitlines())
        if length + len(line) > 2400:
            lines.append(f"… 另有 {len(values) - i} 个")
            break
        lines.append(line)
        length += len(line) + 1
    return "\n".join(lines)
