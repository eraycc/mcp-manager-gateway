"""Exercise the administrator UI with a synthetic receiver."""
import asyncio
import os

from playwright.async_api import async_playwright, expect

from browser.test_browser_profile_settings import login

pytest_plugins = ("browser.test_browser_profile_settings",)


async def test_notification_management(running_gateway):
    app, _, url, _, _ = running_gateway
    calls = []

    async def deliver(channel, message, identity):
        calls.append(channel.name)
        return {"status": "failed", "reason": "auth", "message": "请检查令牌", "http_status": 403}
    app.state.notifications.send = deliver
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        paths = []
        page.on("request", lambda r: paths.append(r.url.split("?")[0]))
        await login(page, url)
        await page.goto(url + "/#/settings")
        await page.get_by_role("tab", name="通知管理", exact=True).click()
        await expect(page.get_by_role("button", name="保存设置", exact=True)).to_be_hidden()
        await page.get_by_role("button", name="新建渠道", exact=True).click()
        assert not any(path.endswith(("/notifications/rules.js", "/notifications/records.js")) for path in paths)
        dialog = page.get_by_role("dialog")
        await dialog.get_by_label("渠道类型").select_option("webhook")
        await dialog.get_by_label("渠道名称").fill("运维组")
        await dialog.get_by_label("目标地址").fill("https://example.org/sensitive")
        await dialog.get_by_label("排序序号").fill("-5")
        await dialog.get_by_role("button", name="测试发送").click()
        await expect(dialog.get_by_text("请检查令牌", exact=False)).to_be_visible()
        await dialog.get_by_role("button", name="保存渠道").click()
        await expect(dialog).to_have_count(0)
        paths.clear()
        await page.reload()
        await expect(page.get_by_text("运维组", exact=True)).to_be_visible()
        assert not any(path.endswith(("/api/v1/settings", "/api/v1/about", "/mcp-oauth-settings.js",
                                     "/identity-settings.js", "/notifications/records.js")) for path in paths)
        assert "example.org/sensitive" not in await page.content()
        await expect(page.get_by_text("模拟策略")).to_have_count(0)
        await page.get_by_role("button", name="编辑", exact=True).click()
        await expect(dialog.get_by_text("清除此值")).to_have_count(0)
        await dialog.get_by_role("button", name="显示敏感字段").click()
        await expect(dialog.get_by_label("目标地址")).to_have_value("https://example.org/sensitive")
        await dialog.get_by_role("button", name="隐藏敏感字段").click()
        await expect(dialog.get_by_label("目标地址")).to_have_value("")
        await dialog.get_by_role("button", name="关闭").click()
        await page.get_by_label("选择 运维组", exact=True).check()
        page.on("dialog", lambda d: asyncio.create_task(d.accept()))
        await page.get_by_role("button", name="批量测试").click()
        await expect(page.get_by_text("请检查令牌", exact=False).first).to_be_visible()
        assert calls == ["运维组", "运维组"]
        await page.keyboard.press("Escape")
        await page.set_viewport_size({"width": 375, "height": 810})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.set_viewport_size({"width": 1280, "height": 900})
        await page.get_by_role("tab", name="通知渠道").click()
        async with page.expect_response(lambda r: r.request.method == "PATCH" and "/channels/" in r.url) as changed:
            await page.get_by_role("button",name="启用",exact=True).click()
        assert (await changed.value).ok
        await expect(page.get_by_text("已启用",exact=True)).to_be_visible()
        await page.get_by_role("tab", name="事件与路由").click()
        scheduled = page.get_by_role("article", name="定时刷新", exact=True)
        await scheduled.get_by_role("button", name="配置", exact=True).click()
        await dialog.get_by_role("tab", name="消息模板").click()
        body = dialog.get_by_label("正文模板", exact=True)
        await expect(body).to_be_visible()
        assert "{{failed.details}}" in await body.input_value()
        assert "{{success.details}}" not in await body.input_value()
        await dialog.get_by_role("button", name="插入成功列表").click()
        assert "{{success.details}}" in await body.input_value()
        await dialog.get_by_role("button", name="取消", exact=True).click()
        section = page.get_by_role("article", name="登录成功", exact=True)
        await section.get_by_role("button", name="配置", exact=True).click()
        group = dialog.get_by_role("group", name="登录成功的通知渠道")
        await group.get_by_role("button", name="清空选择").click()
        await expect(group.get_by_text("已选 0 / 1 个已启用渠道")).to_be_visible()
        await group.get_by_role("button", name="全选当前已启用").click()
        await expect(group.get_by_label("自动包含以后启用的渠道")).not_to_be_checked()
        await expect(group.get_by_label("运维组", exact=False)).to_be_checked()
        await dialog.get_by_role("tab", name="消息模板").click()
        await expect(dialog.get_by_label("标题模板", exact=True)).to_have_value("MMG · {{event}} {{name}}")
        await dialog.get_by_role("tab", name="发送条件").click()
        await expect(dialog.get_by_text("未命中时")).to_have_count(0)
        await dialog.get_by_role("button", name="添加条件").click()
        await expect(dialog.get_by_label("等于", exact=True)).to_have_value("admin")
        await dialog.get_by_role("button", name="移除", exact=True).click()
        await dialog.get_by_role("button", name="应用配置").click()
        await section.get_by_role("checkbox", name="启用通知", exact=True).check()
        async with page.expect_response(lambda response: response.url.endswith("/policy/publish")) as saved:
            await page.get_by_role("button", name="保存策略").click()
        assert (await saved.value).ok
        await page.get_by_role("button", name="历史策略").click()
        await expect(dialog.get_by_text("当前生效策略")).to_have_count(1)
        limit = dialog.get_by_label("最多保留策略数")
        save_limit = dialog.get_by_role("button", name="保存", exact=True)
        await expect(limit).to_have_value("3")
        await expect(save_limit).to_be_visible()
        for width in (1280, 375, 320):
            await page.set_viewport_size({"width": width, "height": 820})
            boxes = [await element.bounding_box() for element in
                     (dialog.get_by_text("最多保留策略数", exact=True), limit, save_limit)]
            centers = [box["y"] + box["height"] / 2 for box in boxes]
            assert max(centers) - min(centers) < 2
            assert boxes[1]["width"] <= 88 and boxes[2]["x"] + boxes[2]["width"] < width
        await page.set_viewport_size({"width": 1280, "height": 900})
        await limit.fill("5")
        async with page.expect_response(lambda r: r.url.endswith("/policy/history") and r.request.method == "PUT") as saved_limit:
            await save_limit.click()
        assert (await saved_limit.value).ok
        assert (await (await saved_limit.value).json())["history_limit"] == 5
        await dialog.get_by_role("button", name="关闭").click()
        await app.state.notifications.emit("login","ui-sample",{"name":"Sample","method":"密码"})
        for _ in range(80):
            if len(calls) >= 3:
                break
            await asyncio.sleep(.05)
        await page.get_by_role("tab", name="消息记录").click()
        await page.get_by_role("button", name="刷新记录").click()
        size = page.get_by_label("每页条数", exact=True)
        await expect(size).to_be_visible()
        await expect(size).to_have_css("width", "104px")
        await page.get_by_label("跳转页码").fill("1")
        await page.get_by_role("button", name="跳转", exact=True).click()
        table = page.get_by_role("table", name="通知消息记录")
        for title in ("事件", "对象", "事件状态", "投递状态"):
            await expect(table.get_by_role("columnheader", name=title, exact=True)).to_be_visible()
        await expect(table.get_by_text("全部失败")).to_be_visible()
        await page.get_by_role("button", name="投递详情").click()
        await expect(dialog.get_by_text("MMG · 登录成功 Sample", exact=True)).to_be_visible()
        await expect(dialog.locator(".nt-message-body")).to_contain_text("登录方式 密码")
        await page.set_viewport_size({"width": 375, "height": 810})
        assert await dialog.evaluate("e=>e.scrollWidth<=e.clientWidth&&e.clientWidth<=innerWidth")
        await page.get_by_role("button", name="刷新状态").click()
        await expect(page.get_by_role("dialog").get_by_text("请检查令牌",exact=False)).to_be_visible()
        assert not errors
        await browser.close()


