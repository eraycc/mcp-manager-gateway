"""Both capability browsers share the verified, text-only skill preview."""
import os

import pytest
from playwright.async_api import async_playwright, expect
from backend.gateway.test_gateway import running_gateway  # noqa: F401
from backend.catalog.test_skills import install_skill_service


@pytest.mark.parametrize("published", [True, False])
async def test_skill_preview_in_both_directories(running_gateway, monkeypatch, published):  # noqa: F811
    app, web, url, _token, _ = running_gateway
    server_id = await install_skill_service(app, web, monkeypatch)
    if not published:
        assert (await web.patch("/api/v1/settings", json={"publishSkills": False})).status_code == 200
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
            summary = row.locator(".capability-summary")
            await expect(summary.locator("span")).to_have_count(4)
            await expect(summary).not_to_contain_text("技能")
            await expect(summary).not_to_contain_text("已停用")
            # The fixture lists the skill entry point and two distinct resources for its files.
            await expect(summary).to_contain_text("资源 3")
            await row.get_by_role("button", name=action, exact=True).click()
            dialog = page.locator("dialog .capability-browser")
            if route == "mcps":
                tools = page.locator("tr").filter(has_text="Echo").get_by_role("button", name=action, exact=True)
                await page.keyboard.press("Escape")
                await tools.first.click()
                await expect(dialog.locator(".capability-card").first).to_be_visible()
                assert not await dialog.locator(".capability-card").evaluate_all(
                    """nodes => nodes.some(node => [...node.childNodes].some(
                        part => part.nodeType === 3 && part.textContent.trim() === "null"))"""
                )
                await page.keyboard.press("Escape")
                await row.get_by_role("button", name=action, exact=True).click()
            await expect(dialog.locator(".capability-tabs > button")).to_have_count(4)
            await dialog.get_by_role("tab", name="资源", exact=True).click()
            group = dialog.get_by_role("group", name="资源类型")
            skills = group.get_by_role("button", name="技能资源", exact=True)
            ordinary = group.get_by_role("button", name="普通资源", exact=True)
            await expect(dialog.locator(".capability-tabs .capability-quantity")).to_have_text(["0", "3", "0", "0"])
            await expect(ordinary).to_contain_text("0")
            await expect(skills).to_contain_text("3")
            if published:
                await expect(skills.locator(".skill-off")).to_be_hidden()
            if not published:
                await expect(skills).to_contain_text("已停用")
            await ordinary.click()
            await expect(ordinary).to_have_attribute("aria-pressed", "true")
            await skills.click()
            await expect(skills).to_have_attribute("aria-pressed", "true")
            await page.set_viewport_size({"width": 390, "height": 844})
            assert await dialog.locator(".capability-tabs").evaluate("n => n.scrollWidth <= n.clientWidth + 1")
            assert await group.evaluate("n => n.scrollWidth <= n.clientWidth + 1")
            await page.set_viewport_size({"width": 1280, "height": 850})
            if not published:
                await expect(dialog).to_contain_text("技能发布已停用")
            await expect(dialog.locator(".capability-card")).to_have_count(3)
            await expect(dialog.locator(".skill-source")).to_have_count(4)
            await expect(dialog.get_by_text("资源型", exact=True)).to_have_count(3)
            await expect(dialog.get_by_role("button", name="读取 SKILL.md")).to_have_count(1)
            native = dialog.locator(".capability-card").filter(has_text="Review documents")
            await expect(native.locator(".skill-source")).to_have_text(["扩展型", "资源型"])
            for label, method in (("扩展型", "skills/list"), ("资源型", "resources/list")):
                badge = native.get_by_text(label, exact=True)
                await badge.focus()
                assert method in await badge.evaluate("n => getComputedStyle(n, '::after').content")
            await native.get_by_role("button", name="查看完整定义").click()
            await expect(dialog.locator(".capability-definition")).to_contain_text("notes.txt")
            await dialog.get_by_role("button", name="读取 SKILL.md").click()
            await expect(native.locator(".skill-preview")).to_contain_text("Read refs")
            await page.keyboard.press("Escape")
        await browser.close()
