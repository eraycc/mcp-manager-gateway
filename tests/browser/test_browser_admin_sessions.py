"""Manage console sessions through the real user list and nested dialogs."""
from datetime import timedelta

from playwright.async_api import expect

from browser.test_browser_service_lists import console_page, running_gateway  # noqa: F401
from mcp_manager.database import AuthSession, User, now


async def test_admin_session_dialog_and_batch_cleanup(console_page, running_gateway):  # noqa: F811
    page, url = console_page
    app, web, *_ = running_gateway
    async with app.state.db.locked() as db:
        member = User(username="member", password_hash="unused", role="user")
        db.add(member)
        await db.flush()
        stamp = now()
        for i in range(23):
            db.add(AuthSession(user_id=member.id, auth_version=member.auth_version,
                               created_at=stamp - timedelta(minutes=i),
                               ip_address=f"192.0.2.{i}", user_agent="Browser/" + "x" * 300))
    await page.goto(url + "/#/users")
    row = page.locator("tr").filter(has_text="member")
    await expect(row.locator("button")).to_have_text(["会话", "编辑", "删除"])
    await row.get_by_role("checkbox").check()
    await row.get_by_role("button", name="会话").click()
    panel = page.get_by_role("dialog", name="登录会话 · member")
    confirm = page.get_by_role("dialog", name="确认操作", exact=True)

    def action(name):
        return panel.get_by_role("button", name=name, exact=True)

    async def approve():
        await confirm.get_by_role("button", name="确认执行").click()
        await expect(confirm).to_have_count(0)

    await expect(panel.get_by_text("192.0.2.0", exact=True)).to_be_visible()
    agent = panel.locator(".login-agent").first
    await agent.locator("summary").click()
    await expect(agent).to_have_attribute("open", "")
    assert await agent.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    await panel.get_by_label("每页条数").select_option("10")
    await expect(panel.get_by_text("1 / 3")).to_be_visible()
    await panel.get_by_label("选择当前页").check()
    await action("下一页").click()
    await expect(panel.get_by_text("2 / 3")).to_be_visible()
    await panel.get_by_label("选择会话", exact=False).first.check()
    await expect(panel.get_by_text("已选 11 项")).to_be_visible()
    await action("批量撤销").click()
    await confirm.get_by_role("button", name="关闭").click()
    await expect(panel.get_by_text("已选 11 项")).to_be_visible()
    await action("批量撤销").click()
    await approve()
    await expect(panel.get_by_text("已撤销", exact=True)).to_have_count(1)
    await panel.get_by_label("跳转页码").fill("3")
    await action("跳转").click()
    await expect(panel.get_by_text("3 / 3")).to_be_visible()
    await action("撤销会话").first.click()
    await approve()
    await expect(panel.get_by_text("已撤销", exact=True)).to_have_count(1)
    await action("永久删除").first.click()
    await approve()
    await expect(panel.get_by_text("共 22 条", exact=True)).to_be_visible()
    await action("关闭").click()
    await expect(row.get_by_role("button", name="会话")).to_be_focused()
    await expect(row.get_by_role("checkbox")).to_be_checked()
    await page.get_by_role("button", name="批量会话清理").click()
    await expect(confirm).to_contain_text("失效")
    await approve()
    endpoint = f"/api/v1/users/{member.id}/sessions"
    assert (await web.get(endpoint)).json()["total"] == 11
    await row.get_by_role("button", name="会话").click()
    await expect(panel.get_by_text("共 11 条", exact=True)).to_be_visible()
    await page.set_viewport_size({"width": 375, "height": 780})
    await page.evaluate("document.body.classList.add('dark')")
    assert await panel.evaluate("""d => [...d.querySelectorAll('.dialog-body, .session-list, .pagination')]
        .every(n => n.scrollWidth <= n.clientWidth + 1)""")
    await action("选择全部会话").click()
    await expect(panel.get_by_text("已选 11 项")).to_be_visible()
    await action("批量删除").click()
    await expect(confirm).to_contain_text("不可恢复")
    await approve()
    await expect(panel.get_by_text("暂无登录会话")).to_be_visible()
    assert (await web.get(endpoint)).json()["total"] == 0
    audit = (await web.get("/api/v1/audit-logs", params={"action": "user.session.batch"})).json()
    event = audit["items"][0]
    assert event["target_id"] == member.id and event["username"] == "admin"
    detail = (await web.get("/api/v1/audit-logs/" + event["event_id"])).json()["details"]
    assert detail["action"] == "delete" and detail["count"] == 11
    assert "ids" not in detail and "user_agent" not in detail


async def test_admin_clean_inactive_and_end_current_session(console_page, running_gateway):  # noqa: F811
    page, url = console_page
    _, web, *_ = running_gateway
    await page.goto(url + "/#/users")
    await page.get_by_role("button", name="会话", exact=True).click()
    panel = page.get_by_role("dialog", name="登录会话 · admin")
    confirm = page.get_by_role("dialog", name="确认操作")
    current = panel.locator("article").filter(has_text="当前会话")
    other = panel.locator("article").filter(has_not_text="当前会话")
    await other.get_by_role("button", name="撤销会话").click()
    await confirm.get_by_role("button", name="确认执行").click()
    await expect(other.get_by_text("已撤销", exact=True)).to_be_visible()
    assert (await web.get("/api/v1/me")).status_code == 401
    await panel.get_by_role("button", name="清理失效会话").click()
    await confirm.get_by_role("button", name="确认执行").click()
    await expect(panel.get_by_text("共 1 条", exact=True)).to_be_visible()
    await current.get_by_role("button", name="永久删除").click()
    await expect(confirm).to_contain_text("你也会退出控制台")
    await confirm.get_by_role("button", name="确认执行").click()
    await expect(page.locator('input[autocomplete="username"]')).to_be_visible()
    await expect(page.locator("dialog")).to_have_count(0)
