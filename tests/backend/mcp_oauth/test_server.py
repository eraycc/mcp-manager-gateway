"""Exercise inbound OAuth through the actual app and identity lock."""
import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import pytest

ISSUER = "https://gateway.example.com"
AS = "/.well-known/oauth-authorization-server"
PRM = "/.well-known/oauth-protected-resource/oauth/mcp"
SETTINGS = "/api/v1/settings"
CLIENTS = "/api/v1/oauth-mcp-clients"
REDIRECT = "https://client.example.org/callback?existing=1"
VERIFIER = "x" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
PUBLIC = {"client_name": "My app", "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none"}


async def switch(web, enabled=True, **extra):
    res = await web.patch(SETTINGS, json={"mcp_oauth_enabled": enabled, **extra})
    assert res.status_code == 200, res.text


@pytest.fixture
async def oauth(db_app):
    db_app.app.state.config.public_url = ISSUER
    db_app.web.base_url = "https://test"
    await switch(db_app.web)
    return db_app.web


async def test_discovery_and_gates(db_app):
    web = db_app.web
    web.base_url = "https://test"
    for endpoint in (AS, PRM):
        assert (await web.get(endpoint)).status_code == 404
    db_app.app.state.config.public_url = "http://gateway.example.com"
    assert (await web.patch(SETTINGS, json={"mcp_oauth_enabled": True})).status_code == 422
    db_app.app.state.config.public_url = ISSUER
    await switch(web)
    assert (await web.patch(SETTINGS, json={"mcp_oauth_access_token_ttl_seconds": True})).status_code == 422
    challenge = await web.post("/oauth/mcp")
    assert challenge.status_code == 401
    assert challenge.headers["www-authenticate"] == f'Bearer resource_metadata="{ISSUER}{PRM}", scope="mcp"'
    assert (await web.get(PRM)).json()["resource"] == ISSUER + "/oauth/mcp"
    # Anonymous access on /mcp coexists with OAuth on /oauth/mcp: enabling
    # anonymous access must not disable discovery or the OAuth challenge.
    assert (await web.patch(SETTINGS, json={"token_auth_enabled": False})).status_code == 200
    assert (await web.get(PRM)).status_code == 200
    anonymous = await web.post("/mcp")
    assert anonymous.status_code != 401
    assert "resource_metadata" not in anonymous.headers.get("www-authenticate", "")
    challenge = await web.post("/oauth/mcp")
    assert challenge.status_code == 401
    assert challenge.headers["www-authenticate"] == f'Bearer resource_metadata="{ISSUER}{PRM}", scope="mcp"'
    assert (await web.patch(SETTINGS, json={"token_auth_enabled": True})).status_code == 200
    # Host alone never establishes transport security.
    for method, path in (("GET", "/oauth/authorize"), ("POST", "/oauth/token"), ("POST", "/oauth/mcp")):
        reply = await web.request(method, ISSUER.replace("https:", "http:") + path,
                                  headers={"X-Forwarded-Proto": "https"})
        assert reply.status_code == 400
    foreign = await web.get("http://evil.example.com/oauth/authorize")
    assert foreign.status_code == 400 and foreign.json()["detail"] == "HTTPS required"
    meta = (await web.get(AS)).json()
    assert meta["issuer"] == ISSUER and meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["registration_endpoint"] == ISSUER + "/oauth/register"
    await switch(web, mcp_oauth_dcr_enabled=False, mcp_oauth_cimd_enabled=False)
    meta = (await web.get(AS)).json()
    assert "registration_endpoint" not in meta and not meta.get("client_id_metadata_document_supported")
    assert (await web.post("/oauth/register", json=PUBLIC)).status_code >= 400


async def authorize(web, client, **changes):
    return await web.get("/oauth/authorize", params={
        "client_id": client, "redirect_uri": REDIRECT, "response_type": "code",
        "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "+/a=?",
        **changes,
    })


async def bind(web, client, token_id, **changes):
    auth = await authorize(web, client, **changes)
    assert auth.status_code == 302
    rid = parse_qs(urlsplit(auth.headers["location"]).fragment.split("?")[1])["request_id"][0]
    consent = {"request_id": rid, "api_token_id": token_id, "decision": "approve"}
    path = "/oauth/authorize/consent"
    assert (await web.post(path, json=consent, headers={"X-CSRF-Token": ""})).status_code == 403
    reply = await web.post(path, json=consent)
    assert reply.status_code == 302
    query = parse_qs(urlsplit(reply.headers["location"]).query)
    assert query["state"] == ["+/a=?"] and query["iss"] == [ISSUER] and query["existing"] == ["1"]
    assert (await web.post(path, json=consent)).status_code == 400
    return {"grant_type": "authorization_code", "code": query["code"][0], "client_id": client,
            "redirect_uri": REDIRECT, "code_verifier": VERIFIER}


