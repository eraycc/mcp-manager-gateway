"""Provider templates and the editable configuration contract."""
import re
from typing import Literal
from urllib.parse import parse_qsl

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from ..database import SystemSetting
from ..identity.oauth_common import LOOPBACK, checked_url, issuer
from ..persistence.login_models import Provider

ROOT = "/api/auth/oauth"
ADMIN = "/api/v1/oauth-identity-providers"
ME = "/api/v1/me/oauth-bindings"
RESERVED = {"callback", "start", "pending", "discovery", "login", "register", "admin", "me"}
TEMPLATES = {
    "github": {
        "authorization_endpoint": "https://github.com/login/oauth/authorize",
        "token_endpoint": "https://github.com/login/oauth/access_token",
        "userinfo_endpoint": "https://api.github.com/user", "scopes": "user:email",
        "auth_style": "post", "username_field": "login",
    },
    "linuxdo": {
        "authorization_endpoint": "https://connect.linux.do/oauth2/authorize",
        "token_endpoint": "https://connect.linux.do/oauth2/token",
        "userinfo_endpoint": "https://connect.linux.do/api/user",
    },
    "discord": {
        "authorization_endpoint": "https://discord.com/api/oauth2/authorize",
        "token_endpoint": "https://discord.com/api/oauth2/token",
        "userinfo_endpoint": "https://discord.com/api/v10/users/@me", "scopes": "identify email",
        "display_name_field": "global_name", "avatar_field": "avatar", "issuer": "https://discord.com",
    },
    "wechat": {
        "authorization_endpoint": "https://open.weixin.qq.com/connect/qrconnect",
        "token_endpoint": "https://api.weixin.qq.com/sns/oauth2/access_token",
        "userinfo_endpoint": "https://api.weixin.qq.com/sns/userinfo", "scopes": "snsapi_login",
        "use_pkce": False, "user_id_field": "openid", "username_field": "nickname",
        "display_name_field": "nickname", "avatar_field": "headimgurl",
    },
    "oidc": {
        "protocol": "oidc", "scopes": "openid profile email", "user_id_field": "sub",
        "username_field": "preferred_username", "avatar_field": "picture",
    },
}
TEMPLATES["telegram"] = TEMPLATES["oidc"] | {
    "issuer": "https://oauth.telegram.org", "scopes": "openid profile",
    "authorization_endpoint": "https://oauth.telegram.org/auth",
    "token_endpoint": "https://oauth.telegram.org/token",
    "jwks_uri": "https://oauth.telegram.org/.well-known/jwks.json",
    "discovery_url": "https://oauth.telegram.org/.well-known/openid-configuration",
}


class Rule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_max_length=256)
    field: str = Field(pattern=r"^[\w-]+(?:\.[\w-]+){0,9}$")
    op: Literal["eq", "contains", "gte"]
    value: str | int | bool


