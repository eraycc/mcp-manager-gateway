"""Real DB, cookies, CSRF, settings and sessions. Only the remote provider is simulated."""
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

ADMIN = "/api/v1/oauth-identity-providers"
ME = "/api/v1/me/oauth-bindings"
ROOT = "/api/auth/oauth"
SETTINGS = "/api/v1/settings"
DASHBOARD = "/api/v1/dashboard"
BOOT = "/api/v1/bootstrap"
PENDING = ROOT + "/pending"
ORIGIN = "https://gateway.example.com"


async def configure(h):
    web = h.web
    h.app.state.config.public_url = ORIGIN
    web.base_url = "https://test"
    response = await web.get(ADMIN)
    assert response.status_code == 200
    rows = {p["slug"]: p for p in response.json()["items"]}
    assert set(rows) == {"github", "discord", "wechat", "telegram", "linuxdo", "oidc"}
    assert not (await web.get(BOOT)).json()["oauth_providers"]
    assert not any(p["enabled"] for p in rows.values())
    path = ADMIN + "/" + rows["discord"]["id"]
    config = {"client_id": "app", "client_secret": "sample-test-only", "enabled": True}
    assert (await web.patch(path, json=config, headers={"X-CSRF-Token": ""})).status_code == 403
    response = await web.patch(path, json=config)
    assert response.status_code == 200 and "sample-test-only" not in response.text
    assert response.json()["has_client_secret"]
    assert (await web.patch(path, json={"client_secret": ""})).json()["has_client_secret"]
    assert (await web.delete(path)).status_code == 409
    response = await web.patch(SETTINGS, json={"oauth_login_enabled": True, "registration_enabled": False,
                                               "oauth_registration_enabled": True})
    assert response.status_code == 200
    providers = (await web.get(BOOT)).json()["oauth_providers"]
    assert [p["slug"] for p in providers] == ["discord"]
    assert "client_id" not in providers[0] and "token_endpoint" not in providers[0]
    return rows["discord"]["id"]


async def start(web):
    response = await web.get(ROOT + "/discord/start")
    assert response.status_code == 302
    assert "Max-Age=1800" in response.headers["set-cookie"]
    params = parse_qs(urlsplit(response.headers["location"]).query)
    assert params["redirect_uri"] == [ORIGIN + ROOT + "/discord/callback"]
    assert params["code_challenge_method"] == ["S256"]
    return {"state": params["state"][0], "code": "sample"}


@pytest.fixture
def remote(monkeypatch):
    from mcp_manager.identity_providers import protocol

    async def respond(url, **kwargs):
        if url.endswith("/token"):
            assert kwargs["data"]["code_verifier"]
            return {"access_token": "test-only", "token_type": "bearer"}
        assert url.endswith("/users/@me")
        return {"id": "105", "username": "third", "global_name": "Third", "email": "test@example.org"}

    monkeypatch.setattr(protocol, "request_json", respond)


async def test_custom_configuration(db_app):
    web = db_app.web
    assert len((await web.get(BOOT)).json()["oauth_providers"]) == 0
    await configure(db_app)
    assert len((await web.get(BOOT)).json()["oauth_providers"]) == 1
    info = {"name": "Custom", "slug": "my-sso", "authorization_endpoint": "https://id.example.org/auth",
            "token_endpoint": "https://id.example.org/token", "userinfo_endpoint": "https://id.example.org/me",
            "client_id": "test", "auth_style": "none", "user_id_field": "data.user.id", "enabled": True}
    for patch in ({"slug": "pending"}, {"token_endpoint": "https://127.0.0.1/key"},
                  {"user_id_field": "eval()"}, {"use_pkce": False}):
        assert (await web.post(ADMIN, json=info | patch)).status_code == 422
    created = await web.post(ADMIN, json=info)
    assert created.status_code == 201
    assert len((await web.get(BOOT)).json()["oauth_providers"]) == 2
    assert (await web.get(DASHBOARD)).json()["bound_platform_count"] == 0
    path = ADMIN + "/" + created.json()["id"]
    assert (await web.patch(path, json={"slug": "rename"})).status_code == 422
    assert (await web.delete(path)).status_code == 200
    assert len((await web.get(BOOT)).json()["oauth_providers"]) == 1
    assert (await web.patch(SETTINGS, json={"oauth_login_enabled": False})).is_success
    assert len((await web.get(BOOT)).json()["oauth_providers"]) == 0


