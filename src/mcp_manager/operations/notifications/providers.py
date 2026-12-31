"""Channel metadata drives both validation and the administrator editor."""
import hashlib
import hmac
import json
import re
from datetime import UTC, datetime
from urllib.parse import urlencode, urlsplit

from .adapters import BUILDERS, Request
from .formats import MESSAGE_FIELDS, json_object, render_json, serverchan, split

REGISTRY = {}


def provider(kind, label, base, help_url, help_text, fields):
    spec = []
    for item in fields.split():
        name, title, *options = item.split(":")
        spec.append({"key": name.strip("*!"), "label": title, "secret": "!" in name,
                         "required": "*" in name, "options": options})
    REGISTRY[kind] = {"type_id": kind, "label": label, "base": base, "help_url": help_url, "help": help_text, "fields": spec}


provider("dingtalk", "钉钉", "https://oapi.dingtalk.com", "https://open.dingtalk.com/document/robots/custom-robot-access",
         "在群内添加自定义机器人，复制完整 Webhook。按安全设置填写关键词或加签密钥。",
         "url*!:Webhook secret!:加签密钥 keyword:关键词 at_all:提醒所有人:否:是")
provider("feishu", "飞书", "https://open.feishu.cn", "https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot",
         "在群设置添加自定义机器人，复制 Webhook。启用签名时需填写对应密钥。",
         "url*!:Webhook secret!:签名密钥 keyword:关键词")
provider("wecom", "企业微信", "https://qyapi.weixin.qq.com", "https://developer.work.weixin.qq.com/document/path/99110",
         "添加群机器人，复制 Webhook 地址。提醒对象为逗号分隔的用户 ID。",
         "url*!:Webhook mentions!:提醒对象")
provider("bark", "Bark", "https://api.day.app", "https://github.com/Finb/Bark",
         "从客户端复制设备密钥。自建服务在网络设置内填写基础地址。",
         "key*!:设备密钥 group:分组 level:提醒:active:passive:timeSensitive")
provider("pushplus", "PushPlus", "https://www.pushplus.plus", "https://api.pushplus.plus/api-107783230",
         "在个人中心复制发送令牌。受理后平台异步推送。",
         "token*!:Token template:格式:txt:markdown channel:渠道 topic!:群组 option!:附加参数")
provider("wxpusher", "WxPusher", "https://wxpusher.zjiecode.com", "https://github.com/wxpusher/wxpusher-docs",
         "极简推送填写 SPT。标准模式填写应用令牌和 UID 或主题 ID，多个值用逗号分隔。",
         "mode:模式:SPT:App token*!:SPT或应用令牌 uids!:UID列表 topics!:主题ID列表")
provider("serverchan", "Server 酱", "", "https://doc.max.ft07.com/api/",
         "从 Turbo、SC3 或 Max 获取 SendKey，按前缀自动选择接口。", "key*!:SendKey")
provider("telegram", "Telegram", "https://api.telegram.org", "https://core.telegram.org/bots/api#sendmessage",
         "用 BotFather 获取令牌，先向机器人发送消息，再填写 chat_id。使用反代时令牌会经过该服务器。",
         "token*!:Bot令牌 chat_id*!:会话ID")
provider("ntfy", "ntfy", "https://ntfy.sh", "https://docs.ntfy.sh/publish/",
         "在客户端订阅不可猜测的主题。私有服务可配置访问令牌。",
         "topic*!:主题 token!:访问令牌 priority:优先级:3:1:2:4:5 tags:标签")
provider("gotify", "Gotify", "", "https://gotify.net/docs/pushmsg",
         "在网络设置填写服务地址，创建应用并复制应用令牌。", "token*!:应用令牌 priority:优先级:5:1:3:8:10")
MAIL = "sender*!:发件地址 recipients*!:收件地址"
provider("resend", "Resend", "https://api.resend.com", "https://resend.com/docs/api-reference/emails/send-email",
         "验证域名并创建发送密钥。多个收件地址用逗号分隔。", "token*!:API密钥 " + MAIL + " reply_to!:回复地址")
provider("smtp", "SMTP 邮件", "", "https://docs.python.org/3/library/smtplib.html",
         "填写 SMTP 主机和授权码，多个收件地址用逗号分隔。使用 TLS 直连，不经过 HTTP 代理。",
         "host*:主机 port*:端口 security:加密方式:SSL:STARTTLS username!:账号 password!:授权码 " + MAIL)
provider("webhook", "Webhook", "", "",
         "POST 结构化 JSON，默认接受 2xx。可启用 HMAC-SHA256 签名和附加请求头。",
         "url*!:目标地址 secret!:签名密钥 headers!:请求头JSON")
provider("custom", "自定义 HTTP", "", "",
         "固定目标地址。JSON 模板可用 {{title}}、{{content}}、{{event_type}}、{{timestamp}}。成功条件示例 {\"ok\":true}。",
         "url*!:目标地址 method:方法:POST:PUT:PATCH:GET headers!:请求头JSON body!:请求体JSON condition!:成功条件JSON timeout:超时秒数")


