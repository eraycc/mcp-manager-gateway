"""Offline provider protocol fixtures. No accounts or service credentials."""
import json
from time import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from mcp_manager.identity_providers import protocol
from mcp_manager.identity_providers.platforms import options
from mcp_manager.identity_providers.transport import ExchangeError


def platform(name, **values):
    return SimpleNamespace(preset_key=name, settings={"client_id": "app", **values}, client_secret_encrypted="sealed")


def test_custom_mapping_and_linuxdo_rules():
    user = platform("custom", user_id_field="data.person.uid", username_field="data.person.name")
    subject, profile = protocol.mapped(user, {"data": {"person": {"uid": 120, "name": "test"}}})
    assert (subject, profile["username"]) == ("120", "test")
    ld = platform("linuxdo", min_trust_level=2)
    info = {"id": 6, "trust_level": 2, "active": True, "silenced": False}
    assert protocol.mapped(ld, info)[0] == "6"
    for change in ({"active": False}, {"trust_level": 1}, {"silenced": True}, {"id": None}):
        with pytest.raises(ExchangeError):
            protocol.mapped(ld, info | change)


async def test_telegram_oidc_and_rotation_cache(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    cfg = options(platform("telegram"))
    state = SimpleNamespace()
    calls = []

    async def jwks(url):
        calls.append(url)
        return {"keys": [key | {"kid": "test", "alg": "RS256"}]}

    monkeypatch.setattr(protocol, "request_json", jwks)
    current = int(time())
    claims = {"sub": "501", "iss": cfg.issuer, "aud": "app", "iat": current,
              "exp": current + 60, "nonce": "flow", "name": "Guest"}

    def encode(values):
        return jwt.encode(values, private, algorithm="RS256", headers={"kid": "test"})

    assert (await protocol.claims(state, cfg, encode(claims), "flow"))["sub"] == "501"
    for bad in ({"iss": "https://other.example.org"}, {"aud": "wrong"}, {"exp": current - 90}, {"nonce": "wrong"}):
        with pytest.raises((jwt.PyJWTError, ExchangeError)):
            await protocol.claims(state, cfg, encode(claims | bad), "flow")
    assert calls == [cfg.jwks_uri]


async def test_wechat_and_github(monkeypatch):
    flow = SimpleNamespace(redirect_uri="https://mmg.example.org/api/auth/oauth/wechat/callback",
                           nonce="flow", code_verifier_encrypted="test")
    row = platform("wechat")
    url = protocol.authorization_url(row, flow, "state", "")
    assert url.endswith("#wechat_redirect")
    query = parse_qs(urlsplit(url).query)
    assert query["appid"] == ["app"] and query["scope"] == ["snsapi_login"]
    assert "secret" not in query
    state = SimpleNamespace(config=None)
    monkeypatch.setattr(protocol, "decrypt_token_secret", lambda *args: "fixture")
    opened = "wechat-user"

    async def mock(url, **kwargs):
        if url.endswith("sns/oauth2/access_token"):
            assert kwargs["params"]["secret"] == "fixture"
            return {"openid": "wechat-user", "access_token": "mock"}
        if url.endswith("/sns/userinfo"):
            return {"openid": opened, "nickname": "visitor"}
        if url.endswith("/access_token"):
            return {"access_token": "mock"}
        if url.endswith("/user/emails"):
            return [{"primary": True, "verified": True, "email": "hello@example.org"}]
        return {"id": 42, "login": "visitor"}

    monkeypatch.setattr(protocol, "request_json", mock)
    assert (await protocol.exchange(state, row, flow, "demo"))[0] == opened
    opened = "wrong"
    with pytest.raises(ExchangeError):
        await protocol.exchange(state, row, flow, "demo")
    uid, profile = await protocol.exchange(state, platform("github"), flow, "demo")
    assert uid == "42" and profile["email_verified"] and profile["email"] == "hello@example.org"


def test_custom_access_policy_typed_conditions():
    rules = [{"field": "team.active", "op": "eq", "value": True},
             {"field": "groups", "op": "contains", "value": "editors"}]
    provider = platform("custom", access_policy={"mode": "all", "rules": rules})
    info = {"id": "account-1", "team": {"active": True}, "groups": ["editors"]}
    assert protocol.mapped(provider, info)[0] == "account-1"
    for change in ({"team": {}}, {"team": {"active": 1}}, {"groups": ["readers"]}):
        with pytest.raises(ExchangeError):
            protocol.mapped(provider, info | change)
    provider.settings["access_policy"]["mode"] = "any"
    assert protocol.mapped(provider, info | {"team": {}})[0] == "account-1"


async def test_discovery_mapping_and_issuer(monkeypatch):
    base = "https://login.example.org"
    document = {"issuer": base, "authorization_endpoint": base + "/authorize",
                "token_endpoint": base + "/token", "jwks_uri": base + "/keys",
                "token_endpoint_auth_methods_supported": ["client_secret_post"]}

    async def fetch(url):
        return document

    monkeypatch.setattr(protocol, "request_json", fetch)
    result = await protocol.discover(base)
    assert result["auth_style"] == "post" and result["user_id_field"] == "sub"
    document["issuer"] = "https://other.example.org"
    with pytest.raises(ExchangeError):
        await protocol.discover(base)
    with pytest.raises(ValueError):
        await protocol.discover("https://169.254.169.254/")


async def test_telegram_real_world_shape(monkeypatch):
    """Telegram's redirect flow never echoes nonce and wants bot_id.

    Measured live by Clark 2026-12-26: consent succeeds on Telegram, then
    the callback failed generic authentication. The id_token carries no
    nonce claim, and the authorization request must include bot_id for
    the token response to include an id_token at all.
    """
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    row = platform("telegram")
    flow = SimpleNamespace(redirect_uri="https://mmg.example.org/api/auth/oauth/telegram/callback",
                           nonce="flow", code_verifier_encrypted="test")
    query = parse_qs(urlsplit(protocol.authorization_url(row, flow, "state", "v" * 64)).query)
    assert query["client_id"] == ["app"]
    assert set(query) == {"client_id", "redirect_uri", "response_type", "scope", "state",
                          "code_challenge", "code_challenge_method"}
    current = int(time())
    id_token = jwt.encode({"sub": "501", "iss": "https://oauth.telegram.org", "aud": "app",
                           "iat": current, "exp": current + 30, "name": "Guest",
                           "preferred_username": "guest"},
                          private, algorithm="RS256", headers={"kid": "test"})

    async def mock(url, **kwargs):
        if url.endswith("/jwks.json"):
            return {"keys": [key | {"kid": "test", "alg": "RS256"}]}
        assert url.endswith("/token")
        # Telegram wants client_id in the form body as well as Basic auth
        # with verbatim (not url-encoded) credentials.
        assert kwargs["data"]["client_id"] == "app"
        import base64 as b64
        assert kwargs["headers"]["Authorization"] == "Basic " + b64.b64encode(b"app:fixture").decode()
        return {"access_token": "mock", "token_type": "bearer", "id_token": id_token}

    monkeypatch.setattr(protocol, "request_json", mock)
    monkeypatch.setattr(protocol, "decrypt_token_secret", lambda *args: "fixture")
    state = SimpleNamespace(config=None)
    subject, profile = await protocol.exchange(state, row, flow, "demo")
    assert subject == "501" and profile["username"] == "guest"


def test_bounded_compression_errors():
    import gzip
    import zlib

    from mcp_manager.identity_providers.transport import decode_body

    for encoding, encode in (("gzip", gzip.compress), ("deflate", zlib.compress)):
        assert decode_body(encode(b"{}"), encoding) == b"{}"
        for broken in (b"bad", encode(b"{}")[:-2], encode(b"x" * 262145)):
            with pytest.raises(ExchangeError):
                decode_body(broken, encoding)