async def probe(web, pair):
    return (await web.post("/oauth/mcp", headers={"Authorization": "Bearer " + pair["access_token"]})).status_code


async def test_dcr_pkce_rotation_and_replay(oauth):
    web = oauth
    response = await web.post("/oauth/register", json=PUBLIC)
    assert response.status_code == 201
    client = response.json()["client_id"]
    assert (await authorize(web, client, redirect_uri=REDIRECT + "2")).status_code == 400
    plain = await authorize(web, client, code_challenge_method="plain")
    assert plain.status_code == 302 and "error=invalid_request" in plain.headers["location"]
    token = (await web.post("/api/v1/tokens", json={"name": "local"})).json()
    data = await bind(web, client, token["id"])
    path = "/oauth/token"
    for patch in ({"code_verifier": "a" * 64}, {"resource": ISSUER}, {"redirect_uri": REDIRECT + "2"}):
        assert (await web.post(path, data=data | patch)).status_code == 400
    pair = (await web.post(path, data=data)).json()
    assert pair["access_token"].startswith("mmgo_") and pair["refresh_token"].startswith("mmgr_")
    assert await probe(web, pair) != 401
    # Credentials are bound to their endpoint: OAuth tokens do not work on
    # the token/anonymous endpoint and static tokens do not work on OAuth.
    oauth_on_mcp = await web.post("/mcp", headers={"Authorization": "Bearer " + pair["access_token"]})
    assert oauth_on_mcp.status_code == 401
    assert "resource_metadata" not in oauth_on_mcp.headers.get("www-authenticate", "")
    static_on_oauth = await web.post("/oauth/mcp", headers={"Authorization": "Bearer " + token["token"]})
    assert static_on_oauth.status_code == 401
    legacy = await authorize(web, client, resource=ISSUER + "/mcp")
    assert legacy.status_code == 302 and "error=invalid_target" in legacy.headers["location"]
    await switch(web, mcp_oauth_dcr_enabled=False)
    refresh = {"client_id": client, "grant_type": "refresh_token", "refresh_token": pair["refresh_token"]}
    rotated = (await web.post(path, data=refresh)).json()
    assert rotated["refresh_token"] != pair["refresh_token"]
    assert (await web.post(path, data=refresh)).json()["error"] == "invalid_grant"
    assert await probe(web, rotated) == 401


async def test_precise_disconnect_and_disable(oauth, db_app):
    web = oauth
    token = (await web.post("/api/v1/tokens", json={"name": "local"})).json()
    client = (await web.post(CLIENTS, json=PUBLIC)).json()["client_id"]
    path = f"/api/v1/tokens/{token['id']}/oauth-grants"
    runtime = db_app.app.state.runtime
    direct = await web.post("/gateway/v1/leases", headers={"Authorization": "Bearer " + token["token"]})
    direct_id = direct.json()["id"]
    for action in ("unbind", "rotate", "disable"):
        data = await bind(web, client, token["id"])
        pair = (await web.post("/oauth/token", data=data)).json()
        headers = {"Authorization": "Bearer " + pair["access_token"]}
        lease = (await web.post("/gateway/v1/leases", headers=headers)).json()["id"]
        grant = (await web.get(path)).json()["items"][0]
        assert lease in runtime.leases
        leases = (await web.get("/api/v1/leases", params={"q": "My app"})).json()["items"]
        assert [(x["id"], x["grant_id"], x["token_id"]) for x in leases] == [(lease, grant["id"], token["id"])]
        if action == "unbind":
            assert (await web.delete(path + "/" + grant["id"])).status_code == 200
            assert direct_id in runtime.leases
        elif action == "rotate":
            assert (await web.post(f"/api/v1/tokens/{token['id']}/rotate")).status_code == 200
            assert direct_id not in runtime.leases
        else:
            await switch(web, False)
            await switch(web)
        assert lease not in runtime.leases
        assert await probe(web, pair) == 401
        assert not (await web.get(path)).json()["items"]