class Policy(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    mode: Literal["all", "any"] = "all"
    rules: list[Rule] = Field(default_factory=list, max_length=16)


class Options(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_max_length=2048)
    access_policy: Policy = Field(default_factory=Policy)
    description: str = Field("", max_length=256)
    homepage_url: str = ""
    icon_url: str = ""
    client_id: str = Field("", max_length=512)
    protocol: Literal["oauth2", "oidc"] = "oauth2"
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    userinfo_endpoint: str = ""
    discovery_url: str = ""
    issuer: str = ""
    jwks_uri: str = ""
    scopes: str = Field("", max_length=512)
    auth_style: Literal["basic", "post", "none"] = "basic"
    use_pkce: bool = True
    user_id_field: str = "id"
    username_field: str = "username"
    display_name_field: str = "name"
    avatar_field: str = "avatar_url"
    email_field: str = "email"
    min_trust_level: int = Field(0, ge=0, le=4)


IDENTITY = {"protocol", "client_id", "issuer", "authorization_endpoint", "token_endpoint", "userinfo_endpoint",
            "jwks_uri", "user_id_field"}
EDITABLE = {"client_id", "icon_url", "homepage_url", "description"}


def public_url(url):
    parsed = checked_url(url)
    if parsed.scheme != "https" or parsed.hostname in LOOPBACK:
        raise ValueError
    return parsed


def options(row):
    return Options(**(TEMPLATES.get(row.preset_key, {}) | row.settings))


def callback(state, slug):
    return issuer(state) + ROOT + "/" + slug + "/callback"


def visible(row):
    config = options(row)
    return {"id": row.id, "slug": row.slug, "name": row.name, "icon_url": config.icon_url,
            "sort_order": row.sort_order, "preset_key": row.preset_key}


def admin_view(state, row, count):
    try:
        url = callback(state, row.slug)
    except HTTPException:
        url = ""
    return visible(row) | options(row).model_dump() | {
        "enabled": row.enabled, "has_client_secret": bool(row.client_secret_encrypted),
        "binding_count": count, "callback_url": url, "revision": row.revision,
    }


def validate(row, changes, count):
    old = options(row)
    try:
        cfg = Options.model_validate(old.model_dump() | changes)
        for key, value in cfg.model_dump().items():
            if key.endswith("_field") and value and not re.fullmatch(r"[\w-]+(?:\.[\w-]+){0,9}", value):
                raise ValueError
            if value and (key.endswith(("_endpoint", "_url")) or key in {"issuer", "jwks_uri"}):
                parsed = public_url(value)
                if key == "issuer" and parsed.query:
                    raise ValueError
                if key.endswith("_endpoint") and any(k in {
                    "code", "state", "client_id", "redirect_uri", "response_type", "code_challenge",
                    "nonce", "scope", "client_secret", "access_token",
                } for k, _ in parse_qsl(parsed.query, keep_blank_values=True)):
                    raise ValueError
    except (ValueError, ValidationError):
        raise HTTPException(422, "请检查 HTTPS 地址、字段路径和平台参数") from None
    changed = {key for key in changes if getattr(old, key) != getattr(cfg, key)}
    if row.preset_key not in {"custom", "oidc"}:
        editable = EDITABLE | ({"min_trust_level"} if row.preset_key == "linuxdo" else set())
        if changed - editable:
            raise HTTPException(422, "预设协议不可修改，请新建自定义平台")
    if count and changed & IDENTITY:
        raise HTTPException(409, "已有绑定，修改身份来源请新建平台")
    if ((cfg.protocol == "oidc" and cfg.user_id_field != "sub")
            or (row.preset_key == "oidc" and cfg.protocol != "oidc")):
        raise HTTPException(422, "OIDC 必须以 sub 识别用户")
    if not cfg.user_id_field or (cfg.auth_style == "none" and not cfg.use_pkce):
        raise HTTPException(422, "须指定身份字段，公共客户端必须启用 PKCE")
    if row.enabled:
        if not (cfg.client_id.strip() and cfg.authorization_endpoint and cfg.token_endpoint):
            raise HTTPException(422, "请先填写 Client ID 和授权、令牌端点")
        if not row.client_secret_encrypted and cfg.auth_style != "none":
            raise HTTPException(422, "请先填写客户端密钥")
        if cfg.protocol == "oidc":
            if not (cfg.issuer and cfg.jwks_uri and "openid" in cfg.scopes.split()):
                raise HTTPException(422, "OIDC 需要 issuer、JWKS 和 openid 范围")
        elif not cfg.userinfo_endpoint:
            raise HTTPException(422, "请填写用户信息端点")
    return cfg.model_dump()


async def flag(session, key):
    row = await session.get(SystemSetting, key)
    return bool(row and row.value is True)


async def enabled(session):
    if not await flag(session, "oauth_login_enabled"):
        return []
    return (await session.scalars(select(Provider).where(Provider.enabled.is_(True))
                                  .order_by(Provider.sort_order, Provider.slug))).all()


async def bootstrap(db):
    async with db.session() as session:
        return [{k: v for k, v in visible(row).items() if k != "id"} for row in await enabled(session)]
