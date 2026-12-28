"""Profile session actions and settings presentation against a temporary gateway."""
import asyncio
import os
import socket
from pathlib import Path

import httpx
import pytest
import uvicorn
from playwright.async_api import async_playwright, expect

from mcp_manager.app import create_app
from mcp_manager.config import Settings
from mcp_manager.database import McpServer


@pytest.fixture
async def running_gateway(tmp_path, monkeypatch):
    async def fake_fetch_latest_release():
        return {
            "version": "99.0.0",
            "pypi_url": "https://pypi.org/project/mcp-manager-gateway/",
            "releases_url": "https://github.com/eraycc/mcp-manager-gateway/releases",
        }

    monkeypatch.setattr("mcp_manager.operations.updates.fetch_latest_release", fake_fetch_latest_release)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    app = create_app(Settings(data_dir=tmp_path, database_url="", secret_key="profile-ui-test", public_url=url))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(300):
            if server.started:
                break
            if task.done():
                await task
            await asyncio.sleep(.02)
        assert server.started
        async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=15) as web:
            assert (await web.post("/api/v1/auth/register", json={"username": "admin", "password": "password12345"})).status_code == 200
            assert (await web.post("/api/v1/auth/login", json={"username": "admin", "password": "password12345"})).status_code == 200
            web.headers["X-CSRF-Token"] = web.cookies["mcp_csrf"]
            yield app, web, url, None, None
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)
        sock.close()


async def login(page, url, *, keep_update_dialog=False):
    browser_errors = []

    def record_page_error(error):
        browser_errors.append(f"{error}; stack={getattr(error, 'stack', None)}")

    page.on("pageerror", record_page_error)
    page.on("console", lambda message: browser_errors.append(message.text) if message.type == "error" else None)
    page.on("requestfailed", lambda request: browser_errors.append(f"request failed: {request.url}: {request.failure}"))
    response = await page.goto(url)
    username = page.locator('input[autocomplete="username"]')
    try:
        await username.wait_for(timeout=5000)
    except Exception as exc:
        body = (await page.locator("body").inner_text())[:1000]
        raise AssertionError(
            f"console did not initialize: status={response.status if response else None}; "
            f"errors={browser_errors}; body={body!r}"
        ) from exc
    await username.fill("admin")
    await page.locator('input[autocomplete="current-password"]').fill("password12345")
    await page.locator(".auth form button[type=submit]").click()
    await expect(page.locator(".stats")).to_be_visible()
    update_dialog = page.locator("dialog").first
    await expect(update_dialog).to_be_visible(timeout=5000)
    if not keep_update_dialog:
        await update_dialog.locator(".dialog-head button").click()


@pytest.mark.asyncio
async def test_profile_hides_disabled_services(running_gateway):
    app, _web, url, _token, _row = running_gateway
    async with app.state.db.locked() as session:
        session.add_all([
            McpServer(
                slug="profile-available",
                name="Available Profile MCP",
                transport="stdio",
                mode="lazy",
                config=app.state.catalog.seal({"command": "never"}),
            ),
            McpServer(
                slug="profile-disabled",
                name="Disabled Profile MCP",
                transport="stdio",
                mode="disabled",
                config=app.state.catalog.seal({"command": "never"}),
            ),
        ])

    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(
            headless=True,
            executable_path=executable if os.path.exists(executable) else None,
        )
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        await login(page, url)
        await page.goto(url + "/#/profile")
        services = page.locator("section.card").filter(
            has=page.get_by_role("heading", name="可访问的服务", exact=True)
        )
        await expect(services.get_by_text("Available Profile MCP", exact=True)).to_be_visible()
        await expect(services.get_by_text("Disabled Profile MCP", exact=True)).to_have_count(0)
        await browser.close()