async def test_first_login_and_last_method_guard(db_app, remote):
    web = db_app.web
    await configure(db_app)
    await web.post("/api/v1/auth/logout")
    params = await start(web)
    callback = ROOT + "/discord/callback"
    result = await web.get(callback, params=params)
    assert result.headers["location"] == "/#/oauth-register"
    assert (await web.get(callback, params=params)).status_code == 400
    profile = (await web.get(PENDING)).json()
    assert profile["username"] == "third"
    body = {"username": "third", "email": profile["email"], "csrf": profile["csrf"]}
    assert (await web.post(PENDING, json=body | {"csrf": "wrong"})).status_code == 403
    assert (await web.post(PENDING, json=body)).status_code == 200
    me = (await web.get("/api/v1/me")).json()
    assert me["role"] == "user" and not me["has_password"]
    assert (await web.get(DASHBOARD)).json()["bound_platform_count"] == 1
    async with httpx.AsyncClient(transport=httpx.ASGITransport(db_app.app), base_url="https://test") as admin:
        account = {"username": "admin", "password": "password12345"}
        assert (await admin.post("/api/v1/auth/login", json=account)).is_success
        assert (await admin.get(DASHBOARD)).json()["bound_platform_count"] == 0
    assert (await web.get(ADMIN)).status_code == 403
    binding = (await web.get(ME)).json()["items"][0]
    assert binding["provider_user_id"] == "105"
    path = ME + "/" + binding["id"]
    web.headers["X-CSRF-Token"] = web.cookies["mcp_csrf"]
    assert (await web.request("DELETE", path, json={})).status_code == 409
    await web.post("/api/v1/auth/logout")
    assert (await web.post("/api/v1/auth/login", json={"username": "third", "password": ""})).status_code == 401
    result = await web.get(callback, params=await start(web))
    assert result.headers["location"] == "/#/dashboard"
    web.headers["X-CSRF-Token"] = web.cookies["mcp_csrf"]
    password = "test-password-123"
    assert (await web.patch("/api/v1/me", json={"password": password})).status_code == 200
    assert (await web.request("DELETE", path, json={"current_password": "wrong"})).status_code == 403
    assert (await web.request("DELETE", path, json={"current_password": password})).status_code == 200


async def test_binding_and_session_boundary(db_app, remote):
    web = db_app.web
    pid = await configure(db_app)
    path = ME + "/" + pid + "/start"
    assert (await web.post(path, json={})).status_code == 403
    response = await web.post(path, json={"current_password": "password12345"})
    params = {"state": parse_qs(urlsplit(response.json()["url"]).query)["state"][0], "code": "demo"}
    callback = ROOT + "/discord/callback"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(db_app.app), base_url="https://test") as other:
        await other.post("/api/v1/auth/login", json={"username": "admin", "password": "password12345"})
        assert (await other.get(callback, params=params)).status_code == 403
    assert (await web.get(callback, params=params)).headers["location"] == "/#/profile"
    row = (await web.get(ME)).json()["items"][0]
    assert row["provider_user_id"] == "105"
    assert (await web.get(ADMIN + "/" + pid)).json()["binding_count"] == 1
    assert (await web.get(DASHBOARD)).json()["bound_platform_count"] == 1
    for field in ("issuer", "authorization_endpoint", "userinfo_endpoint", "jwks_uri", "token_endpoint"):
        update = {field: "https://other.example.org/new"}
        if field == "token_endpoint":
            update["client_secret"] = "new-test-secret"
        assert (await web.patch(ADMIN + "/" + pid, json=update)).status_code == 409
    assert (await web.patch(ADMIN + "/" + pid, json={"scopes": "identify"})).status_code == 200
    await web.patch(SETTINGS, json={"oauth_registration_enabled": False})
    result = await web.get(callback, params=await start(web))
    assert result.headers["location"] == "/#/dashboard"
    web.headers["X-CSRF-Token"] = web.cookies["mcp_csrf"]
    user_id = (await web.get("/api/v1/me")).json()["id"]
    pending = await start(web)
    await web.patch(ADMIN + "/" + pid, json={"enabled": False})
    assert (await web.get(callback, params=pending)).status_code == 400
    assert (await web.get("/api/v1/me")).status_code == 200
    links = f"/api/v1/users/{user_id}/oauth-bindings"
    assert not (await web.get(links)).json()["items"][0]["active"]
    assert (await web.get(DASHBOARD)).json()["bound_platform_count"] == 1
    assert (await web.delete(links + "/" + row["id"])).status_code == 200
    assert not (await web.get(ME)).json()["items"]
    assert (await web.get(DASHBOARD)).json()["bound_platform_count"] == 0


