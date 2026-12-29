"""Localhost console login and compact responsive basic settings."""
import os
from pathlib import Path

import pytest
from playwright.async_api import async_playwright, expect

from browser.test_browser_profile_settings import login, running_gateway  # noqa: F401


@pytest.mark.asyncio
async def test_localhost_login_and_basic_settings_layout(running_gateway):  # noqa: F811
    _app, web, configured_url, _, _ = running_gateway
    url = configured_url.replace("127.0.0.1", "localhost")
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 1440, "height": 1000})
        await login(page, url)
        await page.goto(url + "/#/settings")
        title = page.get_by_label("站点名称", exact=True)
        registration = page.get_by_label("允许注册", exact=True)
        cors = page.get_by_label("允许跨域接入的来源", exact=True)
        days = page.get_by_label("登录有效期（天，0 为永不过期）", exact=True)
        shots = Path(__file__).parents[2] / "artifacts/qa"
        shots.mkdir(parents=True, exist_ok=True)
        for width in (1440, 390, 320):
            await page.set_viewport_size({"width": width, "height": 1000})
            await expect(title).to_be_visible()
            await expect(page.locator(".shell")).to_have_css("margin-left", "184px" if width > 720 else "0px")
            a, b, c, d = [await item.bounding_box() for item in (title, registration, days, cors)]
            assert 0 <= b["y"] - a["y"] - a["height"] <= 28
            assert d["y"] > max(b["y"] + b["height"], c["y"] + c["height"])
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            await page.screenshot(path=str(shots / f"settings-basic-{width}.png"), full_page=True)
        await page.get_by_role("tab", name="匿名访问", exact=True).click()
        anonymous = page.get_by_label("允许匿名访问", exact=True)
        await expect(anonymous).to_be_visible()
        await expect(anonymous).not_to_be_checked()
        await anonymous.check()
        await page.get_by_role("tab", name="基本设置", exact=True).click()
        await title.fill("Localhost console")
        await page.get_by_role("button", name="保存设置", exact=True).click()
        await expect(page.locator("#toast")).to_have_text("设置已保存")
        saved = (await web.get("/api/v1/settings")).json()
        assert saved["title"] == "Localhost console"
        assert saved["token_auth_enabled"] is False
        await browser.close()


@pytest.mark.asyncio
async def test_dashboard_layout_and_navigation(running_gateway):  # noqa: F811
    _app, web, url, _, _ = running_gateway
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(
            headless=True, executable_path=executable if os.path.exists(executable) else None
        )
        page = await browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        await login(page, url)
        await expect(page.locator(".nav-link[aria-current=page]")).to_have_text("仪表盘")
        stats = page.locator(".stat strong")
        await expect(stats).to_have_count(6)
        assert await stats.evaluate_all(
            "nodes => new Set(nodes.map(n => n.getBoundingClientRect().top)).size"
        ) == 1
        await expect(page.locator('[data-metric="oauth_client_count"] strong')).to_have_text("0")
        dashboard = (await web.get("/api/v1/dashboard")).json()
        running = page.locator('[data-metric="running_count"]')
        await expect(running.locator("strong")).to_have_text(str(dashboard["running_count"]))
        await expect(running.locator("small")).to_have_text(f"/ {dashboard['mcp_count']}")
        assert await running.evaluate(
            """node => parseFloat(getComputedStyle(node.querySelector('small')).fontSize)
                < parseFloat(getComputedStyle(node.querySelector('strong')).fontSize)"""
        )
        bound = page.locator('[data-metric="bound_platform_count"]')
        await expect(bound.locator(".metric-label")).to_have_text("绑定平台")
        await expect(bound.locator("strong")).to_have_text("0")
        await page.locator(".collapse-toggle").click()
        await expect(page.locator(".sidebar")).to_have_css("width", "64px")
        await expect(page.locator(".shell")).to_have_css("margin-left", "64px")
        await page.locator(".collapse-toggle").click()
        for width, expected_columns in ((1280, 6), (1024, 3), (768, 3), (375, 2), (320, 2)):
            await page.set_viewport_size({"width": width, "height": 850})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            columns = await stats.evaluate_all(
                "nodes => new Set(nodes.map(n => n.closest('.stat').getBoundingClientRect().left)).size"
            )
            assert columns == expected_columns
            assert await running.locator(".metric-ratio").evaluate("node => node.scrollWidth <= node.clientWidth")
            assert await page.locator(".metric-label").evaluate_all(
                "nodes => nodes.every(n => n.clientHeight <= Math.ceil(parseFloat(getComputedStyle(n).lineHeight)))"
            )
            assert await stats.evaluate_all(
                "nodes => nodes.every(n => n.getBoundingClientRect().right <= innerWidth)"
            )
        await page.emulate_media(color_scheme="dark")
        await expect(page.locator("body.dark")).to_be_visible()
        await page.locator(".mobile-menu").click()
        await page.locator(".collapse-toggle").click()
        await expect(page.locator(".sidebar")).to_have_attribute("aria-modal", "true")
        await page.keyboard.press("Escape")
        await expect(page.locator(".mobile-menu")).to_be_focused()
        await browser.close()