async def test_settings_tabs_mouse_scroll_and_drag(running_gateway):
    _, _, url, _, _ = running_gateway
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 850, "height": 780})
        await login(page, url)
        await page.goto(url + "/#/settings")
        tabs = page.get_by_role("tablist", name="系统设置分类")
        await expect(tabs).to_be_visible()
        assert await tabs.evaluate("e=>e.scrollWidth>e.clientWidth")
        await tabs.hover()
        await page.mouse.wheel(0, 110)
        await page.wait_for_function("document.querySelector('.settings-form .tabs').scrollLeft > 0", timeout=2500)
        await tabs.evaluate("e=>e.scrollLeft=0")
        tab = page.get_by_role("tab", name="MCP OAuth 认证")
        await tab.hover()
        pos = await tab.bounding_box()
        await page.mouse.down()
        await page.mouse.move(pos["x"]-80, pos["y"]+12, steps=8)
        await page.mouse.up()
        assert await tabs.evaluate("e=>e.scrollLeft>50")
        await expect(page.get_by_role("tab", name="基本设置")).to_have_attribute("aria-selected", "true")
        await browser.close()


async def test_event_channel_picker_search_paging_and_cancel(running_gateway):
    _, web, url, _, _ = running_gateway
    for i in range(12):
        response = await web.post("/api/v1/notifications/channels", json={
            "type_id": "webhook", "name": f"运维-{i:02d}", "enabled": True,
            "config": {"url": "https://example.org/fixture"},
        })
        assert response.status_code == 201
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(6000)
        await login(page, url)
        await page.goto(url + "/#/settings?settings_tab=notifications&notify_tab=rules")
        cards = page.locator(".nt-event-cards article")
        await expect(cards).to_have_count(4)
        await expect(cards.locator("label")).to_have_text(["启用通知"] * 4)
        # Skip the sidebar transition when measuring cards across the mobile breakpoint.
        await page.emulate_media(reduced_motion="reduce")
        for width in (375, 680, 1280):
            await page.set_viewport_size({"width": width, "height": 810})
            await page.wait_for_function("""() => {
                const cards = document.querySelectorAll('.nt-event-cards article');
                return cards.length === 4 && [...cards].every(card => {
                    const heading = card.querySelector('strong').getBoundingClientRect();
                    const box = card.querySelector('label').getBoundingClientRect();
                    return heading.width > 0 && box.left >= heading.right
                        && box.top <= heading.top && box.bottom >= heading.bottom
                        && card.scrollWidth <= card.clientWidth;
                });
            }""")
        section = page.get_by_role("article", name="登录成功", exact=True)
        edit = section.get_by_role("button", name="配置", exact=True)
        await edit.click()
        dialog = page.get_by_role("dialog", name="配置登录成功")
        group = dialog.get_by_role("group", name="登录成功的通知渠道")
        await group.get_by_role("button", name="清空选择").click()
        await group.get_by_label("运维-00", exact=False).check()
        await group.get_by_role("button", name="下一页").click()
        await group.get_by_label("运维-11", exact=False).check()
        await group.get_by_label("搜索渠道").fill("运维-00")
        await expect(group.get_by_label("运维-00", exact=False)).to_be_checked()
        await expect(group.get_by_text("已选 2 / 12 个已启用渠道")).to_be_visible()
        await dialog.get_by_role("button", name="取消", exact=True).click()
        await edit.click()
        await expect(group.get_by_text("已选 12 / 12 个已启用渠道")).to_be_visible()
        await page.set_viewport_size({"width": 375, "height": 810})
        assert await dialog.evaluate("e => e.scrollWidth <= e.clientWidth && e.clientWidth <= innerWidth")
        await group.get_by_role("button", name="清空选择").click()
        await group.get_by_role("button", name="选择本页").click()
        await dialog.get_by_role("button", name="应用配置").click()
        await edit.click()
        await expect(group.get_by_text("已选 10 / 12 个已启用渠道")).to_be_visible()
        await browser.close()


