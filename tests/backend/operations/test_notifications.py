"""Notification administration and dispatch through the real application."""
import asyncio

import pytest

ROOT = "/api/v1/notifications"


async def test_notification_dispatch(db_app):
    client = db_app.web
    response = await client.get(ROOT + "/policy")
    assert response.status_code == 200
    policy = response.json()
    assert not any(event["enabled"] for event in policy["events"].values())
    providers = (await client.get(ROOT + "/providers")).json()
    assert len(providers) == 14
    value = {"name": "测试", "type_id": "webhook", "enabled": True, "config": {"url": "https://example.org/example-secret"}}
    response = await client.post(ROOT + "/channels", json=value)
    assert response.status_code == 201 and "example-secret" not in response.text
    channel = response.json()
    assert channel["has"]["url"]
    policy["events"]["login"]["enabled"] = True
    assert (await client.post(ROOT + "/policy/publish", json=policy)).status_code == 200
    center = db_app.app.state.notifications

    async def reject(*args):
        return {"status": "failed", "reason": "auth", "http_status": 403, "message": "检查权限"}

    center.send = reject
    await center.emit("login", "sample", {"name": "admin", "role": "admin", "method": "密码"})
    for _ in range(80):
        result = (await client.get(ROOT + "/events")).json()
        if result["items"] and result["items"][0]["state"] == "failed":
            break
        await asyncio.sleep(.05)
    event = result["items"][0]
    detail = (await client.get(ROOT + "/events/" + event["id"])).json()
    assert detail["deliveries"][0]["result"]["message"] == "检查权限"
    assert "example-secret" not in str(detail)


def test_provider_codes_and_partial_acceptance():
    from mcp_manager.operations.notifications.providers import parse
    assert parse("feishu", 200, {"code": 19021, "StatusCode": 0})["reason"] == "signature"
    assert parse("feishu", 200, {"code": 0})["status"] == "accepted"
    assert parse("wxpusher", 200, {"code": 1000, "data": [{"code": 1000}, {"code": 401}]})["status"] == "partial"
    assert parse("telegram", 429, {"parameters": {"retry_after": 42}})["retry_after"] == 42
    result = parse("dingtalk", 200, {"errcode": 19024, "errmsg": "do-not-store"})
    assert "do-not-store" not in str(result) and "关键词" in result["message"]


def test_transport_blocks_private_and_metadata():

    from mcp_manager.network.notification_transport import check_address
    for ip in ("127.0.0.1", "::1", "::ffff:169.254.169.254", "169.254.169.254", "100.100.100.200"):
        with pytest.raises(ValueError):
            check_address(ip, True)
    with pytest.raises(ValueError):
        check_address("192.168.1.1", False)
    check_address("192.168.1.1", True)


async def test_order_and_catalog_edges(db_app):
    from backend.gateway.test_consecutive_operation_failures import healthy_service, refresh
    row, faults, _ = await healthy_service(db_app, "http")
    client = db_app.web
    center = db_app.app.state.notifications
    seen = []

    async def deliver(channel, message, identity):
        seen.append((channel.name, message["title"]))
        return {"status": "accepted"}

    center.send = deliver
    for name, sort in (("second", 20), ("first", -10)):
        value = {"name": name, "type_id": "webhook", "enabled": True, "config": {"url": "https://example.org"}, "sort_order": sort}
        assert (await client.post(ROOT + "/channels", json=value)).status_code == 201
    assert [c["name"] for c in (await client.get(ROOT + "/channels")).json()["items"]] == ["first", "second"]
    doc = (await client.get(ROOT + "/policy")).json()
    doc["events"]["mcp_invalidated"]["enabled"] = True
    assert (await client.post(ROOT + "/policy/publish", json=doc)).status_code == 200
    faults["discovery"] = True
    for _ in range(4):
        await refresh(db_app, row, scheduled=True, fail=True)
    faults["discovery"] = False
    await refresh(db_app, row, scheduled=True)
    for _ in range(120):
        if len(seen) >= 4:
            break
        await asyncio.sleep(.05)
    assert len(seen) == 4 and seen[0][0] == "first", seen
    assert sum("失效" in title for _, title in seen) == 2
    assert sum("恢复" in title for _, title in seen) == 2