async def test_browser_bound_state_and_pending_recheck(db_app, remote):
    web = db_app.web
    await configure(db_app)
    params = await start(web)
    callback = ROOT + "/discord/callback"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(db_app.app), base_url="https://test") as other:
        assert (await other.get(callback, params=params)).status_code == 400
    assert (await web.get(ROOT + "/github/callback", params=params)).status_code == 400
    assert (await web.get(callback, params=params)).status_code == 302
    info = (await web.get(PENDING)).json()
    await web.patch("/api/v1/me", json={"email": "Test@example.org"})
    data = {"username": "someone", "csrf": info["csrf"], "email": "test@example.org"}
    assert (await web.post(PENDING, json=data)).status_code == 409
    await web.patch(SETTINGS, json={"oauth_registration_enabled": False})
    assert (await web.post(PENDING, json=data | {"email": ""})).status_code == 403
    assert (await web.get("/api/v1/users")).json()["total"] == 1


async def test_third_party_login_resumes_mcp_consent(db_app, remote):
    web = db_app.web
    pid = await configure(db_app)
    start_link = await web.post(ME + "/" + pid + "/start", json={"current_password": "password12345"})
    token = parse_qs(urlsplit(start_link.json()["url"]).query)["state"][0]
    result = await web.get(ROOT + "/discord/callback", params={"state": token, "code": "demo"})
    assert result.status_code == 302
    await web.patch(SETTINGS, json={"mcp_oauth_enabled": True})
    client = (await web.post("/oauth/register", json={
        "client_name": "External tool", "redirect_uris": ["https://client.example.org/cb"],
        "token_endpoint_auth_method": "none",
    })).json()
    await web.post("/api/v1/auth/logout")
    response = await web.get("/oauth/authorize", params={
        "client_id": client["client_id"], "response_type": "code", "redirect_uri": client["redirect_uris"][0],
        "code_challenge_method": "S256", "code_challenge": "A" * 43,
    })
    consent = response.headers["location"]
    request_id = parse_qs(urlsplit(consent).fragment.split("?")[1])["request_id"][0]
    auth = await web.get(ROOT + "/discord/start", params={"request_id": request_id})
    state = parse_qs(urlsplit(auth.headers["location"]).query)["state"][0]
    callback = await web.get(ROOT + "/discord/callback", params={"state": state, "code": "mock"})
    assert callback.headers["location"] == consent
    preview = await web.get("/api/v1/oauth-consent", params={"request_id": request_id})
    assert preview.json()["username"] == "admin" and preview.json()["client_name"] == "External tool"


async def test_github_callback_with_iss_and_stale_stored_settings(db_app, monkeypatch):
    """GitHub sends RFC 9207 iss; preset issuer must come from the template.

    Regression: the GitHub template omitted issuer, and settings saved before
    the fix store the full config (including the empty issuer), so a
    template-only fix would stay shadowed on existing deployments.
    """
    from mcp_manager.identity_providers import protocol
    from mcp_manager.persistence.login_models import Provider

    async def respond(url, **kwargs):
        if url.endswith("/login/oauth/access_token"):
            assert kwargs["data"]["code_verifier"]
            return {"access_token": "test-only", "token_type": "bearer"}
        if url.endswith("/user/emails"):
            return [{"email": "octo@example.org", "primary": True, "verified": True}]
        assert url.endswith("/user")
        return {"id": 4242, "login": "octo", "name": "Octo", "avatar_url": "https://avatars.example.org/4242"}

    monkeypatch.setattr(protocol, "request_json", respond)
    web = db_app.web
    db_app.app.state.config.public_url = ORIGIN
    web.base_url = "https://test"
    rows = {p["slug"]: p for p in (await web.get(ADMIN)).json()["items"]}
    github_id = rows["github"]["id"]
    config = {"client_id": "app", "client_secret": "sample-test-only", "enabled": True}
    assert (await web.patch(ADMIN + "/" + github_id, json=config)).status_code == 200
    assert (await web.patch(SETTINGS, json={"oauth_login_enabled": True})).status_code == 200
    # Simulate settings persisted by a build whose GitHub template had no issuer.
    async with db_app.db.locked() as session:
        row = await session.get(Provider, github_id)
        row.settings = row.settings | {"issuer": ""}
    assert (await web.get(ADMIN + "/" + github_id)).json()["issuer"] == "https://github.com/login/oauth"

    async def bind_with_iss(iss):
        start = await web.post(ME + "/" + github_id + "/start", json={"current_password": "password12345"})
        assert start.status_code == 200, start.text
        state = parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
        return await web.get(ROOT + "/github/callback",
                             params={"state": state, "code": "sample", "iss": iss})

    result = await bind_with_iss("https://github.com/login/oauth")
    assert result.status_code == 302 and result.headers["location"] == "/#/profile"
    items = (await web.get(ME)).json()["items"]
    assert [(x["provider"]["slug"], x["provider_user_id"]) for x in items] == [("github", "4242")]
    # A foreign iss is still rejected; the fix must not skip the check.
    rejected = await bind_with_iss("https://evil.example.org")
    assert rejected.status_code == 400


