"""Authorization code adapters. No remote token is stored or returned to the browser."""
import base64
import hashlib
import re
import time
from urllib.parse import quote_plus, urlencode

import jwt

from ..identity.token_secrets import decrypt_token_secret
from .platforms import options, public_url
from .transport import ExchangeError, request_json


def authorization_url(row, flow, state, verifier):
    cfg = options(row)
    params = {"redirect_uri": flow.redirect_uri, "response_type": "code", "state": state}
    if cfg.scopes:
        params["scope"] = cfg.scopes
    if row.preset_key == "wechat":
        params["appid"] = cfg.client_id
        return cfg.authorization_endpoint + "?" + urlencode(params) + "#wechat_redirect"
    params["client_id"] = cfg.client_id
    if cfg.use_pkce:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params.update(code_challenge=challenge, code_challenge_method="S256")
    if cfg.protocol == "oidc" and row.preset_key != "telegram":
        # Telegram's manual OIDC guide (and new-api's provider) send exactly
        # client_id/redirect_uri/response_type/scope/state/code_challenge;
        # extra bot_id/nonce parameters switch it into the widget-style flow
        # whose codes do not exchange the same way.
        params["nonce"] = flow.nonce
    return cfg.authorization_endpoint + ("&" if "?" in cfg.authorization_endpoint else "?") + urlencode(params)


async def discover(url):
    public_url(url)
    marker = "/.well-known/openid-configuration"
    source = url if "/.well-known/" in url else url.rstrip("/") + marker
    doc = await request_json(source)
    if not isinstance(doc, dict):
        raise ExchangeError
    result = {"discovery_url": source, "protocol": "oidc", "user_id_field": "sub"}
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint"):
        if key == "userinfo_endpoint" and not doc.get(key):
            continue
        public_url(doc.get(key))
        result[key] = doc[key]
    if source.endswith(marker) and result["issuer"].rstrip("/") != source.removesuffix(marker):
        raise ExchangeError
    methods = doc.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
    for method, name in (("client_secret_basic", "basic"), ("client_secret_post", "post"), ("none", "none")):
        if isinstance(methods, list) and method in methods:
            result["auth_style"] = name
            break
    else:
        raise ExchangeError
    supported = doc.get("scopes_supported", ["openid", "profile", "email"])
    result["scopes"] = " ".join(k for k in ("openid", "profile", "email") if k in supported)
    result["use_pkce"] = "S256" in doc.get("code_challenge_methods_supported", ["S256"])
    return result


async def claims(state, cfg, encoded, nonce, require_nonce=True):
    header = jwt.get_unverified_header(encoded)
    alg = header.get("alg")
    if alg not in ("RS256", "ES256", "ES256K", "EdDSA") or header.get("crit"):
        raise ExchangeError("id_token_alg_" + str(alg)[:16])
    if not hasattr(state, "login_keys"):
        state.login_keys = {}
    cache = state.login_keys
    stamp, keys = cache.get(cfg.jwks_uri, (-1e10, []))

    def matching(keys):
        return [key for key in keys if isinstance(key, dict) and key.get("use", "sig") == "sig"
                and key.get("alg", alg) == alg and ("kid" not in header or key.get("kid") == header["kid"])]

    age = time.monotonic() - stamp
    if age > 600 or (not matching(keys) and age > 30):
        jwks = await request_json(cfg.jwks_uri)
        if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
            raise ExchangeError("jwks_shape")
        keys = jwks["keys"]
        if len(cache) >= 64:
            del cache[next(iter(cache))]
        cache[cfg.jwks_uri] = time.monotonic(), keys
    candidates = matching(keys)
    if len(candidates) != 1 or candidates[0].get("kty") != {"RS256": "RSA", "ES256": "EC", "ES256K": "EC", "EdDSA": "OKP"}[alg]:
        raise ExchangeError(f"jwks_no_matching_key_{len(candidates)}")
    key = jwt.PyJWK.from_dict(candidates[0], algorithm=alg)
    required = ["iat", "exp", "aud", "iss", "sub"] + (["nonce"] if require_nonce else [])
    profile = jwt.decode(encoded, key.key, algorithms=[alg], audience=cfg.client_id, issuer=cfg.issuer,
                         options={"require": required}, leeway=30)
    aud = profile["aud"]
    if (profile.get("nonce", nonce) != nonce or profile["iss"] != cfg.issuer
            or ((isinstance(aud, list) and len(aud) > 1 or "azp" in profile) and profile.get("azp") != cfg.client_id)):
        raise ExchangeError("id_token_claims_mismatch")
    return profile


def extract(data, path):
    for key in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def safe_image(value):
    try:
        public_url(value)
        return value
    except ValueError:
        return ""


def matches(rule, data):
    current = extract(data, rule.field)
    expected = rule.value
    if rule.op == "contains":
        return isinstance(current, list) and any(type(x) is type(expected) and x == expected for x in current)
    if rule.op == "gte":
        return type(current) is int and type(expected) is int and current >= expected
    return type(current) is type(expected) and current == expected