async def test_confidential_and_code_replay(oauth):
    web = oauth
    token = (await web.post("/api/v1/tokens", json={"name": "private"})).json()
    for method in ("client_secret_post", "client_secret_basic"):
        row = (await web.post(CLIENTS, json=PUBLIC | {"token_endpoint_auth_method": method})).json()
        secret = row["client_secret"]
        assert secret not in (await web.get(CLIENTS)).text
        client = row["client_id"]
        data = await bind(web, client, token["id"])
        assert (await web.post("/oauth/token", data=data)).json()["error"] == "invalid_client"
        options = {}
        if method == "client_secret_basic":
            options["auth"] = client, secret
        else:
            data["client_secret"] = secret
        pair = (await web.post("/oauth/token", data=data, **options)).json()
        assert await probe(web, pair) != 401
        assert (await web.post("/oauth/token", data=data, **options)).json()["error"] == "invalid_grant"
        assert await probe(web, pair) == 401


async def test_cimd_metadata_and_redirects(monkeypatch):
    from types import SimpleNamespace

    from mcp_manager.mcp_oauth import clients

    url = "https://app.example.org/descriptor.json"
    state = SimpleNamespace()
    seen = []

    async def fetch(uri):
        seen.append(uri)
        return PUBLIC | {"client_id": url, "token_endpoint_auth_method": "private_key_jwt",
                         "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"]}, 300

    monkeypatch.setattr(clients, "fetch_document", fetch)
    for invalid in ("https://127.0.0.1/app", url + "?bad", url + "#bad", "http://app.example.org/a"):
        with pytest.raises(clients.Invalid):
            await clients.cimd(state, invalid)
    for _ in range(2):
        assert (await clients.cimd(state, url))["token_endpoint_auth_method"] == "none"
    assert seen == [url]
    # Real-world documents (ChatGPT) advertise extra grant types MMG does not
    # implement; they must be filtered, not reject the whole client.
    chatgpt = {"client_id": "https://chatgpt.com/oauth/client.json", "client_name": "ChatGPT",
               "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
               "token_endpoint_auth_method": "private_key_jwt",
               "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
               "grant_types": ["authorization_code", "refresh_token",
                               "urn:ietf:params:oauth:grant-type:jwt-bearer"],
               "response_types": ["code"]}

    async def fetch_chatgpt(uri):
        return chatgpt, 300

    monkeypatch.setattr(clients, "fetch_document", fetch_chatgpt)
    fields = await clients.cimd(SimpleNamespace(), chatgpt["client_id"])
    assert fields["grant_types"] == ["authorization_code", "refresh_token"]
    assert fields["token_endpoint_auth_method"] == "none"
    with pytest.raises(clients.Invalid):
        clients.validate(PUBLIC | {"grant_types": ["urn:ietf:params:oauth:grant-type:jwt-bearer"]})
    assert clients.matches("http://127.0.0.1:54321/cb", ["http://127.0.0.1/cb"])
    assert not clients.matches("http://127.0.0.1:54321/cbx", ["http://127.0.0.1/cb"])
    for invalid in ("http://client.example.org/cb", REDIRECT + "#fragment", "https://name@client.example.org/"):
        with pytest.raises(clients.Invalid):
            clients.validate(PUBLIC | {"redirect_uris": [invalid]})


