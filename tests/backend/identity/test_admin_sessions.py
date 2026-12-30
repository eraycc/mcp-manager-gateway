"""Administrator session management must invalidate only the selected logins."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.identity.test_identity import clients, login, signup  # noqa: F401
from mcp_manager.database import AuthSession, User, now
from mcp_manager.identity.access import admin_user


@pytest.fixture
async def accounts(clients):  # noqa: F811
    admin, client, db = clients
    actor = await signup(admin, "admin")
    target = await signup(client, "member")
    await login(admin, "admin")
    client.headers["User-Agent"] = "Tablet/1"
    await login(client, "member")
    return admin, client, db, actor["id"], target["id"]


def path(user_id):
    return f"/api/v1/users/{user_id}/sessions"


CLEANUP = "/api/v1/users/sessions/cleanup"


@pytest.mark.parametrize("action", ["revoke", "delete"])
async def test_selected_login_expires_immediately_and_other_owners_are_protected(accounts, action):
    admin, client, db, actor, target = accounts
    own = (await admin.get(path(actor))).json()["items"][0]
    assert own["current"] is True
    row = (await admin.get(path(target))).json()["items"][0]
    assert row["active"] and not row["current"]
    assert row["ip_address"] == "127.0.0.1" and row["user_agent"] == "Tablet/1"
    assert "auth_version" not in row
    body = {"ids": [row["id"]], "action": action}
    url = path(target) + "/batch"
    assert (await client.get(path(target))).status_code == 403
    assert (await client.post(url, json=body)).status_code == 403
    assert (await client.post(CLEANUP, json={"ids": [target]})).status_code == 403
    assert (await admin.post(url, json=body, headers={"X-CSRF-Token": ""})).status_code == 403
    mixed = body | {"ids": [row["id"], own["id"]]}
    assert (await admin.post(url, json=mixed)).status_code == 404
    assert (await client.get("/api/v1/me")).status_code == 200
    result = await admin.post(url, json=body)
    assert result.status_code == 200 and result.json()["count"] == 1
    assert (await client.get("/api/v1/me")).status_code == 401
    assert (await admin.get("/api/v1/me")).status_code == 200
    async with db.session() as session:
        saved = await session.get(AuthSession, row["id"])
        if action == "revoke":
            assert saved.revoked
        else:
            assert saved is None


async def test_page_and_cleanup_recheck_inactive_only_for_selected_users(accounts):
    admin, client, db, actor, target = accounts
    await client.post("/api/v1/auth/logout")
    await login(client, "member")
    other = await signup(client, "unselected")
    async with db.locked() as session:
        instant = now() - timedelta(days=1)
        version = (await session.get(User, target)).auth_version
        for key, extra in [
            ("a", {"revoked": True}), ("b", {"expires_at": instant}),
            ("c", {"auth_version": version - 1}), ("d", {"expires_at": None}),
        ]:
            values = {"auth_version": version, "created_at": instant} | extra
            session.add(AuthSession(id=key, user_id=target, **values))
        session.add(AuthSession(id="outside", user_id=other["id"], auth_version=1, revoked=True))
        session.add(AuthSession(id="old-admin", user_id=actor, auth_version=1, revoked=True))
    first = (await admin.get(path(target) + "?page_size=2")).json()
    assert first["total"] == 6 and first["total_pages"] == 3
    assert first["active_count"] == 2
    assert first["items"][0]["active"] and first["items"][1]["revoked"]
    page = (await admin.get(path(target) + "?page=2&page_size=2")).json()
    assert [row["id"] for row in page["items"]] == ["d", "c"]
    assert [row["active"] for row in page["items"]] == [True, False]
    assert (await admin.get(path(target) + "?page_size=201")).status_code == 422
    assert (await admin.get(path("missing"))).status_code == 404
    assert (await admin.post(CLEANUP, json={"ids": []})).status_code == 422
    assert (await admin.post(CLEANUP, json={"ids": [actor, target]})).json()["count"] == 5
    assert (await admin.post(CLEANUP, json={"ids": [target]})).json()["count"] == 0
    assert (await client.get("/api/v1/me")).status_code == 200
    async with db.session() as session:
        remaining = set(await session.scalars(select(AuthSession.id)))
        assert len(remaining) == 4 and {"d", "outside"} <= remaining


@pytest.mark.parametrize("action", ["revoke", "delete"])
async def test_explicitly_selecting_current_admin_session_logs_out(accounts, action):
    admin, _, _, actor, _ = accounts
    current = (await admin.get(path(actor))).json()["items"][0]
    response = await admin.post(path(actor) + "/batch", json={"action": action, "ids": [current["id"]]})
    assert response.json()["current_ended"]
    assert (await admin.get("/api/v1/me")).status_code == 401


async def test_session_writes_revalidate_admin_under_lock(accounts):
    admin, _, db, actor, target = accounts
    row = (await admin.get(path(target))).json()["items"][0]
    async with db.locked() as session:
        stale = await session.get(User, actor)
        session.expunge(stale)
        current = await session.get(User, actor)
        current.role = "user"
    admin._transport.app.dependency_overrides[admin_user] = lambda: stale
    response = await admin.post(path(target) + "/batch", json={"action": "delete", "ids": [row["id"]]})
    assert response.status_code == 403
    assert (await admin.post(CLEANUP, json={"ids": [target]})).status_code == 403
    async with db.session() as session:
        assert await session.get(AuthSession, row["id"])


async def test_large_selection_uses_compact_ids_and_never_touches_new_logins(accounts):
    admin, client, db, _, target = accounts
    async with db.locked() as session:
        version = (await session.get(User, target)).auth_version
        session.add_all(AuthSession(user_id=target, auth_version=version) for _ in range(500))
    url = path(target)
    ids = []
    for page in range(1, 4):
        response = await admin.get(url, params={"page": page, "page_size": 200, "ids_only": True})
        assert response.headers["cache-control"] == "no-store"
        rows = response.json()["items"]
        assert all(set(row) == {"id", "current"} for row in rows)
        ids.extend(row["id"] for row in rows)
    assert len(ids) == len(set(ids)) == 501
    await login(client, "member")
    batch = url + "/batch"
    assert (await admin.post(batch, json={"ids": ids, "action": "delete"})).status_code == 422
    for selected in [ids[:500], ids[500:]]:
        result = await admin.post(batch, json={"ids": selected, "action": "delete"})
        assert result.json()["count"] == len(selected)
    assert (await admin.get(url)).json()["total"] == 1
    assert (await client.get("/api/v1/me")).status_code == 200
