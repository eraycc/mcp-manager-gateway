"""Both capability browsers share the verified, text-only skill preview."""
import os

import pytest
from playwright.async_api import async_playwright, expect
from test_gateway import running_gateway  # noqa: F401
from test_skills import install_skill_service


@pytest.mark.parametrize("published", [True, False])
async def test_skill_preview_in_both_directories(running_gateway, monkeypatch, published):  # noqa: F811
    app, web, url, _token, _ = running_gateway
    server_id = await install_skill_service(app, web, monkeypatch)
    if not published:
        assert (await web.patch("/api/v1/settings", json={"publishSkills": False})).status_code == 200
    suffix = "" if published else " · 已停用"
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(
            headless=True, executable_path=executable if os.path.exists(executable) else None,
        )
        page = await browser.new_page()
        await page.route("**/api/v1/about", lambda route: route.fulfill(json={
            "version": "1.6.9", "latest_version": "1.6.9", "update_available": False,
        }))
        await page.goto(url)
        await page.get_by_label("用户名", exact=True).fill("admin")
        await page.get_by_label("密码", exact=True).fill("password12345")
        await page.get_by_role("button", name="登录", exact=True).click()
        await expect(page.get_by_role("heading", name="仪表盘", exact=True)).to_be_visible()
        for route, action in (("mcps", "能力/测试"), ("profile", "查看能力")):
            await page.goto(url + "/#/" + route)
            row = page.locator(f'tr[data-row-id="{server_id}"]')
            await expect(row.locator(".capability-summary > span").last).to_have_text("技能 1" + suffix)
            await row.get_by_role("button", name=action, exact=True).click()
            dialog = page.locator("dialog .capability-browser")
            await dialog.get_by_role("tab", name="技能" + suffix, exact=True).click()
            if not published:
                await expect(dialog).to_contain_text("技能发布已停用")
            await expect(dialog.locator(".capability-card")).to_contain_text("Review documents")
            await dialog.get_by_role("button", name="查看完整定义").click()
            await expect(dialog.locator(".capability-definition")).to_contain_text("notes.txt")
            await dialog.get_by_role("button", name="读取 SKILL.md").click()
            await expect(dialog.locator(".skill-preview")).to_contain_text("Read refs")
            await page.keyboard.press("Escape")
        await browser.close()