async def test_manage_grants_without_cross_user_binding(oauth):
    web = oauth
    owner = (await web.post("/api/v1/auth/register", json={
        "username": "other", "password": "other-password-123",
    })).json()
    other_token = (await web.post("/api/v1/tokens", json={"name": "other token", "user_id": owner["id"]})).json()
    mine = (await web.post("/api/v1/tokens", json={"name": "own token"})).json()
    row = (await web.post(CLIENTS, json=PUBLIC)).json()
    client = row["client_id"]
    auth = await authorize(web, client)
    rid = parse_qs(urlsplit(auth.headers["location"]).fragment.split("?")[1])["request_id"][0]
    consent = {"request_id": rid, "decision": "approve", "api_token_id": other_token["id"]}
    assert (await web.post("/oauth/authorize/consent", json=consent)).status_code == 403
    denied = await web.post("/oauth/authorize/consent", json=consent | {"decision": "deny"})
    assert "error=access_denied" in denied.headers["location"] and "iss=" in denied.headers["location"]
    path = "/api/v1/oauth-mcp-grants"
    for action in ("client", "token", "delete"):
        data = await bind(web, client, mine["id"])
        pair = (await web.post("/oauth/token", data=data)).json()
        active = (await web.get(path, params={"q": "own token", "status": "active"})).json()
        assert active["total"] == 1
        item = active["items"][0]
        assert item["username"] == "admin" and item["api_token_id"] == mine["id"]
        assert item["client_id"] == client and item["token_name"] == mine["name"]
        assert "token_secret" not in item and "token_hash" not in item
        assert (await web.get(CLIENTS, params={"q": "My app"})).json()["items"][0]["active_grants"] == 1
        token_path = "/api/v1/tokens/" + mine["id"]
        assert (await web.delete(f"/api/v1/tokens/{other_token['id']}/oauth-grants/{item['id']}")).status_code == 404
        if action == "delete":
            assert (await web.delete(token_path)).status_code == 200
        else:
            target = CLIENTS + "/" + row["id"] if action == "client" else token_path
            for disabled in (True, False):
                assert (await web.patch(target, json={"disabled": disabled})).status_code == 200
        assert await probe(web, pair) == 401
    await web.post("/api/v1/auth/logout")
    await web.post("/api/v1/auth/login", json={"username": "other", "password": "other-password-123"})
    assert (await web.get(path)).status_code == 403
    assert (await web.get(CLIENTS)).status_code == 403


async def test_document_client_end_to_end_and_registration_policy(oauth, monkeypatch):
    from mcp_manager.mcp_oauth import clients

    web = oauth
    url = "https://client.example.org/cimd.json"

    async def fetch(uri):
        assert uri == url
        return PUBLIC | {"client_id": url}, 0

    monkeypatch.setattr(clients, "fetch_document", fetch)
    await switch(web, mcp_oauth_dcr_allowed_redirect_hosts=["other.example.org"])
    assert (await web.post("/oauth/register", json=PUBLIC)).json()["error"] == "invalid_redirect_uri"
    for bad in ({"resource": ISSUER + "/other"}, {"scope": "mcp admin"}, {"response_type": "token"}):
        response = await authorize(web, url, **bad)
        assert response.status_code == 302 and "error=" in response.headers["location"]
    token = (await web.post("/api/v1/tokens", json={"name": "Document user"})).json()
    data = await bind(web, url, token["id"])
    pair = (await web.post("/oauth/token", data=data)).json()
    assert await probe(web, pair) != 401
    assert not (await web.get(CLIENTS)).json()["items"]
    grants = (await web.get("/api/v1/oauth-mcp-grants?kind=cimd")).json()
    assert grants["items"][0]["client_host"] == "client.example.org"
    await switch(web, mcp_oauth_cimd_enabled=False)
    assert (await authorize(web, url)).status_code == 404
    assert await probe(web, pair) != 401
    await web.post("/oauth/revoke", data={"client_id": url, "token": pair["refresh_token"]})
    assert await probe(web, pair) == 401


async def test_cimd_fetch_is_bounded_and_never_follows_redirects(monkeypatch):
    import httpx

    from mcp_manager.mcp_oauth import clients

    url = "https://client.example.org/app.json"
    requests = []

    class Payload(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * 5121

    async def mock(request):
        requests.append(request)
        assert request.extensions["oauth_public_only"] and request.extensions["cimd"]
        if len(requests) == 1:
            return httpx.Response(302, headers={"location": url + "/other"})
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=Payload())

    monkeypatch.setattr(clients, "OAuthHTTPTransport", lambda: httpx.MockTransport(mock))
    for _ in range(2):
        with pytest.raises(clients.Invalid):
            await clients.fetch_document(url)
    assert len(requests) == 2