async def test_unsaved_channel_test_does_not_persist(db_app):
    client = db_app.web
    async def send(*args):
        return {"status": "accepted"}
    db_app.app.state.notifications.send = send
    response = await client.post(ROOT + "/test", json={
        "name": "临时", "type_id": "webhook", "config": {"url": "https://example.org"}})
    assert response.status_code == 200 and response.json()["status"] == "accepted"
    assert (await client.get(ROOT + "/channels")).json()["total"] == 0
    assert (await client.get(ROOT + "/events")).json()["total"] == 0


async def test_reveal_pause_revision_and_removal(db_app):
    client = db_app.web
    policy = (await client.get(ROOT + "/policy")).json()
    assert (await client.post(ROOT + "/pause", json=policy)).status_code == 200
    assert (await client.post(ROOT + "/resume", json=policy)).status_code == 409
    policy = (await client.get(ROOT + "/policy")).json()
    assert (await client.post(ROOT + "/resume", json=policy)).status_code == 200
    channel = (await client.post(ROOT + "/channels", json={
        "name": "A", "type_id": "webhook", "enabled": True, "config": {"url": "https://example.org","secret":"private-test"}})).json()
    path = ROOT + "/channels/" + channel["id"]
    update = {"revision": channel["revision"], "config":{"url":"https://other.example"}}
    assert (await client.patch(path, json=update)).status_code == 422
    assert (await client.patch(path, json={"revision":"stale"})).status_code == 409
    assert "private-test" not in (await client.get(path)).text
    assert (await client.post(ROOT + "/simulate", json={})).status_code in (404, 405)
    assert (await client.post(path + "/reveal", json={"revision":"stale"})).status_code == 409
    exposed = await client.post(path + "/reveal", json={"revision": channel["revision"]})
    assert exposed.status_code == 200 and "no-store" in exposed.headers["cache-control"]
    assert exposed.json()["secret"] == "private-test"
    logs = await client.get("/api/v1/audit-logs", params={"action": "notification.channel.reveal"})
    assert logs.json()["total"] == 1 and "private-test" not in logs.text
    assert (await client.get(ROOT + "/events")).json()["total"] == 0
    client.headers.pop("X-CSRF-Token")
    assert (await client.post(path + "/reveal", json=update)).status_code == 403
    assert (await client.request("DELETE",path,json=update)).status_code == 403


async def test_retries_keep_each_attempt(db_app, monkeypatch):
    from mcp_manager.operations.notifications import center as module
    client = db_app.web
    center = db_app.app.state.notifications
    created = (await client.post(ROOT + "/channels", json={
        "name": "临时", "type_id": "webhook", "enabled": True,
        "config": {"url": "https://example.org"}})).json()
    assert created["retries"] == 3
    doc = (await client.get(ROOT + "/policy")).json()
    doc["events"]["proposal"]["enabled"] = True
    await client.post(ROOT + "/policy/publish", json=doc)
    calls = []

    async def send(*args):
        import httpx
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectTimeout("sensitive")
        return 204, None
    monkeypatch.setattr(module, "BACKOFF", (0,)*10)
    monkeypatch.setattr(center.transport, "http_send", send)
    identity = await center.emit("proposal","batch",{"name": "测试", "count": 1, "details": "服务"})
    for _ in range(80):
        detail = (await client.get(ROOT + "/events/" + identity)).json()
        if detail["state"] == "accepted":
            break
        await asyncio.sleep(.1)
    assert detail["state"] == "accepted" and len(calls) == 3
    attempts = sorted(detail["deliveries"], key=lambda item:item["attempt"])
    assert [i["status"] for i in attempts] == ["failed", "failed", "accepted"]
    assert "sensitive" not in str(detail)
    assert (await client.get(ROOT + "/events?status=failed")).json()["total"] == 0
    assert (await client.get(ROOT + "/events?status=accepted")).json()["total"] == 1
    for i, c in enumerate((0, 5, -1, 11)):
        result = await client.post(ROOT + "/channels", json={
            "name": str(i), "type_id":"webhook", "retries":c})
        assert result.status_code == (201 if 0 <= c <= 10 else 422)