@pytest.mark.asyncio
async def test_profile_noncurrent_session_revoke_and_permanent_delete(running_gateway):
    _app, _web, url, _token, _row = running_gateway
    # Browser actions can cross Uvicorn's idle keep-alive deadline. Keep the cookie
    # session, but open a fresh TCP connection for each security assertion.
    async with httpx.AsyncClient(
        base_url=url, trust_env=False, headers={"User-Agent": "Session QA device"},
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as other:
        assert (await other.post("/api/v1/auth/login", json={"username": "admin", "password": "password12345"})).status_code == 200
        async with async_playwright() as pw:
            executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
            browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await login(page, url)
            await page.goto(url + "/#/profile")
            current = page.locator(".session-row").filter(has=page.get_by_text("当前会话", exact=True))
            await expect(current).to_have_count(1)
            await expect(current.get_by_role("button")).to_have_count(0)
            device = page.locator(".session-row").filter(has_text="Session QA device")
            await expect(device).to_contain_text("登录 IP：127.0.0.1")
            await expect(device).to_contain_text("User-Agent：Session QA device")
            await page.get_by_role("button", name="撤销全部", exact=True).click()
            await page.get_by_role("button", name="确认执行", exact=True).click()
            await expect(device).to_contain_text("已撤销")
            await expect(device.get_by_role("button", name="撤销会话", exact=True)).to_have_count(0)
            assert (await other.get("/api/v1/me")).status_code == 401
            await page.get_by_role("button", name="删除全部", exact=True).click()
            await page.get_by_role("button", name="确认执行", exact=True).click()
            await expect(device).to_have_count(0)
            # Permanent deletion also invalidates a still-active login.
            assert (await other.post("/api/v1/auth/login", json={"username": "admin", "password": "password12345"})).status_code == 200
            await page.reload()
            await expect(device.get_by_role("button", name="撤销会话", exact=True)).to_be_visible()
            await device.get_by_role("button", name="永久删除", exact=True).click()
            await page.get_by_role("button", name="确认执行", exact=True).click()
            await expect(device).to_have_count(0)
            assert (await other.get("/api/v1/me")).status_code == 401
            await page.get_by_role("tab", name="本地 stdio", exact=True).click()
            command = page.locator("#connect_tab-panel-stdio")
            for alias in ("mmg", "mcp-manager", "mcp-manager-gateway"):
                await expect(command).to_contain_text(alias + " stdio --url " + url + "/mcp")
            assert errors == []
            await browser.close()


@pytest.mark.asyncio
async def test_settings_about_helpers_and_responsive_title(running_gateway):
    _app, web, url, _token, _row = running_gateway
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await login(page, url, keep_update_dialog=True)
        update_dialog = page.get_by_role("dialog", name="发现新版本", exact=True)
        await expect(update_dialog).to_contain_text("99.0.0")
        cached_update = await page.evaluate("JSON.parse(localStorage.getItem('mcp-update-state'))")
        assert cached_update["latest_version"] == "99.0.0"
        await update_dialog.get_by_role("button", name="关闭", exact=True).click()
        await expect(page.locator('summary[aria-label="切换语言"]')).to_have_count(0)
        for label in ("显示模式", "账户菜单"):
            await expect(page.locator(f'summary[aria-label="{label}"]')).to_be_visible()
        approval_path = await page.locator('a[aria-label="MCP 审批"] svg path').get_attribute("d")
        logs_path = await page.locator('a[aria-label="调用日志"] svg path').get_attribute("d")
        settings_path = await page.locator('a[aria-label="系统设置"] svg path').get_attribute("d")
        assert approval_path != logs_path
        assert settings_path == "M4 21v-7 M4 10V3 M12 21v-9 M12 8V3 M20 21v-5 M20 12V3 M1 14h6 M9 8h6 M17 16h6"
        await page.locator('summary[aria-label="显示模式"]').click()
        theme_menu = page.locator(".action-menu-panel").filter(has_text="显示模式")
        for label in ("浅色", "深色", "系统"):
            await expect(theme_menu.get_by_role("button", name=label, exact=True)).to_be_visible()
        await page.locator('summary[aria-label="显示模式"]').click()
        await page.locator('summary[aria-label="账户菜单"]').click()
        account_menu = page.locator(".account-menu .action-menu-panel")
        await expect(account_menu.get_by_text("admin", exact=True)).to_be_visible()
        await expect(account_menu.get_by_text("管理员", exact=True)).to_be_visible()
        await expect(account_menu.get_by_role("button", name="个人资料", exact=True)).to_be_visible()
        await expect(account_menu.get_by_role("button", name="系统设置", exact=True)).to_be_visible()
        await expect(account_menu.get_by_role("button", name="退出登录", exact=True)).to_be_visible()
        await page.locator('summary[aria-label="账户菜单"]').click()
        await expect(page.locator('a[aria-label="系统设置"] .notification-dot')).to_have_text("1")
        await page.goto(url + "/#/settings")
        title = page.get_by_label("站点名称", exact=True)
        await expect(title).to_be_visible()
        assert (await title.bounding_box())["width"] <= 440
        await page.get_by_role("tab", name="翻译设置", exact=True).click()
        await expect(page.get_by_role("heading", name="翻译设置", exact=True)).to_be_visible()
        translation_toggle = page.get_by_label("启用全局网页翻译", exact=True)
        await expect(translation_toggle).to_be_visible()
        default_target = page.get_by_label("默认目标语言", exact=True)
        await expect(default_target).to_have_value("english")
        await page.evaluate("""() => {
          localStorage.setItem('hash_english_1','one');
          localStorage.setItem('hash_japanese_2','two');
          localStorage.removeItem('mcp-translation-target');
          window.translationCalls=[];
          window.translate={
            ignore:{class:[],id:[],tag:[],text:[]},
            language:{setLocal:v=>translationCalls.push('local:'+v),clearCacheLanguage:()=>translationCalls.push('clear')},
            service:{use:()=>{}},listener:{start:()=>{},stop:()=>translationCalls.push('stop')},
            whole:{enableAll:()=>{}},execute:()=>translationCalls.push('execute'),
            changeLanguage:v=>translationCalls.push('change:'+v)
          };
        }""")
        await page.get_by_role("button", name="清除翻译缓存", exact=True).click()
        await expect(page.locator("#toast")).to_have_text("已清理 2 个翻译缓存")
        await default_target.select_option("french")
        await translation_toggle.check()
        async with page.expect_response(
            lambda response: response.url.endswith("/api/v1/settings")
            and response.request.method == "PATCH"
        ):
            await page.get_by_role("button", name="保存设置", exact=True).click()
        await expect(page.locator('summary[aria-label="切换语言"]')).to_be_visible()
        language_target = page.get_by_label("目标语言", exact=True)
        await expect(language_target).to_have_value("french")
        await page.wait_for_function("translationCalls.includes('change:french')")
        await page.locator('summary[aria-label="切换语言"]').click()
        await language_target.select_option("japanese")
        await page.wait_for_function("translationCalls.includes('change:japanese')")
        assert await page.evaluate("localStorage.getItem('mcp-translation-target')") == "japanese"
        await page.get_by_label("默认目标语言", exact=True).select_option("german")
        async with page.expect_response(
            lambda response: response.url.endswith("/api/v1/settings")
            and response.request.method == "PATCH"
        ):
            await page.get_by_role("button", name="保存设置", exact=True).click()
        await expect(page.get_by_label("目标语言", exact=True)).to_have_value("japanese")
        await page.get_by_label("启用全局网页翻译", exact=True).uncheck()
        async with page.expect_response(
            lambda response: response.url.endswith("/api/v1/settings")
            and response.request.method == "PATCH"
        ):
            await page.get_by_role("button", name="保存设置", exact=True).click()
        await expect(page.locator('summary[aria-label="切换语言"]')).to_have_count(0)
        await page.wait_for_function("translationCalls.includes('stop') && translationCalls.includes('change:chinese_simplified')")
        await page.get_by_role("tab", name="运行与日志", exact=True).click()
        await expect(page.locator("#settings-hint-idle_seconds")).to_contain_text("0 表示不因空闲超时回收")
        await expect(page.locator("#settings-hint-log_retention_days")).to_contain_text("仅控制调用日志")
        await expect(page.locator("#settings-hint-audit_log_retention_days")).to_contain_text("仅控制审计日志")
        await page.get_by_role("tab", name="关于", exact=True).click()
        about = page.get_by_role("tabpanel", name="关于", exact=True)
        await expect(about).to_be_visible()
        metadata = (await web.get("/api/v1/about")).json()
        await expect(about.get_by_text(metadata["version"], exact=True)).to_be_visible()
        await expect(about.get_by_text("99.0.0", exact=True)).to_be_visible()
        await expect(about.locator(".update-status-outdated")).to_contain_text("发现新版本 99.0.0")
        await expect(about.get_by_label("自动检测更新", exact=True)).to_be_checked()
        await expect(page.get_by_role("button", name="保存设置", exact=True)).to_be_visible()
        for label, href in [
            ("项目主页", "https://github.com/eraycc/mcp-manager-gateway"),
            ("GitHub Releases", "https://github.com/eraycc/mcp-manager-gateway/releases"),
            ("PyPI 发布页", "https://pypi.org/project/mcp-manager-gateway/"),
            ("作者 eraycc", "https://github.com/eraycc"),
            ("问题反馈", "https://github.com/eraycc/mcp-manager-gateway/issues"),
        ]:
            link = about.get_by_role("link", name=label, exact=True)
            await expect(link).to_have_attribute("href", href)
            await expect(link).to_have_attribute("rel", "noopener noreferrer")
        await about.get_by_role("button", name="跳过本次更新", exact=True).click()
        await expect(about.get_by_text("null", exact=True)).to_have_count(0)
        await expect(page.locator('a[aria-label="系统设置"] .notification-dot')).to_have_count(0)
        await about.get_by_label("自动检测更新", exact=True).uncheck()
        async with page.expect_response(
            lambda response: response.url.endswith("/api/v1/settings")
            and response.request.method == "PATCH"
        ) as save_response:
            await page.get_by_role("button", name="保存设置", exact=True).click()
        assert (await save_response.value).status == 200
        await expect(about.get_by_label("自动检测更新", exact=True)).not_to_be_checked()
        assert (await web.get("/api/v1/settings")).json()["update_auto_check"] is False
        shots = Path(__file__).parents[2] / "artifacts/qa"
        shots.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(shots / "settings-about-desktop.png"), full_page=True)
        await page.reload()
        await expect(about).to_be_visible()
        for width in (390, 320):
            await page.set_viewport_size({"width": width, "height": 844})
            await expect(page.locator(".shell")).to_have_css("margin-left", "0px")
            overflow = await page.evaluate("""() => ({width: innerWidth, scroll: document.documentElement.scrollWidth, nodes: [...document.querySelectorAll('main *')].filter(n => n.getBoundingClientRect().right > innerWidth + 1).map(n => ({tag:n.tagName, cls:n.className, width:n.getBoundingClientRect().width})).slice(0, 12)})""")
            assert overflow["scroll"] <= width + 1, overflow
            await page.get_by_role("tab", name="基本设置", exact=True).click()
            await expect(title).to_be_visible()
            assert (await title.bounding_box())["width"] <= width - 28
            await page.get_by_role("tab", name="关于", exact=True).click()
        await page.screenshot(path=str(shots / "settings-about-mobile.png"), full_page=True)
        assert errors == []
        await browser.close()