async def test_opaque_credentials_and_expiration(oauth, db_app):
    from datetime import timedelta

    from sqlalchemy import select

    from mcp_manager.database import now
    from mcp_manager.persistence.mcp_oauth import Code, Token

    web = oauth
    token = (await web.post("/api/v1/tokens", json={"name": "limited"})).json()
    client = (await web.post("/oauth/register", json=PUBLIC)).json()["client_id"]
    data = await bind(web, client, token["id"])
    async with db_app.db.locked() as session:
        grant_code = await session.scalar(select(Code))
        assert grant_code.code_hash == hashlib.sha256(data["code"].encode()).hexdigest()
        grant_code.expires_at = now() - timedelta(seconds=1)
    assert (await web.post("/oauth/token", data=data)).json()["error"] == "invalid_grant"
    data = await bind(web, client, token["id"])
    pair = (await web.post("/oauth/token", data=data)).json()
    async with db_app.db.locked() as session:
        rows = (await session.scalars(select(Token))).all()
        assert len(rows) == 2
        for row in rows:
            assert row.token_hash == hashlib.sha256(pair[row.kind + "_token"].encode()).hexdigest()
            row.expires_at = now() - timedelta(seconds=1)
    assert await probe(web, pair) == 401
    refresh = {"grant_type": "refresh_token", "refresh_token": pair["refresh_token"], "client_id": client}
    assert (await web.post("/oauth/token", data=refresh)).json()["error"] == "invalid_grant"


async def test_managed_pinned_cimd_documents(oauth, monkeypatch):
    """Admins manage pinned CIMD documents by exact client_id URL.

    Pinning is per client_id, never per domain: the URL is the client
    identity, so a domain-level pin would trust arbitrary paths under it.
    """
    from mcp_manager.mcp_oauth import clients

    web = oauth
    url = "https://chatgpt.com/oauth/client.json"
    document = {"client_id": url, "client_name": "ChatGPT",
                "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
                "token_endpoint_auth_method": "private_key_jwt",
                "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
                "grant_types": ["authorization_code", "refresh_token",
                                "urn:ietf:params:oauth:grant-type:jwt-bearer"],
                "response_types": ["code"]}
    path = "/api/v1/oauth-mcp-cimd-pinned"
    assert (await web.get(path)).json()["items"] == []
    invalid = await web.post(path, json={"document": document | {"redirect_uris": ["http://evil.example/cb"]}})
    assert invalid.status_code == 400
    created = await web.post(path, json={"document": document})
    assert created.status_code == 200, created.text
    items = (await web.get(path)).json()["items"]
    assert [(x["client_id"], x["client_name"], x["source"]) for x in items] == [(url, "ChatGPT", "managed")]

    async def unreachable(uri):
        raise AssertionError("managed pinned document must not fetch")

    monkeypatch.setattr(clients, "fetch_document", unreachable)
    auth = await web.get("/oauth/authorize", params={
        "client_id": url, "redirect_uri": document["redirect_uris"][0], "response_type": "code",
        "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": ISSUER + "/oauth/mcp",
    })
    assert auth.status_code == 302 and "oauth-consent" in auth.headers["location"]
    assert (await web.delete(path, params={"client_id": url})).status_code == 200
    assert (await web.get(path)).json()["items"] == []
    assert (await web.delete(path, params={"client_id": url})).status_code == 404


async def test_token_lifetimes_unbounded_and_permanent(oauth):
    web = oauth
    # 0 means the token never expires; otherwise only a floor applies.
    await switch(web, mcp_oauth_access_token_ttl_seconds=0, mcp_oauth_refresh_token_ttl_seconds=0)
    await switch(web, mcp_oauth_access_token_ttl_seconds=315360000,
                 mcp_oauth_refresh_token_ttl_seconds=3153600000)
    for patch in ({"mcp_oauth_access_token_ttl_seconds": 30},
                  {"mcp_oauth_access_token_ttl_seconds": -1},
                  {"mcp_oauth_refresh_token_ttl_seconds": 1800}):
        assert (await web.patch(SETTINGS, json=patch)).status_code == 422
    await switch(web, mcp_oauth_access_token_ttl_seconds=0, mcp_oauth_refresh_token_ttl_seconds=0)
    token = (await web.post("/api/v1/tokens", json={"name": "forever"})).json()
    client = (await web.post(CLIENTS, json=PUBLIC)).json()["client_id"]
    data = await bind(web, client, token["id"])
    pair = (await web.post("/oauth/token", data=data)).json()
    assert pair["expires_in"] >= 31536000
    assert await probe(web, pair) != 401
    rotated = (await web.post("/oauth/token", data={
        "client_id": client, "grant_type": "refresh_token",
        "refresh_token": pair["refresh_token"]})).json()
    assert await probe(web, rotated) != 401


async def test_pinned_documents_unlimited(oauth):
    web = oauth
    documents = {f"https://client{i}.example.org/cimd.json": {"client_id": f"https://client{i}.example.org/cimd.json"}
                 for i in range(25)}
    assert (await web.patch(SETTINGS, json={"mcp_oauth_cimd_pinned": documents})).status_code == 200