def test_all_providers_and_safe_rate_limits():
    from mcp_manager.operations.notifications.providers import REGISTRY, build, channel_config, parse
    fixtures = {
        "feishu": {"url": "https://open.feishu.cn/hook", "secret":"sample"},
        "wecom": {"url": "https://qyapi.weixin.qq.com/send"},
        "dingtalk": {"url":"https://oapi.dingtalk.com/robot/send", "secret":"sample"},
        "ntfy": {"topic":"foo"}, "gotify":{"base_url":"https://example.org/group","token":"abc"},
        "telegram":{"token":"foo:1","chat_id":"2"}, "serverchan":{"key":"scx-12-sample"},
        "bark":{"key":"sample"}, "pushplus":{"token":"sample"}, "wxpusher":{"token":"sample"},
        "smtp":{"host":"mail.example.org","port":"465","sender":"a@example.org","recipients":"b@example.org"},
        "resend":{"token":"sample","sender":"a@example.org","recipients":"b@example.org"},
        "webhook":{"url":"https://example.org","secret":"demo"},
        "custom":{"url":"https://example.org","body":'{"message":"{{content}}"}'},
    }
    assert set(fixtures) == set(REGISTRY)
    for kind, config in fixtures.items():
        public, private = channel_config(kind, config, {}, [], True)
        if kind == "smtp":
            continue
        message = {"title": "通知", "content": 'text "test"', "timestamp": "sample", "severity": "info", "event_type": "login"}
        spec = build(kind, public | private, message, "id", timestamp=1234)
        assert spec["url"].startswith("https://") and spec["content"]
    assert parse("dingtalk", 200, {"errcode":310000,"errmsg":"sign not match"})["reason"] == "signature"
    assert parse("telegram", 429, {"parameters":{"retry_after":30}})["retryable"]
    assert not parse("custom", 429, {}).get("retryable")
    assert parse("feishu", 200, {"code": 11232})["retryable"]


@pytest.mark.parametrize('threshold', [1, 3])
async def test_scheduled_summary_and_frozen_delete(db_app, threshold):
    from datetime import timedelta

    from backend.gateway.test_consecutive_operation_failures import healthy_service
    from mcp_manager import app as application
    from mcp_manager.database import set_setting

    app, client = db_app.app, db_app.web
    center = app.state.notifications
    messages = []
    async def send(channel, message, identity):
        messages.append(message)
        return {"status":"accepted"}
    center.send = send
    await client.post(ROOT + "/channels", json={"type_id":"webhook","name":"example","enabled":True,
                                               "config":{"url":"https://example.org"}})
    doc = (await client.get(ROOT + "/policy")).json()
    for event in doc["events"].values():
        event["enabled"] = True
    await client.post(ROOT + "/policy/publish", json=doc)
    _row, faults, _ = await healthy_service(db_app,"http")
    await set_setting(db_app.db, "refresh_enabled", True)
    app.state.catalog.startup_failure_threshold = threshold
    for index, fail in enumerate((True,False)):
        faults["discovery"] = fail
        app.state.refresh_next = application.now()-timedelta(seconds=1)
        store = app.state.jobs.store
        previous = {job['id'] for job in (await store.list_jobs())['items']}
        await application._scheduled_refresh(app)
        for _ in range(100):
            if len(messages) > index:
                break
            await asyncio.sleep(.1)
        assert len(messages) == index+1
        assert messages[-1]["event_type"] == "scheduled_refresh"
        assert ("失败 1" if fail else "已恢复 1") in messages[-1]["content"]
        # Multiple jobs can have the same creation time. Identify this run by ID.
        [job] = [item for item in (await store.list_jobs())["items"] if item["id"] not in previous]
        result = await store.get_result(job["id"], 0)
        assert result["ok"] is (not fail)
        if not fail:
            assert "tool_count" in result["result"]
    preview = (await client.post(ROOT + "/events/delete-preview", json={"all":True})).json()
    assert preview["count"] == 2
    await center.emit("proposal","other",{"name": "admin","details": "new","count": 1})
    result = await client.post(ROOT + "/events/delete",json={"token":preview["token"],"confirm":True})
    assert result.json() == {"deleted":2,"skipped":0}
    assert (await client.get(ROOT + "/events")).json()["total"] == 1
    audit = (await client.get("/api/v1/audit-logs", params={"action":"notification.records.delete"})).json()
    detail = (await client.get("/api/v1/audit-logs/" + audit["items"][0]["event_id"])).json()
    assert detail["details"]["count"] == 2