async def test_preset_protocol_editable_and_resettable(db_app):
    web = db_app.web
    await configure(db_app)
    rows = {p["slug"]: p for p in (await web.get(ADMIN)).json()["items"]}
    github = rows["github"]
    assert github["preset_defaults"]["authorization_endpoint"] == github["authorization_endpoint"]
    assert github["customized"] == []
    path = ADMIN + "/" + github["id"]
    changed = await web.patch(path, json={
        "authorization_endpoint": "https://github.example.org/login/oauth/authorize",
        "scopes": "read:user"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["authorization_endpoint"].startswith("https://github.example.org/")
    assert set(changed.json()["customized"]) == {"authorization_endpoint", "scopes"}
    reset = await web.patch(path, json=github["preset_defaults"])
    assert reset.status_code == 200, reset.text
    assert reset.json()["authorization_endpoint"] == github["authorization_endpoint"]
    assert reset.json()["customized"] == []


async def test_provider_sort_order_applies_everywhere(db_app):
    web = db_app.web
    await configure(db_app)
    rows = {p["slug"]: p for p in (await web.get(ADMIN)).json()["items"]}
    for slug, order in (("telegram", 1), ("github", 1), ("discord", 5)):
        assert (await web.patch(ADMIN + "/" + rows[slug]["id"], json={
            "sort_order": order, "client_id": "app", "client_secret": "sample-test-only",
            "enabled": True})).status_code == 200
    items = (await web.get(ADMIN)).json()["items"]
    assert [p["slug"] for p in items[:3]] == ["github", "telegram", "discord"]
    providers = (await web.get(BOOT)).json()["oauth_providers"]
    assert [p["slug"] for p in providers] == ["github", "telegram", "discord"]


async def test_login_uses_configured_http_origin(db_app, remote):
    web = db_app.web
    cfg = db_app.app.state.config
    cfg.public_url = "http://192.168.1.8:8765/"
    origin = cfg.public_url.rstrip("/")
    listing = (await web.get(ADMIN)).json()
    assert listing["origin"] == origin
    discord = next(p for p in listing["items"] if p["slug"] == "discord")
    callback = ROOT + "/discord/callback"
    assert discord["callback_url"] == origin + callback
    path = ADMIN + "/" + discord["id"]
    config = {"client_id": "sample", "client_secret": "test-only", "enabled": True}
    assert (await web.patch(path, json=config)).status_code == 200
    assert (await web.patch(path, json={"userinfo_endpoint": "http://provider.example/me"})).status_code == 422
    assert (await web.patch(SETTINGS, json={"oauth_login_enabled": True, "oauth_registration_enabled": True,
                                            "mcp_oauth_allow_local": False})).status_code == 200
    await web.post("/api/v1/auth/logout")
    response = await web.get(ROOT + "/discord/start", headers={"X-Forwarded-Host": "other.example"})
    params = parse_qs(urlsplit(response.headers["location"]).query)
    assert params["redirect_uri"] == [origin + callback]
    assert "Secure" not in response.headers["set-cookie"]
    result = await web.get(callback, params={"state": params["state"][0], "code": "sample"})
    assert result.headers["location"] == "/#/oauth-register"


def test_callback_origin_syntax():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from mcp_manager.identity.oauth_common import issuer

    cfg = SimpleNamespace(public_url="")
    state = SimpleNamespace(config=cfg)
    for origin in ("http://127.0.0.1:8765", "http://[::1]:8765", "http://office", "http://mmg.internal",
                   "http://gateway.example.org", "https://gateway.example.org"):
        cfg.public_url = origin + "/"
        assert issuer(state) == origin
    for bad in ("ftp://host", "http://", "http://user@host", "http://example.org/path",
                "http://host:0", "http://host:", "http://host:65536", "http://host?next=", "http://host#",
                "http://host\\other", "http://*.example.org", "http://0.0.0.0", "http://bad host"):
        cfg.public_url = bad
        with pytest.raises(HTTPException):
            issuer(state)