def validate_url(value, proxy=False):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in (("http", "https", "socks5") if proxy else ("https",))
                or not parsed.hostname or parsed.fragment or parsed.port == 0
                or (not proxy and parsed.username is not None)
                or "\\" in value or any(ord(x) < 33 for x in value)):
            raise ValueError
        return parsed
    except ValueError:
        raise ValueError("请检查地址格式、协议、主机和端口，推送地址必须使用 HTTPS") from None


def channel_config(kind, changes, previous, clear, enabled):
    meta = REGISTRY[kind]
    fields = {f["key"]: f for f in meta["fields"]}
    keys = set(fields) | {"base_url", "allow_private", "proxy_mode", "proxy_url", "tags_label"}
    secrets = {k for k, f in fields.items() if f["secret"]} | {"proxy_url"}
    if not isinstance(changes, dict) or not isinstance(clear, list) or not all(
            isinstance(k, str) and k in secrets for k in clear) or set(changes) - keys:
        raise ValueError("未知配置字段")
    values = dict(previous)
    for key in clear:
        values.pop(key, None)
    for key, value in changes.items():
        if key == "allow_private":
            if type(value) is not bool:
                raise ValueError("内网开关必须是布尔值")
        elif (not isinstance(value, str) or len(value) > (8192 if key in secrets else 512)
              or any(c in value for c in "\r\n\0") and key not in ("body", "condition", "headers")):
            raise ValueError("字段格式或长度异常")
        if key not in secrets or value:
            values[key] = value
    for key, field in fields.items():
        options = field["options"]
        if options and values.setdefault(key, options[0]) not in options:
            raise ValueError("请检查" + field["label"])
        if enabled and field["required"] and not values.get(key, "").strip():
            raise ValueError("请填写" + field["label"])
    mode = values.setdefault("proxy_mode", "follow_system")
    if mode not in ("follow_system", "direct", "custom"):
        raise ValueError("不支持的代理模式")
    if values.get("base_url"):
        parsed = validate_url(values["base_url"])
        if parsed.query or kind in {"webhook", "custom", "smtp"}:
            raise ValueError("基础地址不应含查询参数，完整地址渠道不支持基础地址")
    if values.get("url"):
        parsed = validate_url(values["url"])
        if meta["base"] and parsed.hostname != urlsplit(meta["base"]).hostname:
            raise ValueError("请使用官方 Webhook 地址，反代请单独配置基础地址")
    if enabled and mode == "custom":
        validate_url(values.get("proxy_url", ""), True)
    moved = previous and any(previous.get(k, "") != values.get(k, "") for k in ("base_url", "url", "host", "port"))
    if moved and any(previous.get(k) and not changes.get(k) and k not in clear for k in secrets - {"proxy_url"}):
        raise ValueError("变更端点时请重新填写密钥与收件信息")
    if enabled:
        if kind == "gotify" and not values.get("base_url"):
            raise ValueError("请填写 Gotify 基础地址")
        if kind == "smtp":
            if not re.fullmatch(r"[a-zA-Z0-9.:-]+", values["host"]):
                raise ValueError("请检查 SMTP 主机名")
            if not values["port"].isdigit() or not 1 <= int(values["port"]) <= 65535:
                raise ValueError("SMTP 端口无效")
            if bool(values.get("username")) != bool(values.get("password")):
                raise ValueError("请同时填写账号和授权码")
        if kind in {"smtp", "resend"}:
            recipients = split(values["recipients"])
            if not recipients or any(not re.fullmatch(r"[^,\s@<>]+@[^,\s@<>]+", v)
                                     for v in [values["sender"], *recipients]):
                raise ValueError("请检查发件人和收件地址")
        if (kind == "wxpusher" and values["mode"] == "App" and (
                not (split(values.get("uids", "")) or split(values.get("topics", ""))) or any(
                    not x.isdigit() for x in split(values.get("topics", ""))))):
            raise ValueError("填写 UID 或数字主题 ID")
        if kind == "serverchan":
            serverchan(values["key"])
        if kind == "custom":
            if not re.fullmatch(r"[1-9]|10", values.get("timeout") or "10"):
                raise ValueError("超时须为 1 到 10 秒")
            json_object(values.get("condition"))
            render_json(json_object(values.get("body")), dict.fromkeys(MESSAGE_FIELDS, "示例"))
        for k, v in json_object(values.get("headers")).items():
            if (not re.fullmatch(r"[a-zA-Z0-9-]+", k) or k.lower() in {
                    "host", "content-length", "connection", "transfer-encoding", "upgrade", "te", "trailer"}
                    or k.lower().startswith(("proxy-", "x-mmg-"))
                    or not isinstance(v, str) or not v.isascii() or not v.isprintable()):
                raise ValueError("请求头包含非法字段")
    return ({k: v for k, v in values.items() if k not in secrets},
            {k: v for k, v in values.items() if k in secrets})