async def test_client_list_shows_bindings_and_user_filter(oauth):
    web = oauth
    token = (await web.post("/api/v1/tokens", json={"name": "chatgpt-token"})).json()
    client = (await web.post(CLIENTS, json=PUBLIC)).json()["client_id"]
    data = await bind(web, client, token["id"])
    await web.post("/oauth/token", data=data)
    listed = (await web.get(CLIENTS)).json()
    assert listed["users"] == ["admin"]
    item = listed["items"][0]
    assert item["bindings"] == [{"username": "admin", "token_name": "chatgpt-token", "active_grants": 1}]
    for params in ({"user": "admin"}, {"q": "admin"}, {"q": "chatgpt-token"}, {"q": "My app"}):
        assert (await web.get(CLIENTS, params=params)).json()["total"] == 1, params
    assert (await web.get(CLIENTS, params={"user": "nobody"})).json()["total"] == 0


async def test_dashboard_counts_distinct_own_oauth_clients(oauth, db_app):
    import httpx

    web = oauth
    path = "/api/v1/dashboard"
    assert (await web.get(path)).json()["oauth_client_count"] == 0
    client = (await web.post(CLIENTS, json=PUBLIC)).json()["client_id"]
    for name in ("first", "second"):
        token = (await web.post("/api/v1/tokens", json={"name": name})).json()
        data = await bind(web, client, token["id"])
        assert (await web.post("/oauth/token", data=data)).status_code == 200
    assert (await web.get(path)).json()["oauth_client_count"] == 1
    second = (await web.post(CLIENTS, json=PUBLIC | {"client_name": "Second"})).json()["client_id"]
    data = await bind(web, second, token["id"])
    assert (await web.post("/oauth/token", data=data)).status_code == 200
    assert (await web.get(path)).json()["oauth_client_count"] == 2
    assert (await web.patch("/api/v1/tokens/" + token["id"], json={"disabled": True})).status_code == 200
    assert (await web.get(path)).json()["oauth_client_count"] == 1

    account = {"username": "viewer", "password": "viewer-test-only"}
    assert (await web.post("/api/v1/auth/register", json=account)).is_success
    async with httpx.AsyncClient(transport=httpx.ASGITransport(db_app.app), base_url="https://test") as viewer:
        assert (await viewer.post("/api/v1/auth/login", json=account)).is_success
        assert (await viewer.get(path)).json()["oauth_client_count"] == 0
        viewer.headers["X-CSRF-Token"] = viewer.cookies["mcp_csrf"]
        own = (await viewer.post("/api/v1/tokens", json={"name": "personal"})).json()
        data = await bind(viewer, second, own["id"])
        assert (await viewer.post("/oauth/token", data=data)).status_code == 200
        assert (await viewer.get(path)).json()["oauth_client_count"] == 1
        assert (await web.get(path)).json()["oauth_client_count"] == 1


async def test_grant_record_deletion(oauth):
    """Deleting a grant record unbinds it but keeps the registered client."""
    web = oauth
    token = (await web.post("/api/v1/tokens", json={"name": "records"})).json()
    client = (await web.post(CLIENTS, json=PUBLIC)).json()
    data = await bind(web, client["client_id"], token["id"])
    pair = (await web.post("/oauth/token", data=data)).json()
    grants = (await web.get("/api/v1/oauth-mcp-grants")).json()["items"]
    assert len(grants) == 1
    assert (await web.delete("/api/v1/oauth-mcp-grants/" + grants[0]["id"])).status_code == 200
    assert (await web.get("/api/v1/oauth-mcp-grants", params={"status": ""})).json()["total"] == 0
    assert await probe(web, pair) == 401
    assert (await web.get(CLIENTS)).json()["total"] == 1
    assert (await web.delete("/api/v1/oauth-mcp-grants/" + grants[0]["id"])).status_code == 404