def mapped(row, data):
    cfg = options(row)
    policy = cfg.access_policy
    check = all if policy.mode == "all" else any
    if policy.rules and not check(matches(rule, data) for rule in policy.rules):
        raise ExchangeError

    def field(path, size=128):
        value = extract(data, path)
        return str(value)[:size] if type(value) in (str, int) else ""

    raw = extract(data, cfg.user_id_field)
    if type(raw) not in (str, int) or not 1 <= len(str(raw)) <= 255 or not str(raw).strip():
        raise ExchangeError
    subject = str(raw)
    if not subject.isprintable() or subject.strip() != subject:
        raise ExchangeError
    avatar = field(cfg.avatar_field, 2048)
    if row.preset_key == "discord" and re.fullmatch(r"[\w-]+", avatar) and subject.isdecimal():
        avatar = f"https://cdn.discordapp.com/avatars/{subject}/{avatar}.png"
    if row.preset_key == "linuxdo" and (
        data.get("active") is not True or data.get("silenced") is not False
        or type(data.get("trust_level")) is not int or data["trust_level"] < cfg.min_trust_level
    ):
        raise ExchangeError
    verified = data.get("email_verified", data.get("verified"))
    return subject, {"username": field(cfg.username_field), "display_name": field(cfg.display_name_field),
                     "email": field(cfg.email_field, 254), "email_verified": verified if type(verified) is bool else None,
                     "avatar_url": safe_image(avatar)}


async def wechat(cfg, secret, code):
    token = await request_json(cfg.token_endpoint, wechat=True, params={
        "appid": cfg.client_id, "secret": secret, "code": code, "grant_type": "authorization_code",
    })
    if not token.get("openid") or not token.get("access_token") or token.get("errcode"):
        raise ExchangeError
    profile = await request_json(cfg.userinfo_endpoint, wechat=True, params={
        "access_token": token["access_token"], "openid": token["openid"], "lang": "zh_CN",
    })
    if profile.get("errcode") or profile.get("openid") != token["openid"]:
        raise ExchangeError
    return profile


async def exchange(state, row, flow, code):
    cfg = options(row)
    secret = None
    if cfg.auth_style != "none":
        secret = decrypt_token_secret(state.config, row.client_secret_encrypted)
        if not secret:
            raise ExchangeError
    if row.preset_key == "wechat":
        return mapped(row, await wechat(cfg, secret, code))
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": flow.redirect_uri}
    headers = {}
    if cfg.auth_style == "basic":
        if row.preset_key == "telegram":
            # Telegram documents base64(client_id:client_secret) verbatim and
            # also expects client_id in the form body (see its manual OIDC
            # guide and new-api's provider); url-encoding the credentials or
            # omitting the body field makes its token endpoint reject us.
            credentials = cfg.client_id + ":" + secret
            data["client_id"] = cfg.client_id
        else:
            credentials = quote_plus(cfg.client_id) + ":" + quote_plus(secret)
        headers["Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()
    else:
        data["client_id"] = cfg.client_id
        if cfg.auth_style == "post":
            data["client_secret"] = secret
    if cfg.use_pkce:
        data["code_verifier"] = decrypt_token_secret(state.config, flow.code_verifier_encrypted)
        if not data["code_verifier"]:
            raise ExchangeError
    token = await request_json(cfg.token_endpoint, data=data, headers=headers)
    if not isinstance(token, dict):
        raise ExchangeError("token_not_object")
    if token.get("error"):
        raise ExchangeError("token_error_" + str(token["error"])[:48])
    if str(token.get("token_type", "bearer")).lower() != "bearer":
        raise ExchangeError("token_type_" + str(token.get("token_type"))[:32])
    profile = {}
    if cfg.protocol == "oidc":
        if not isinstance(token.get("id_token"), str) or not token["id_token"]:
            raise ExchangeError("id_token_missing")
        # Telegram's redirect flow never echoes the nonce (it is absent from
        # its claims_supported); PKCE + state still bind the flow.
        profile = await claims(state, cfg, token["id_token"], flow.nonce,
                               require_nonce=row.preset_key != "telegram")
    if cfg.userinfo_endpoint:
        if not isinstance(token.get("access_token"), str) or not token["access_token"]:
            raise ExchangeError
        bearer = {"Authorization": "Bearer " + token["access_token"]}
        info = await request_json(cfg.userinfo_endpoint, headers=bearer)
        if not isinstance(info, dict) or (cfg.protocol == "oidc" and info.get("sub") != profile["sub"]):
            raise ExchangeError
        profile = profile | info
        if row.preset_key == "github":
            try:
                emails = await request_json("https://api.github.com/user/emails", headers=bearer)
            except ExchangeError:
                emails = []
            for entry in emails if isinstance(emails, list) else []:
                if isinstance(entry, dict) and entry.get("primary") is True and entry.get("verified") is True:
                    profile.update(email=entry.get("email"), email_verified=True)
                    break
    return mapped(row, profile)