async def test_profile_mcp_oauth_guide(running_gateway):
    _app, web, url, *_ = running_gateway
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page()
        await login(page, url)
        await page.goto(url + "/#/profile?connect_tab=oauth")
        guide = page.locator("#connect_tab-panel-oauth")
        await expect(guide).to_contain_text("管理员尚未开启")
        await expect(guide).to_contain_text("局域网")
        await expect(guide.get_by_role("button", name="配置 MCP OAuth")).to_be_visible()
        await expect(guide.get_by_role("button", name="复制 MCP 地址")).to_have_count(0)
        settings = await web.patch("/api/v1/settings", json={"mcp_oauth_enabled": True})
        assert settings.status_code == 200
        await page.get_by_role("tab", name="HTTP 接入").click()
        http = page.locator("#connect_tab-panel-http pre").first
        assert await http.evaluate("n => JSON.parse(n.textContent).mcpServers.mmg") == {
            "type": "http", "url": url + "/mcp", "headers": {"Authorization": "Bearer <你的令牌>"},
        }
        await page.get_by_role("tab", name="本地 stdio").click()
        stdio = page.locator("#connect_tab-panel-stdio pre").first
        assert await stdio.evaluate("n => JSON.parse(n.textContent).mcpServers.mmg") == {
            "type": "stdio", "command": "mmg", "args": ["stdio", "--url", url + "/mcp"],
            "env": {"MCP_MANAGER_TOKEN": "<你的令牌>"},
        }
        await page.get_by_role("tab", name="OAuth MCP 认证").click()
        await expect(guide).to_contain_text("codex mcp login mmg")
        await expect(guide).to_contain_text(url + "/oauth/mcp")
        await expect(guide).to_contain_text("没有可用的访问令牌")
        await expect(guide).to_contain_text("无需粘贴令牌明文")
        await guide.get_by_role("button", name="创建访问令牌").click()
        await page.get_by_label("令牌名称").fill("Agent guide")
        await page.locator("dialog button[type=submit]").click()
        await expect(guide).to_contain_text("1 个可用令牌")
        await expect(page.locator("code.secret")).to_have_count(0)
        await page.set_viewport_size({"width": 390, "height": 844})
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        await browser.close()