async def test_deleted_dcr_client_reregisters_on_reconnect(oauth):
    """ChatGPT caches its DCR client_id and never re-registers on its own.

    Deleting a DCR client revokes its grants but keeps a tombstone, so the
    next authorize with the cached id restores the registration and asks
    for consent again instead of failing invalid_client forever.
    Preregistered clients stay truly deleted.
    """
    web = oauth
    token = (await web.post("/api/v1/tokens", json={"name": "reconnect"})).json()
    registered = (await web.post("/oauth/register", json=PUBLIC)).json()
    data = await bind(web, registered["client_id"], token["id"])
    pair = (await web.post("/oauth/token", data=data)).json()
    row = (await web.get(CLIENTS)).json()["items"][0]
    assert (await web.delete(CLIENTS + "/" + row["id"])).status_code == 200
    assert (await web.get(CLIENTS)).json()["total"] == 0
    assert await probe(web, pair) == 401
    auth = await authorize(web, registered["client_id"])
    assert auth.status_code == 302 and "oauth-consent" in auth.headers["location"]
    items = (await web.get(CLIENTS)).json()["items"]
    assert [(x["client_id"], x["kind"], x["active_grants"]) for x in items] == [
        (registered["client_id"], "dcr", 0)]
    preregistered = (await web.post(CLIENTS, json=PUBLIC)).json()
    assert (await web.delete(CLIENTS + "/" + preregistered["id"])).status_code == 200
    assert (await web.delete(CLIENTS + "/" + preregistered["id"])).status_code == 404
    auth = await authorize(web, preregistered["client_id"])
    assert auth.status_code == 400 and auth.json()["error"] == "invalid_client"


async def test_unknown_dcr_client_id_reregisters(oauth):
    """Clients deleted before tombstones existed still reconnect via DCR.

    While DCR is open anyone may register the same redirect URI anyway, so
    an unknown mmgc_ id re-registers under the same rules (redirect host
    allowlist included) and still needs fresh consent.
    """
    web = oauth
    unknown = "mmgc_" + "A" * 43
    auth = await authorize(web, unknown)
    assert auth.status_code == 302 and "oauth-consent" in auth.headers["location"]
    items = (await web.get(CLIENTS)).json()["items"]
    assert [(x["client_id"], x["kind"]) for x in items] == [(unknown, "dcr")]
    await switch(web, mcp_oauth_dcr_allowed_redirect_hosts=["other.example.org"])
    other = "mmgc_" + "B" * 43
    auth = await authorize(web, other)
    assert auth.status_code == 400 and auth.json()["error"] == "invalid_client"
    await switch(web, mcp_oauth_dcr_enabled=False, mcp_oauth_dcr_allowed_redirect_hosts=[])
    third = "mmgc_" + "C" * 43
    auth = await authorize(web, third)
    assert auth.status_code == 400 and auth.json()["error"] == "invalid_client"


async def test_require_offline_access_toggle(oauth):
    web = oauth
    client = (await web.post("/oauth/register", json=PUBLIC)).json()["client_id"]
    token = (await web.post("/api/v1/tokens", json={"name": "offline"})).json()
    # Compatible default: refresh token issued without offline_access scope.
    pair = (await web.post("/oauth/token", data=await bind(web, client, token["id"], scope="mcp"))).json()
    assert pair["refresh_token"].startswith("mmgr_")
    await switch(web, mcp_oauth_require_offline_access=True)
    old = {"client_id": client, "grant_type": "refresh_token", "refresh_token": pair["refresh_token"]}
    assert (await web.post("/oauth/token", data=old)).json() == {"error": "invalid_grant"}
    auth = await authorize(web, client, scope="mcp")
    rid = parse_qs(urlsplit(auth.headers["location"]).fragment.split("?")[1])["request_id"][0]
    preview = (await web.get("/api/v1/oauth-consent", params={"request_id": rid})).json()
    assert preview["allow_refresh"] is False
    # Strict: no offline_access, no refresh token.
    pair = (await web.post("/oauth/token", data=await bind(web, client, token["id"], scope="mcp"))).json()
    assert pair["access_token"].startswith("mmgo_") and "refresh_token" not in pair
    # Strict with offline_access: refresh token issued.
    pair = (await web.post("/oauth/token", data=await bind(
        web, client, token["id"], scope="mcp offline_access"))).json()
    assert pair["refresh_token"].startswith("mmgr_")