async def test_shutdown_finishes_inflight_receipt(db_app):
    web = db_app.web
    center = db_app.app.state.notifications
    started, release = asyncio.Event(), asyncio.Event()

    async def send(*args):
        started.set()
        await release.wait()
        return {"status": "accepted"}

    center.send = send
    await web.post(ROOT + "/channels", json={
        "name": "shutdown", "type_id": "webhook", "enabled": True,
        "config": {"url": "https://example.org"},
    })
    settings = (await web.get(ROOT + "/policy")).json()
    settings["events"]["login"]["enabled"] = True
    await web.post(ROOT + "/policy/publish", json=settings)
    identity = await center.emit("login", "closing", {"name": "Example"})
    await asyncio.wait_for(started.wait(), 10)
    shutdown = asyncio.create_task(center.close())
    await asyncio.sleep(.1)
    release.set()
    await asyncio.wait_for(shutdown, 10)
    detail = (await web.get(ROOT + "/events/" + identity)).json()
    assert detail["state"] == "accepted"
    assert len(detail["deliveries"]) == 1


async def test_event_channels_exclude_disabled_and_future_targets(db_app):
    web = db_app.web
    center = db_app.app.state.notifications
    sent = []

    async def send(channel, message, identity):
        sent.append((channel.name, message["event_type"]))
        return {"status": "accepted"}

    async def add(name, enabled=True):
        response = await web.post(ROOT + "/channels", json={
            "name": name, "enabled": enabled, "type_id": "webhook",
            "config": {"url": "https://example.org/" + name},
        })
        return response.json()["id"]

    center.send = send
    first, second, disabled = await add("first"), await add("second"), await add("disabled", False)
    settings = (await web.get(ROOT + "/policy")).json()
    events = settings["events"]
    events["login"].update(enabled=True, all_channels=False, targets=[first])
    events["proposal"].update(enabled=True, all_channels=False, targets=[first, second, disabled])
    events["scheduled_refresh"].update(enabled=True, all_channels=True)
    assert (await web.post(ROOT + "/policy/publish", json=settings)).status_code == 200
    await add("third")
    for kind in ("login", "proposal", "scheduled_refresh"):
        await center.emit(kind, "sample", {"name": "demo"})
    for _ in range(100):
        if len(sent) == 6:
            break
        await asyncio.sleep(.1)
    assert sorted(sent) == [
        ("first", "login"), ("first", "proposal"), ("first", "scheduled_refresh"),
        ("second", "proposal"), ("second", "scheduled_refresh"), ("third", "scheduled_refresh"),
    ]


async def test_history_limits_protect_active_and_restore(db_app):
    client = db_app.web
    path = ROOT + "/policy"
    config = (await client.get(path)).json()
    assert config["history_limit"] == 3 and "draft" not in config
    assert (await client.put(path + "/draft", json={})).status_code in (404, 405)
    for event in config["events"].values():
        assert event["title"] and event["body"] and "{{time}}" in event["body"]
        assert "unmatched" not in event
    versions = []
    for n in range(4):
        config["events"]["login"].update(title="", body="", cooldown=n)
        saved = await client.post(path + "/publish", json=config)
        assert saved.status_code == 200
        config = (await client.get(path)).json()
        assert config["events"]["login"]["body"] == config["templates"]["login"]["body"]
        versions.append(config["version"])
    history = (await client.get(path + "/history")).json()
    assert [v["version"] for v in history] == versions[:0:-1]
    assert history[0]["active"] and not history[1]["active"]
    stale = {"revision": config["revision"]}
    assert (await client.request("DELETE", path + "/history/" + versions[-1], json=stale)).status_code == 409
    result = await client.request("DELETE", path + "/history/" + versions[1], json=stale)
    assert result.status_code == 200
    assert (await client.put(path + "/history", json=dict(stale, history_limit=1))).status_code == 409
    revision = result.json()["revision"]
    assert (await client.put(path + "/history", json={"revision": revision, "history_limit": 0})).status_code == 422
    result = await client.put(path + "/history", json={"revision": revision, "history_limit": 1})
    assert result.status_code == 200
    restored = dict(history[1]["document"], revision=result.json()["revision"])
    assert (await client.post(path + "/publish", json=restored)).status_code == 200
    [active] = (await client.get(path + "/history")).json()
    assert active["active"] and active["version"] not in versions
    assert active["document"]["events"]["login"]["cooldown"] == 2


