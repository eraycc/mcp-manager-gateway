"""Common channel encoders, value parsing and endpoint selection."""
import base64
import hmac
import json
import re

from .policy import interpolate


def split(value):
    return [v.strip() for v in value.split(",") if v.strip()]


def json_object(value):
    try:
        data = json.loads(value or "{}")
        if type(data) is not dict:
            raise TypeError
        return data
    except (ValueError, TypeError, RecursionError):
        raise ValueError("请求头、模板和成功条件须为 JSON 对象") from None


def serverchan(key):
    if re.fullmatch(r"SCT[\w-]+", key):
        return "https://sctapi.ftqq.com", "/" + key + ".send"
    if match := re.fullmatch(r"sctp(\d+)t[\w-]+", key):
        return f"https://{match[1]}.push.ft07.com", "/send/" + key + ".send"
    if match := re.fullmatch(r"scx-(\d+)-[a-zA-Z0-9]+", key):
        return f"https://{match[1]}.max.ft07.com", "/v1/send"
    raise ValueError("无法识别 SendKey 前缀或格式")


def bounded(text, size):
    data = text.encode()
    return text if len(data) <= size else data[:size-3].decode(errors="ignore") + "…"


MESSAGE_FIELDS = ("title", "content", "event_type", "timestamp", "severity")


def render_json(value, fields):
    if isinstance(value, dict):
        return {k: render_json(v, fields) for k, v in value.items()}
    if isinstance(value, list):
        return [render_json(v, fields) for v in value]
    return interpolate(value, fields) if isinstance(value, str) else value


def sign(key, data):
    return base64.b64encode(hmac.digest(key.encode(), data.encode(), "sha256")).decode()