async def test_mcp_oauth_consent_after_login(running_gateway):
    from urllib.parse import urlencode

    _app, web, url, *_ = running_gateway
    settings = await web.patch("/api/v1/settings", json={"mcp_oauth_enabled": True})
    assert settings.status_code == 200
    disabled = (await web.post("/api/v1/tokens", json={"name": "Disabled"})).json()
    assert (await web.patch("/api/v1/tokens/" + disabled["id"], json={"disabled": True})).status_code == 200
    expired = (await web.post("/api/v1/tokens", json={
        "name": "Expired", "expires_at": "2020-01-01T00:00:00Z",
    })).json()
    redirect = url + "/callback"
    client = (await web.post("/oauth/register", json={
        "client_name": "Consent browser", "redirect_uris": [redirect], "token_endpoint_auth_method": "none",
    })).json()
    params = urlencode({"client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
                        "code_challenge_method": "S256", "code_challenge": "x" * 43, "state": "browser"})
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page()
        page.set_default_timeout(7000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.route(redirect + "*", lambda route: route.fulfill(body="Callback"))
        await page.goto(url + "/oauth/authorize?" + params)
        await page.locator('input[autocomplete="username"]').fill("admin")
        await page.locator('input[autocomplete="current-password"]').fill("password12345")
        await page.locator(".auth form button[type=submit]").click()
        await expect(page.get_by_text("Consent browser", exact=True)).to_be_visible()
        await expect(page.get_by_text("没有可用的访问令牌", exact=True)).to_be_visible()
        await expect(page.get_by_role("button", name="同意授权")).to_be_disabled()
        await expect(page.get_by_text("已有令牌已禁用或已过期", exact=False)).to_be_visible()
        # A second valid token exists when the consent page reloads after creation.
        other = (await web.post("/api/v1/tokens", json={"name": "Other", "scope_mode": "all"})).json()
        await page.get_by_role("button", name="创建访问令牌").click()
        await page.get_by_label("令牌名称").fill("Browser grant")
        await page.locator("dialog button[type=submit]").click()
        approve = page.get_by_role("button", name="同意授权")
        await expect(approve).to_be_enabled()
        picker = page.get_by_label("绑定访问令牌")
        await expect(picker.locator("option:checked")).to_contain_text("Browser grant")
        chosen = await picker.input_value()
        for token in (disabled, expired):
            await expect(picker.locator(f'option[value="{token["id"]}"]')).to_have_js_property("disabled", True)
        await picker.select_option(other["id"])
        await expect(page.get_by_text("全部获授权服务（含未来新增）", exact=True)).to_be_visible()
        await picker.select_option(chosen)
        await expect(page.get_by_text("未选择服务", exact=False)).to_be_visible()
        await expect(page.get_by_text("没有可用的访问令牌", exact=True)).to_have_count(0)
        await expect(page.locator("code.secret")).to_have_count(0)
        await approve.click()
        await page.wait_for_url(redirect + "?**")
        assert "code=" in page.url and "iss=" in page.url
        grants = (await web.get(f"/api/v1/tokens/{chosen}/oauth-grants")).json()
        assert [row["client_name"] for row in grants["items"]] == ["Consent browser"]
        assert (await web.get(f"/api/v1/tokens/{other['id']}/oauth-grants")).json()["total"] == 0
        await page.goto(url + "/#/tokens")
        await expect(page.get_by_text("OAuth 客户端", exact=True)).to_be_visible()
        await page.goto(url + "/#/settings?settings_tab=mcp-oauth")
        await expect(page.get_by_label("启用 MCP OAuth 认证", exact=True)).to_be_checked()
        await expect(page.get_by_label("允许本机和局域网访问", exact=True)).to_be_checked()
        await expect(page.get_by_label("DCR 动态注册", exact=True)).to_be_checked()
        await expect(page.get_by_text("自动识别 HTTPS 客户端文档，适合通用 AI Agent")).to_be_visible()
        await expect(page.get_by_text("允许客户端自行注册，适合作为向后兼容的回退方案")).to_be_visible()
        update = page.get_by_role("dialog", name="发现新版本")
        if await update.is_visible():
            await update.get_by_role("button", name="关闭", exact=True).click()
        panel = page.locator(".oauth-management")
        await expect(panel.get_by_text("Consent browser", exact=True)).to_be_visible()
        await panel.get_by_role("button", name="预注册客户端", exact=True).click()
        editor = page.get_by_role("dialog", name="预注册客户端", exact=True)
        await editor.get_by_label("客户端名称").fill("Private integration")
        await editor.get_by_label("精确回调地址").fill(redirect)
        await editor.get_by_label("令牌端点认证方法").select_option("client_secret_basic")
        await editor.get_by_role("button", name="保存", exact=True).click()
        created = page.get_by_role("dialog", name="客户端已创建")
        await expect(created.get_by_text("Client Secret", exact=True)).to_be_visible()
        await created.get_by_role("button", name="关闭", exact=True).click()
        await expect(panel.get_by_text("Private integration", exact=True)).to_be_visible()
        await expect(panel.get_by_text("Client Secret", exact=True)).to_have_count(0)
        await panel.get_by_label("管理内容").select_option("grants")
        await expect(panel.get_by_text("Browser grant", exact=True)).to_be_visible()
        await page.set_viewport_size({"width": 390, "height": 844})
        await expect(panel).to_be_visible()
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        await panel.get_by_role("button", name="解绑", exact=True).click()
        await page.get_by_role("button", name="确认解绑", exact=True).click()
        await expect(panel.get_by_text("没有匹配的授权记录")).to_be_visible()
        await panel.get_by_label("管理内容").select_option("clients")
        await expect(panel.get_by_text("Private integration", exact=True)).to_be_visible()
        await panel.get_by_label("全选本页").check()
        await panel.get_by_role("button", name="批量禁用").click()
        await page.get_by_role("button", name="确认禁用").click()
        await expect(panel.get_by_text("已禁用", exact=True)).to_have_count(2)
        await panel.get_by_label("管理内容").select_option("grants")
        await panel.get_by_label("授权状态").select_option("revoked")
        await expect(panel.get_by_text("Browser grant", exact=True)).to_be_visible()
        await panel.get_by_label("全选本页").check()
        await panel.get_by_role("button", name="批量删除记录").click()
        await page.get_by_role("button", name="确认删除", exact=True).click()
        await expect(panel.get_by_text("没有匹配的授权记录")).to_be_visible()
        assert not errors
        await browser.close()


async def test_provider_console_and_registration(running_gateway, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from mcp_manager.identity_providers import protocol

    app, _web, url, *_ = running_gateway
    app.state.config.mcp_oauth_development = True

    async def remote(endpoint, **kwargs):
        if endpoint.endswith("/token"):
            return {"access_token": "fixture"}
        return {"id": "808", "username": "visitor", "global_name": "Guest"}

    monkeypatch.setattr(protocol, "request_json", remote)
    make_url = protocol.authorization_url

    def local_authorize(*args):
        parsed = urlsplit(make_url(*args))
        assert parsed.hostname == "discord.com"
        return url + "/test-idp?" + parsed.query

    monkeypatch.setattr(protocol, "authorization_url", local_authorize)
    async with async_playwright() as pw:
        binary = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=binary if os.path.exists(binary) else None)
        page = await browser.new_page()
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        await login(page, url)
        await page.goto(url + "/#/settings?settings_tab=third-party")
        panel = page.locator("#settings_tab-panel-third-party")
        await panel.get_by_label("启用第三方登录", exact=True).check()
        await panel.get_by_label("允许第三方注册", exact=True).check()
        await panel.locator('[data-provider="discord"]').get_by_role("button", name="配置").click()
        editor = page.get_by_role("dialog", name="配置 Discord")
        await editor.get_by_label("Client ID", exact=True).fill("test-app")
        await editor.get_by_label("Client Secret", exact=True).fill("test-secret")
        await editor.get_by_label("启用此平台", exact=True).check()
        await editor.get_by_role("button", name="保存", exact=True).click()
        await expect(editor).to_have_count(0)
        async with page.expect_response(lambda r: r.url.endswith("/api/v1/settings") and r.request.method == "PATCH"):
            await page.get_by_role("button", name="保存设置", exact=True).click()
        guest = await browser.new_page(viewport={"width": 390, "height": 844})
        guest.set_default_timeout(7000)
        guest.on("pageerror", lambda exc: errors.append(str(exc)))

        from starlette.responses import RedirectResponse
        from starlette.routing import Route

        async def authorize(request):
            params = parse_qs(request.url.query)
            return RedirectResponse(params["redirect_uri"][0] + "?code=mock&state=" + params["state"][0], 302)

        app.router.routes.insert(0, Route("/test-idp", authorize))
        await guest.goto(url)
        await expect(guest.get_by_role("button", name="使用 Discord 登录")).to_be_visible()
        await guest.get_by_role("button", name="创建账户", exact=True).click()
        await guest.get_by_role("button", name="使用 Discord 注册").click()
        await expect(guest.get_by_label("用户名", exact=True)).to_have_value("visitor")
        await guest.get_by_role("button", name="确认创建账户").click()
        await expect(guest.locator(".stats")).to_be_visible()
        await guest.goto(url + "/#/profile")
        await expect(guest.locator(".idp-links")).to_contain_text("808")
        assert await guest.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.goto(url + "/#/users")
        await page.locator("tr", has_text="visitor").get_by_role("button", name="编辑").click()
        await expect(page.locator("dialog .idp-links")).to_contain_text("808")
        assert not errors
        await browser.close()


async def test_edit_pinned_cimd_and_local_switch(running_gateway):
    import json

    _, web, url, *_ = running_gateway
    path = "/api/v1/oauth-mcp-cimd-pinned"
    doc = {"client_id": "https://agent.example.org/agent.json", "client_name": "Desktop Agent",
           "token_endpoint_auth_method": "none", "redirect_uris": ["http://127.0.0.1:8999/cb"],
           "custom_field": {"extended": True}}
    assert (await web.patch("/api/v1/settings", json={"mcp_oauth_enabled": True})).status_code == 200
    assert (await web.post(path, json={"document": doc})).status_code == 200
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(7000)
        await login(page, url)
        await page.goto(url + "/#/settings?settings_tab=mcp-oauth")
        panel = page.locator(".oauth-management")
        await expect(panel.get_by_text("这里只列出预注册", exact=False)).to_be_visible()
        await panel.get_by_role("button", name="查看 CIMD 授权").click()
        await expect(panel.get_by_label("管理内容")).to_have_value("grants")
        await expect(panel.get_by_label("接入方式")).to_have_value("cimd")
        await expect(panel.get_by_label("授权状态")).to_have_value("")
        await expect(panel.get_by_text("没有匹配的授权记录")).to_be_visible()
        await panel.get_by_label("管理内容").select_option("pinned")
        await panel.get_by_role("button", name="查看详情", exact=True).click()
        detail = page.get_by_role("dialog", name="预置文档详情")
        assert json.loads(await detail.locator("pre").inner_text()) == doc
        await detail.get_by_role("button", name="关闭").click()
        await panel.get_by_role("button", name="编辑", exact=True).click()
        editor = page.get_by_role("dialog", name="编辑预置文档")
        textarea = editor.locator("textarea")
        assert json.loads(await textarea.input_value()) == doc
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        await textarea.fill(json.dumps(doc | {"client_id": "https://other.example.org/a.json"}))
        await editor.get_by_role("button", name="保存修改").click()
        await expect(editor.get_by_role("alert")).to_contain_text("client_id")
        await textarea.fill(json.dumps(doc | {"client_name": "Desktop Agent 2"}))
        await editor.get_by_role("button", name="保存修改").click()
        await expect(panel.get_by_text("Desktop Agent 2", exact=True)).to_be_visible()
        local = page.get_by_label("允许本机和局域网访问", exact=True)
        await local.uncheck()
        page.once("dialog", lambda d: asyncio.create_task(d.accept()))
        async with page.expect_response(lambda r: r.url.endswith("/api/v1/settings") and r.request.method == "PATCH") as save:
            await page.get_by_role("button", name="保存设置", exact=True).click()
        assert (await save.value).status == 200
        await page.reload()
        await expect(local).not_to_be_checked()
        await expect(page.get_by_text("当前 PUBLIC_URL 是本地地址", exact=False)).to_be_visible()
        await browser.close()
