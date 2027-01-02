"""Deterministic formatting and routing for notification delivery."""
import re
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError

TITLES = {"login": "登录成功", "proposal": "提议待审批", "scheduled_refresh": "定时刷新",
          "mcp_invalidated": "MCP 失效与恢复"}
REFRESH_GROUPS = {"success": "成功", "failed": "失败", "recovered": "已恢复",
                  "disabled": "手动禁用", "incomplete": "未完成"}
REFRESH_FIELDS = tuple(f"{key}.{part}" for key in REFRESH_GROUPS for part in ("number", "details")) + (
    "duration", "notes")
REFRESH_SUMMARY = (
    "成功 {{success.number}}\n失败 {{failed.number}}\n{{failed.details}}\n"
    "已恢复 {{recovered.number}}\n{{recovered.details}}\n手动禁用 {{disabled.number}}\n"
    "未完成 {{incomplete.number}}\n{{incomplete.details}}\n{{notes}}\n{{duration}}"
)
LEGACY_REFRESH = "{{details}}\n{{time}}\n{{url}}"

NAMED_TITLE = "MMG · {{event}} {{name}}"
LEGACY_REFRESH_TEMPLATES = {"title": NAMED_TITLE, "body": LEGACY_REFRESH}

TEMPLATES = {
    kind: {"title": "MMG · {{event}}" if kind == "scheduled_refresh" else NAMED_TITLE,
           "body": body + "\n{{time}}\n{{url}}"}
    for kind, body in {
        "login": "登录方式 {{method}}  {{ip}}",
        "proposal": "新增 {{count}} 条待审批提议\n{{details}}",
        "scheduled_refresh": REFRESH_SUMMARY,
        "mcp_invalidated": "{{details}}",
    }.items()
}
VARIABLES = ("name", "method", "ip", "role", "count", "details", "event", "phase", "severity", "time", "url")


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Rule(Schema):
    field: str
    value: str = Field(max_length=128)
    targets: list[str] = []
    action: str = "send"
    title: str = Field(default="", max_length=160)
    body: str = Field(default="", max_length=3000)


class Setting(Schema):
    enabled: bool = False
    all_channels: bool = True
    targets: list[str] = []
    cooldown: int = Field(default=0, ge=0, le=86400)
    title: str = Field(default="", max_length=160)
    body: str = Field(default="", max_length=3000)
    recovery: bool = True
    every: bool = False
    include_ip: bool = True
    rules: list[Rule] = Field(default_factory=list, max_length=50)


class Policy(Schema):
    events: dict[str, Setting]
    retention_days: int = Field(default=90, ge=1, le=3650)
    max_batches: int = Field(default=20, ge=1, le=1000)
    max_sends: int = Field(default=100, ge=1, le=5000)
    failure_limit: int = Field(default=5, ge=1, le=100)
    expiry_minutes: int = Field(default=60, ge=1, le=1440)


def defaults():
    return Policy(events={key: Setting(cooldown=delay) for key, delay in
                          {"scheduled_refresh": 0, "mcp_invalidated": 3600, "login": 300, "proposal": 60}.items()}).model_dump()


def interpolate(text, fields):
    def replace(match):
        if match[1] not in fields:
            raise ValueError("模板使用了未登记的变量")
        return str(fields[match[1]])
    if "{{" in re.sub(r"\{\{(\w+(?:\.\w+)?)\}\}", "", text):
        raise ValueError("请检查模板变量格式")
    return re.sub(r"\{\{(\w+(?:\.\w+)?)\}\}", replace, text)


def refresh_text(template, fields):
    # Omit empty list lines without removing intentional spacing in custom templates.
    empty = {"{{" + k + "}}" for k in REFRESH_FIELDS if not fields.get(k)}
    return "\n".join(interpolate(line, fields) for line in template.split("\n") if line.strip() not in empty)


def resolved(document):
    # Pre-0017 records used empty strings for templates and an explicit fallback.
    events = {}
    for kind, config in document["events"].items():
        event = dict(config)
        event.pop("unmatched", None)
        for key, default in TEMPLATES[kind].items():
            if not event[key].strip() or (kind == "scheduled_refresh" and event[key] == LEGACY_REFRESH_TEMPLATES[key]):
                event[key] = default
        events[kind] = event
    return dict(document, events=events)


def validate(document):
    try:
        policy = Policy.model_validate(document)
    except ValidationError as exc:
        raise ValueError("策略字段或取值无效，请检查 " + ".".join(map(str, exc.errors()[0]["loc"]))) from None
    if set(policy.events) != set(TITLES):
        raise ValueError("事件类型不完整")
    for kind, event in policy.events.items():
        fields = dict.fromkeys(VARIABLES + (REFRESH_FIELDS if kind == "scheduled_refresh" else ()), "")
        for source in [event, *event.rules]:
            interpolate(source.title, fields)
            interpolate(source.body, fields)
        for rule in event.rules:
            rule.value = rule.value.strip()
            if (not rule.value or rule.action not in ("send", "suppress")
                    or rule.field not in ("name", "role", "method", "phase", "severity")):
                raise ValueError("请选择路由条件并填写匹配值")
    return resolved(policy.model_dump())


def decide(event, target, facts):
    if not event["enabled"]:
        return "disabled", event
    if not event["all_channels"] and target not in event["targets"]:
        return "unsubscribed", event
    if facts.get("phase") == "recovered" and not event["recovery"]:
        return "recovery_off", event
    for i, rule in enumerate(event["rules"]):
        if rule["targets"] and target not in rule["targets"]:
            continue
        value = facts.get(rule["field"], "info" if rule["field"] == "severity" else None)
        if value == rule["value"]:
            return ("rule" if rule["action"] == "suppress" else ""), dict(
                event, title=rule["title"] or event["title"], body=rule["body"] or event["body"], rule=i+1)
    # A send rule is an allowlist across the event's subscriptions. Exclusions alone are a denylist.
    limited = any(rule["action"] == "send" for rule in event["rules"])
    return ("rule" if limited else ""), event


def render(kind, facts, settings, stamp, timezone, url):
    label = TITLES[kind]
    if kind == "mcp_invalidated":
        label = "MCP 已恢复" if facts.get("phase") == "recovered" else "MCP 失效"
    fields = {k: str(facts.get(k, "")) for k in VARIABLES}
    fields.update(event=label, time=stamp.astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%d %H:%M:%S %Z"),
                  url=url, severity=facts.get("severity", "info"))
    if not settings["include_ip"]:
        fields["ip"] = ""
    title = settings["title"] or TEMPLATES[kind]["title"]
    template = settings["body"] or TEMPLATES[kind]["body"]
    if kind == "scheduled_refresh":
        fields.update({k: str(facts.get(k, "")) for k in REFRESH_FIELDS})
        if "success.number" not in facts and template == TEMPLATES[kind]["body"]:
            template = LEGACY_REFRESH
        content = refresh_text(template, fields)
    else:
        content = interpolate(template, fields)
    content = content.strip()
    if len(content) > 8192:
        content = content[:8180] + "\n…（正文已截断）"
    return {"title": interpolate(title, fields).strip()[:200], "content": content,
                "event_type": kind, "severity": fields["severity"], "timestamp": stamp.astimezone(ZoneInfo(timezone)).isoformat()}