def build(kind, config, message, identity, timestamp=None):
    base = config.get("base_url") or REGISTRY[kind]["base"]
    seconds = timestamp if timestamp is not None else datetime.now(UTC).timestamp()
    req = Request(base, config, message, identity, seconds, headers=json_object(config.get("headers")))
    payload = BUILDERS[kind](req)
    path, method, headers, base = req.path, req.method, req.headers, req.base
    secret, ts = config.get("secret"), req.timestamp
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > 65536:
        raise ValueError("请求体过长")
    if kind == "webhook" and secret:
        raw = f"{ts}\n{identity}\n".encode() + data
        headers["X-MMG-Signature"] = "v1=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    headers["Content-Type"] = "application/json"
    url = base.rstrip("/") + path if path else base
    if method == "GET":
        url += ("&" if "?" in base else "?") + urlencode(payload)
        data = b""
    return {"url": url, "method": method, "headers": headers, "content": data}


ERRORS = {
    "auth": "平台拒绝身份或权限，请检查令牌、授权范围和来源 IP 白名单",
    "signature": "签名校验失败，请核对机器人密钥、服务器时间与签名方式",
    "keyword": "缺少机器人要求的关键词，请核对群安全设置",
    "rate_limit": "平台限流，请调低频率或延长合并窗口",
    "address": "目标地址未通过网络策略，请检查协议、DNS 与内网授权",
    "dns": "域名解析失败，请检查主机名和 DNS 设置",
    "tls": "TLS 证书校验失败，请检查证书链、主机名与受信 CA",
    "network": "连接失败，请核对目标端口、网络连通性和防火墙",
    "proxy": "代理连接失败，请检查代理地址、认证与系统出站设置",
    "timeout": "等待响应超时，无法确认是否已受理，重发前请核对收件端",
    "interrupted": "发送过程被中断，结果未知，重发前请核对收件端",
    "invalid_config": "无法读取或构造渠道配置，请检查参数与加密密钥，重新保存并测试",
    "response": "响应格式、大小或目标数异常，无法确认受理结果，请检查接口版本和反代",
    "provider": "平台拒绝请求，请按业务码核对收件对象、参数或消息长度",
    "http": "远端 HTTP 异常，请核对接口路径、请求方法和服务状态",
    "partial": "部分收件人被拒，请检查收件地址或订阅状态，重发可能造成重复",
    "redirect": "接口返回重定向，请直接配置最终 HTTPS 地址",
}


def failure(reason, **extra):
    return dict(status="unknown" if reason in {"interrupted", "timeout", "response"} else "failed",
                reason=reason, message=ERRORS[reason], **extra)


def parse(kind, status, obj, config=None):
    cfg = config or {}
    data = obj if isinstance(obj, dict) else {}
    code = data.get("code", data.get("errcode", data.get("StatusCode")))
    info = {"http_status": status}
    if type(code) is int and abs(code) < 10**10:
        info["provider_code"] = code
    else:
        code = None
    if status == 429 or code in (11232, 130101, 45009):
        params = data.get("parameters")
        retry = params.get("retry_after") if isinstance(params, dict) else None
        if type(retry) is int and 0 < retry <= 86400:
            info["retry_after"] = retry
        if kind not in {"custom", "webhook"}:
            info["retryable"] = True
            info.setdefault("retry_after", 600 if kind == "dingtalk" else 60)
        return failure("rate_limit", **info)
    if status in (401, 403):
        return failure("auth", **info)
    if not 200 <= status < 300:
        return failure("redirect" if 300 <= status < 400 else "http", **info)
    if kind == "webhook":
        ok = True
    elif kind == "custom":
        condition = json_object(cfg.get("condition"))
        ok = all(k in data and type(data[k]) is type(v) and data[k] == v for k, v in condition.items())
    elif not data:
        return failure("response", **info)
    elif kind == "telegram":
        ok = data.get("ok") is True
    elif kind in {"gotify", "resend", "ntfy"}:
        ok = bool(data.get("id"))
    elif kind == "serverchan" and cfg.get("key", "").startswith("scx-"):
        ok = bool(data.get("message_id") or data.get("pushid"))
    elif kind == "wxpusher" and code == 1000:
        items = data.get("data")
        if not isinstance(items, list) or not items or not all(isinstance(v, dict) for v in items):
            return failure("response", **info)
        if cfg.get("mode") == "SPT" and len(items) != len(split(cfg["token"])):
            return failure("response", **info)
        accepted = sum(v.get("code") == 1000 for v in items)
        info.update(accepted_count=accepted, rejected_count=len(items)-accepted)
        if 0 < accepted < len(items):
            return dict(status="partial", message=ERRORS["partial"], reason="partial", **info)
        ok = bool(accepted)
    else:
        ok = code == {"bark": 200, "pushplus": 200, "wxpusher": 1000}.get(kind, 0)
    if ok:
        return dict(status="accepted", **info)
    if kind == "dingtalk" and code == 310000:
        text = str(data.get("errmsg", "")).lower()
        reason = ("keyword" if "keyword" in text else "signature" if "sign" in text else "auth")
        return failure(reason, **info)
    reason = {19021: "signature", 19024: "keyword", 19022: "auth"}.get(code, "provider")
    return failure(reason, **info)