async def test_restore_obeys_current_registration_limits(oauth, monkeypatch):
    from mcp_manager.mcp_oauth import clients

    web = oauth
    row = (await web.post("/oauth/register", json=PUBLIC)).json()
    assert (await web.delete(CLIENTS + "/" + row["id"])).status_code == 200
    await switch(web, mcp_oauth_dcr_allowed_redirect_hosts=["other.example.org"])
    assert (await authorize(web, row["client_id"])).status_code == 400
    assert (await web.get(CLIENTS)).json()["total"] == 0
    await switch(web, mcp_oauth_dcr_allowed_redirect_hosts=[])
    monkeypatch.setattr(clients, "DCR_LIMIT", 0)
    assert (await web.post("/oauth/register", json=PUBLIC)).status_code == 400
    for candidate in (row["client_id"], "mmgc_" + "a" * 43):
        assert (await authorize(web, candidate)).status_code == 400
    assert (await web.get(CLIENTS)).json()["total"] == 0


async def test_local_oauth_requires_loopback_peer_and_origin(db_app):
    import httpx

    state = db_app.app.state
    state.config.public_url = "http://127.0.0.1:8765"
    assert (await db_app.web.get(SETTINGS)).json()["mcp_oauth_allow_local"] is True
    await switch(db_app.web)
    for peer, origin, status in [
        ("127.0.0.1", state.config.public_url, 401),
        ("192.0.2.1", state.config.public_url, 400),
        ("127.0.0.1", "http://127.0.0.1:7777", 400),
        ("127.0.0.1", "http://gateway.example.org", 400),
    ]:
        transport = httpx.ASGITransport(app=db_app.app, client=(peer, 12345))
        async with httpx.AsyncClient(transport=transport, base_url=origin) as local:
            assert (await local.post("/oauth/mcp")).status_code == status
            reply = await local.post("/oauth/register", json=PUBLIC)
            assert reply.status_code == (201 if status == 401 else 400)
    state.config.public_url = "http://192.168.1.8:8765"
    for peer, expected in (("192.168.1.9", 401), ("203.0.113.1", 400)):
        transport = httpx.ASGITransport(app=db_app.app, client=(peer, 12345))
        async with httpx.AsyncClient(transport=transport, base_url=state.config.public_url) as local:
            assert (await local.post("/oauth/mcp")).status_code == expected
    await switch(db_app.web, mcp_oauth_allow_local=False)
    assert (await db_app.web.get(PRM)).status_code == 404
    state.config.public_url = ISSUER
    assert (await db_app.web.get(PRM)).status_code == 200
    state.config.public_url = "http://example.org"
    assert (await db_app.web.patch(SETTINGS, json={"mcp_oauth_allow_local": True})).status_code == 422


async def test_long_finite_token_lifetimes(oauth):
    web = oauth
    client = (await web.post(CLIENTS, json=PUBLIC)).json()["client_id"]
    token = (await web.post("/api/v1/tokens", json={"name": "long"})).json()
    for seconds in (630720000, 252000000000, 253402300800):
        await switch(web, mcp_oauth_access_token_ttl_seconds=seconds, mcp_oauth_refresh_token_ttl_seconds=seconds)
        pair = (await web.post("/oauth/token", data=await bind(web, client, token["id"]))).json()
        assert pair["expires_in"] == seconds
        assert await probe(web, pair) != 401
        assert (await web.post("/oauth/token", data={
            "client_id": client, "grant_type": "refresh_token", "refresh_token": pair["refresh_token"],
        })).status_code == 200


async def test_edit_pinned_document_requires_current_revision(oauth):
    web = oauth
    path = "/api/v1/oauth-mcp-cimd-pinned"
    cid = "https://agent.example.org/client.json"
    document = PUBLIC | {"client_id": cid, "extra": {"capabilities": ["a", "b"]}}
    assert (await web.post(path, json={"document": document})).status_code == 200
    detail = await web.get(path + "/detail", params={"client_id": cid})
    assert detail.status_code == 200
    assert detail.json()["document"] == document
    payload = {"client_id": cid, "revision": detail.json()["revision"], "document": document}
    for change in ({"client_id": cid + "-new"}, {"redirect_uris": ["http://other.example/cb"]}):
        assert (await web.patch(path, json=payload | {"document": document | change})).status_code == 400
    updated = document | {"client_name": "Updated"}
    assert (await web.patch(path, json=payload | {"document": updated})).status_code == 200
    assert (await web.patch(path, json=payload)).status_code == 409
    assert (await web.get(path + "/detail", params={"client_id": cid})).json()["document"] == updated
    assert (await web.delete(path, params={"client_id": cid})).status_code == 200
    assert (await web.patch(path, json=payload)).status_code == 404
    await web.post("/api/v1/auth/logout")
    assert (await web.get(path + "/detail", params={"client_id": cid})).status_code == 401