def test_rule_filter_and_template_precedence():
    from datetime import UTC, datetime

    from mcp_manager.operations.notifications import policy

    config = policy.defaults()
    setting = config["events"]["login"]
    setting.update(enabled=True, title="Event", body="Hello {{name}}")
    assert not policy.decide(setting, "a", {"role": "user"})[0]
    setting["rules"] = [{"field": "role", "value": "admin", "action": "send", "title": "Admin"}]
    setting = policy.validate(config)["events"]["login"]
    assert policy.decide(setting, "a", {"role": "user"})[0] == "rule"
    reason, rule = policy.decide(setting, "a", {"role": "admin"})
    assert not reason and rule["title"] == "Admin" and rule["body"] == "Hello {{name}}"
    stamp = datetime(2026, 1, 1, 19, tzinfo=UTC)
    message = policy.render("login", {"name": "Alex"}, rule, stamp, "Asia/Shanghai", "")
    assert message["timestamp"] == "2026-01-02T03:00:00+08:00"
    setting["rules"][0]["action"] = "suppress"
    assert policy.decide(setting, "a", {"role": "admin"})[0] == "rule"
    assert not policy.decide(setting, "a", {"role": "user"})[0]


async def test_notification_local_time_and_filters(db_app):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from mcp_manager.database import now, set_setting

    client = db_app.web
    await set_setting(db_app.db, "timezone", "Asia/Tokyo")
    assert (await client.get(ROOT + "/health")).json()["timezone"] == "Asia/Tokyo"
    channel = (await client.post(ROOT + "/channels", json={
        "type_id": "webhook", "name": "test", "enabled": True, "config": {"url": "https://example.org"}})).json()
    center = db_app.app.state.notifications

    async def send(row, message, identity):
        assert datetime.fromisoformat(message["timestamp"]).utcoffset() == timedelta(hours=9)
        return {"status": "accepted"}

    center.send = send
    result = await client.post(ROOT + "/channels/" + channel["id"] + "/test", json={"revision": channel["revision"]})
    assert result.json()["at"].endswith("+09:00")
    doc = (await client.get(ROOT + "/policy")).json()
    doc["events"]["login"]["enabled"] = True
    await client.post(ROOT + "/policy/publish", json=doc)
    local = now().astimezone(ZoneInfo("Asia/Tokyo")).replace(tzinfo=None)
    await center.emit("login", "tz", {"name": "Demo"})
    for offset, count in ((-1, 1), (1, 0)):
        params = {"from": (local + timedelta(minutes=offset)).isoformat()}
        assert (await client.get(ROOT + "/events", params=params)).json()["total"] == count


def test_refresh_title_offers_only_available_variables():
    from mcp_manager.operations.notifications import policy

    doc = policy.defaults()
    event = doc["events"]["scheduled_refresh"]
    for old in ("", "MMG · {{event}} {{name}}", "刷新了 {{count}} 项"):
        event["title"] = old
        title = policy.resolved(doc)["events"]["scheduled_refresh"]["title"]
        assert title == (old if "{{count}}" in old else "MMG · {{event}}")


