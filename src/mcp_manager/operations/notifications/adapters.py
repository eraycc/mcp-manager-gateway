"""HTTP payload adapters. Registration is explicit and free of network I/O."""
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode, urlsplit

from ...core.notification_mail import mail_html
from .formats import bounded, json_object, render_json, serverchan, sign, split


@dataclass
class Request:
    base: str
    config: dict
    message: dict
    identity: str
    seconds: float
    path: str = ""
    method: str = "POST"
    headers: dict = field(default_factory=dict)

    @property
    def title(self):
        return self.message["title"]

    @property
    def body(self):
        return self.message["content"]

    @property
    def text(self):
        return self.title + "\n" + self.body

    @property
    def timestamp(self):
        return str(int(self.seconds))

    def bearer(self):
        self.headers["Authorization"] = "Bearer " + self.config["token"]

    def robot(self):
        parsed = urlsplit(self.config["url"])
        self.path = parsed.path + ("?" + parsed.query if parsed.query else "")
        keyword = self.config.get("keyword")
        return (keyword + " " if keyword else "") + self.text


def feishu(req):
    payload = {"msg_type": "text", "content": {"text": bounded(req.robot(), 3000)}}
    if secret := req.config.get("secret"):
        payload.update(timestamp=req.timestamp, sign=sign(req.timestamp + "\n" + secret, ""))
    return payload


def wecom(req):
    return {"msgtype": "text", "text": {"content": bounded(req.robot(), 2048),
            "mentioned_list": split(req.config.get("mentions", ""))}}


def dingtalk(req):
    text = req.robot()
    if secret := req.config.get("secret"):
        stamp = str(int(req.seconds * 1000))
        req.path += ("&" if "?" in req.path else "?") + urlencode(
            {"timestamp": stamp, "sign": sign(secret, stamp + "\n" + secret)})
    return {"msgtype": "text", "text": {"content": bounded(text, 2048)},
            "at": {"isAtAll": req.config.get("at_all") == "是"}}


def bark(req):
    req.path = "/push"
    c = req.config
    return {"title": req.title, "body": req.body, "device_key": c["key"],
            "group": c.get("group", "MMG"), "level": c["level"]}


def pushplus(req):
    req.path = "/send"
    c = req.config
    return {"title": req.title, "content": req.body, "token": c["token"],
            **{k: c[k] for k in ("template", "channel", "topic", "option") if c.get(k)}}


def wxpusher(req):
    req.path = "/api/send/message"
    c = req.config
    payload = {"summary": req.title[:20], "content": req.text, "contentType": 1}
    if c["mode"] == "SPT":
        req.path += "/simple-push"
        payload["sptList"] = split(c["token"])
    else:
        payload.update(appToken=c["token"], uids=split(c.get("uids", "")),
                       topicIds=[int(t) for t in split(c.get("topics", ""))])
    return payload


def server_chan(req):
    default, req.path = serverchan(req.config["key"])
    req.base = req.base or default
    if req.path == "/v1/send":
        req.headers["Authorization"] = "Bearer " + req.config["key"]
    return {"title": req.title[:32], "desp": req.body}


def telegram(req):
    req.path = "/bot" + quote(req.config["token"], safe=":") + "/sendMessage"
    return {"chat_id": req.config["chat_id"], "text": req.text[:4096]}


def ntfy(req):
    req.path = "/"
    c = req.config
    if c.get("token"):
        req.bearer()
    return {"title": req.title, "message": bounded(req.body, 4096), "topic": c["topic"],
            "priority": int(c["priority"]), "tags": split(c.get("tags", ""))}


def gotify(req):
    req.path = "/message"
    req.headers["X-Gotify-Key"] = req.config["token"]
    return {"title": req.title, "message": req.body, "priority": int(req.config["priority"])}


def resend(req):
    req.path = "/emails"
    req.bearer()
    req.headers["Idempotency-Key"] = req.identity
    c = req.config
    payload = {"from": c["sender"], "to": split(c["recipients"]), "subject": req.title,
               "text": req.body, "html": mail_html(req.body)}
    if c.get("reply_to"):
        payload["reply_to"] = c["reply_to"]
    return payload


def webhook(req):
    req.base = req.config["url"]
    req.headers.update({"X-MMG-Timestamp": req.timestamp, "X-MMG-Delivery-ID": req.identity})
    return dict(req.message, source="MMG", delivery_id=req.identity)


def custom(req):
    c = req.config
    req.base, req.method = c["url"], c["method"]
    return render_json(json_object(c["body"]), req.message) if c.get("body") else req.message


BUILDERS = {
    "dingtalk": dingtalk,
    "wecom": wecom,
    "feishu": feishu,
    "bark": bark,
    "pushplus": pushplus,
    "wxpusher": wxpusher,
    "serverchan": server_chan,
    "telegram": telegram,
    "ntfy": ntfy,
    "gotify": gotify,
    "resend": resend,
    "webhook": webhook,
    "custom": custom,
}