async def test_notification_template_variables(running_gateway):
    _, _, url, _, _ = running_gateway
    common = {"event", "severity", "time", "url"}
    scheduled = {f"{group}.{part}" for group in ("success", "failed", "recovered", "disabled", "incomplete")
                 for part in ("number", "details")}
    events = {
        "登录成功": {"name", "method", "ip", "role"},
        "提议待审批": {"name", "count", "details"},
        "MCP 失效与恢复": {"name", "count", "details", "phase"},
        "定时刷新": scheduled | {"count", "details", "duration", "notes"},
    }
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(headless=True, executable_path=executable if os.path.exists(executable) else None)
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(6000)
        await login(page, url)
        await page.goto(url + "/#/settings?settings_tab=notifications&notify_tab=rules")
        dialog = page.get_by_role("dialog")
        guide = dialog.get_by_role("group", name="可用变量")
        for label, fields in events.items():
            section = page.get_by_role("article", name=label, exact=True)
            edit = section.get_by_role("button", name="配置", exact=True)
            await edit.click()
            await dialog.get_by_role("tab", name="消息模板").click()
            await expect(guide).to_be_visible()
            tokens = {"{{" + key + "}}" for key in common | fields}
            assert set(await guide.locator(".nt-variable-chips button").all_text_contents()) == tokens
            rows = guide.locator(".nt-variable-row")
            assert set(await rows.locator("code").all_text_contents()) == tokens
            assert await rows.evaluate_all(
                "rows => rows.every(r => r.children.length === 3 && [...r.children].every(c => c.textContent.trim()))"
            )
            title = dialog.get_by_label("标题模板", exact=True)
            body = dialog.get_by_label("正文模板", exact=True)
            if label == "登录成功":
                initial = await body.input_value()
                await guide.get_by_role("button", name="插入 {{ip}}", exact=True).click()
                await expect(body).to_have_value(initial + "{{ip}}")
                initial = await title.input_value()
                await guide.get_by_role("button", name="标题", exact=True).click()
                await guide.get_by_role("button", name="插入 {{role}}", exact=True).press("Enter")
                await expect(title).to_have_value(initial + "{{role}}")
            await title.fill("前占位后")
            await title.evaluate("e => e.setSelectionRange(1, 3)")
            await guide.get_by_role("button", name="插入 {{event}}", exact=True).click()
            await expect(title).to_have_value("前{{event}}后")
            await expect(title).to_be_focused()
            await page.set_viewport_size({"width": 375, "height": 810})
            assert await dialog.evaluate("e => e.scrollWidth <= e.clientWidth && e.clientWidth <= innerWidth")
            assert await guide.evaluate("e => e.scrollWidth <= e.clientWidth")
            await body.fill("正文")
            await body.evaluate("e => e.setSelectionRange(1, 1)")
            await rows.filter(has_text="{{time}}").click()
            await expect(body).to_be_focused()
            await dialog.get_by_role("button", name="应用配置").click()
            await page.set_viewport_size({"width": 1280, "height": 800})
            await edit.click()
            await dialog.get_by_role("tab", name="消息模板").click()
            await expect(title).to_have_value("前{{event}}后")
            await expect(body).to_have_value("正{{time}}文")
            await dialog.get_by_role("button", name="取消", exact=True).click()
        await browser.close()