def test_refresh_sections_templates_and_incomplete():
    from datetime import UTC, datetime

    from mcp_manager.operations.notifications import policy
    from mcp_manager.operations.notifications.refresh import summarize

    keys = ["healthy", "broken", "fixed", "unknown", "cancelled", "missing"]
    plan = {"names": {v: v for v in keys}, "items": keys + ["broken"], "recovered": ["fixed"],
            "disabled": ["off"], "missing": 0}
    job = {"created_at": "2027-01-01T00:00:00", "updated_at": "2027-01-01T00:00:04", "status": "completed"}
    result = {0: {"ok": True}, 1: {"ok": False, "code": "discovery_failed"}, 2: {"ok": True},
              3: {"outcome_unknown": True}, 4: {"cancelled": True}, 6: {"ok": True}}
    facts = summarize(plan, result, job)
    assert facts["failed.number"] == 1 and facts["incomplete.number"] == 3
    assert facts["recovered.number"] == facts["success.number"] == facts["disabled.number"] == 1
    assert facts["severity"] == "warning"
    doc = policy.resolved(policy.defaults())
    event = doc["events"]["scheduled_refresh"]

    def render(values):
        return policy.render("scheduled_refresh", values, event, datetime.now(UTC), "Asia/Shanghai", "")["content"]

    body = render(facts)
    assert "成功 1" in body and "手动禁用 1" in body and "耗时 4.0 秒" in body
    assert "healthy" not in body and "off" not in body and "broken" in body and "fixed" in body
    assert "unknown" in body and "cancelled" in body and "missing" in body
    assert "healthy" not in facts["details"] and "broken" in facts["details"]
    assert summarize(plan, {}, job)["severity"] == "warning"
    assert summarize(plan, {i: {"ok": True} for i in range(7)}, job)["severity"] == "success"
    event["body"] = "{{success.details}}\n{{disabled.details}}"
    policy.validate(doc)
    assert "healthy" in render(facts) and "off" in render(facts)
    event["body"] = "{{success.secret}}"
    with pytest.raises(ValueError):
        policy.validate(doc)


def test_email_wrapping_and_escape(monkeypatch):
    import json

    from mcp_manager.network import notification_transport as transport
    from mcp_manager.operations.notifications.providers import build

    class Mail:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def send_message(self, mail, **kwargs):
            messages.append(mail)
            return {}

    messages = []
    monkeypatch.setattr(transport.smtplib, "SMTP", Mail)
    cfg = {"sender": "a@example.org", "recipients": "b@example.org", "token": "example",
           "host": "example.org", "port": "465", "security": "SSL"}
    message = {"title": "通知", "content": "a<b>\n" + "x"*250}
    transport._mail(cfg, message, "")
    payload = json.loads(build("resend", cfg, message, "example")["content"])
    assert messages[0].get_body(("plain",)).get_content().strip() == payload["text"] == message["content"]
    for html in (messages[0].get_body(("html",)).get_content(), payload["html"]):
        assert "&lt;b&gt;" in html and "pre-wrap" in html and "break-word" in html


async def test_routed_content_and_delivery_status(db_app):
    web = db_app.web
    center = db_app.app.state.notifications
    results = {}
    entered, release = asyncio.Event(), asyncio.Event()

    async def send(channel, message, identity):
        results[channel.name] = message
        entered.set()
        await release.wait()
        return {"status": "accepted" if channel.name == "A" else "failed"}

    center.send = send
    targets = []
    for name in ("A", "B"):
        item = (await web.post(ROOT + "/channels", json={
            "name": name, "type_id": "webhook", "enabled": True,
            "config": {"url": "https://example.org/" + name}})).json()
        targets.append(item["id"])
    settings = (await web.get(ROOT + "/policy")).json()
    settings["events"]["mcp_invalidated"].update(enabled=True, rules=[
        {"field": "phase", "value": "recovered", "targets": [target], "title": name,
         "body": name + " {{name}} {{time}}"} for name, target in zip(("A", "B"), targets, strict=True)])
    assert (await web.post(ROOT + "/policy/publish", json=settings)).is_success
    identity = await center.emit("mcp_invalidated", "a", {"phase": "recovered", "name": "demo"})
    try:
        await asyncio.wait_for(entered.wait(), 10)
        assert (await web.get(ROOT + "/events?status=sending")).json()["total"] == 1
    finally:
        release.set()
    for _ in range(120):
        detail = (await web.get(ROOT + "/events/" + identity)).json()
        if detail["state"] == "partial":
            break
        await asyncio.sleep(.05)
    assert detail["event_status"] == "recovered" and detail["object"] == "demo"
    assert (await web.get(ROOT + "/events?status=partial")).json()["total"] == 1
    assert (await web.get(ROOT + "/events?status=failed")).json()["total"] == 0
    assert len(detail["deliveries"]) == 2
    for item in detail["deliveries"]:
        expected = results[item["name"]]
        assert item["notification"] == {key: expected[key] for key in ("title", "content")}
