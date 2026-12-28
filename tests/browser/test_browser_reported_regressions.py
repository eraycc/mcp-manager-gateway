"""Focused browser regressions for dialog layout, full results, logs and exports."""
import json

import pytest
from backend.gateway.test_gateway import running_gateway  # noqa: F401
from playwright.async_api import async_playwright, expect


@pytest.mark.asyncio
async def test_reported_console_regressions(running_gateway):  # noqa: F811
    app, web, url, _token, row = running_gateway
    identity = await app.state.logs.append({
        "user_id": (await web.get("/api/v1/me")).json()["id"],
        "mcp_id": row["id"], "tool_name": "echo", "status": "success", "result": {"value": "ok"},
    })
    await app.state.logs.append({"id": "following-record", "status": "success", "mcp_id": row["id"]})
    address = "docs://example.org/" + "segment-" * 60 + "/cf-cli/SKILL.md?locale=zh-CN&revision=92#usage"
    resource = await app.state.logs.append({
        "mcp_name": "Cloudflare", "call_kind": "skill", "source": "native", "method": "resources/read",
        "target_name": "cf-cli", "resource_uri": "mcp-manager://demo/" + address,
        "upstream_uri": address, "status": "gateway_error", "error_code": "startup_failed",
    })
    gateway_resource = await app.state.logs.append({
        "mcp_name": "Cloudflare", "call_kind": "resource", "source": "gateway",
        "method": "gateway_read_resource", "target_name": "docs", "status": "success",
    })
    long_name = "very_long_tool_name_" * 30
    long_row = await app.state.logs.append({
        "mcp_name": "非常长的服务名称" * 32, "call_kind": "template", "source": "native",
        "username": "long_user" * 16, "token_name": "long_token" * 16, "target_name": long_name,
        "resource_uri": "docs://example.org/" + long_name, "status": "gateway_error", "error_code": "long_error_code" * 6,
    })
    large_value = "完整结果" * 30000 + "END_OF_COMPLETE_RESULT"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe")
        page = await browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(url)
        await page.get_by_label("用户名", exact=True).fill("admin")
        await page.get_by_label("密码", exact=True).fill("password12345")
        await page.get_by_role("button", name="登录", exact=True).click()
        await expect(page.get_by_role("heading", name="仪表盘", exact=True)).to_be_visible()
        await page.goto(url + "/#/logs")
        tool = page.locator(f'tr[data-row-id="{identity}"]')
        gateway = page.locator(f'tr[data-row-id="{gateway_resource}"]')
        await expect(tool).to_be_visible()
        headers = page.locator(".call-logs thead th")
        assert await headers.all_text_contents() == [
            "", "调用时间", "用户 / 令牌", "MCP 服务 / 调用目标", "入口 / 方法", "结果", "耗时", "操作",
        ]
        short_text = tool.locator(".call-target code")
        long_text = page.locator(f'tr[data-row-id="{long_row}"] .call-target code')
        await short_text.hover()
        await expect(short_text).to_have_css("text-overflow", "ellipsis")
        assert await short_text.get_attribute("title") is None
        await long_text.hover()
        await expect(long_text).to_have_attribute("title", long_name)
        await expect(long_text).to_have_css("text-overflow", "ellipsis")
        assert await long_text.evaluate("e=>e.scrollWidth>e.clientWidth && e.clientWidth<=320")
        for zoom in (0.8, 0.9, 1, 1.25):
            await page.evaluate("zoom=>document.body.style.zoom=zoom", zoom)
            await expect(tool.locator("td").first).to_have_css("text-overflow", "clip", timeout=1500)
            for record, method in ((tool, "gateway_call"), (gateway, "gateway_read_resource")):
                cell = record.locator("td").nth(4)
                await expect(cell.locator(".call-entry")).to_have_text(method)
                protocol = "tools/call" if method == "gateway_call" else "resources/read"
                await expect(cell.locator(".subtext")).to_have_text(protocol)
                assert await cell.locator("div").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        await page.evaluate("document.body.style.zoom=''")
        await tool.get_by_role("button", name="详情", exact=True).click()
        popup = page.get_by_role("dialog", name="调用详情", exact=True)
        await expect(popup.locator(".call-overview .call-entry")).to_have_text("网关工具 · gateway_call")
        await expect(popup.locator("pre")).to_contain_text('"status": "success"')
        assert json.loads(await popup.locator("pre").inner_text())["id"] == identity
        assert not await popup.evaluate("(n)=>Array.from(n.querySelector('.dialog-body > .stack').childNodes).some(c=>c.nodeType===3 && c.textContent==='null')")
        await popup.get_by_role("button", name="关闭", exact=True).click()

        await page.get_by_role("button", name="资源", exact=True).click()
        entry = page.locator(f'tr[data-row-id="{resource}"]')
        await expect(entry).to_contain_text("cf-cli")
        await expect(entry).to_contain_text("技能资源")
        await expect(page.locator(f'tr[data-row-id="{identity}"]')).to_have_count(0)
        for width in (320, 360, 390, 768, 1024, 1280, 1440, 1920):
            await page.set_viewport_size({"width": width, "height": 900})
            await page.evaluate("(dark)=>document.body.classList.toggle('dark',dark)", width in (360, 768, 1280, 1920))
            scroll = page.get_by_role("region", name="调用日志表格", exact=False)
            await expect(entry).to_have_css("display", "table-row")
            tall = page.locator(f'tr[data-row-id="{long_row}"]')
            await expect(tall).to_be_visible()
            heights = [(await item.bounding_box())["height"] for item in (entry, tall)]
            assert max(heights) <= 57 and abs(heights[0]-heights[1]) <= 1, (width, heights)
            await expect(scroll.get_by_role("columnheader", name="调用时间")).to_be_visible()
            await scroll.evaluate("e=>e.scrollLeft=0")
            if width <= 768:
                assert await scroll.evaluate("e=>e.clientWidth<e.scrollWidth<=962")
            widths = await headers.evaluate_all("cols=>cols.map(c=>c.getBoundingClientRect().width)")
            assert widths[1] <= 110 and widths[-3] <= 128 and widths[-2] <= 108, widths
            assert 190 <= widths[3] <= 310, widths
            if width >= 1440:
                assert await scroll.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            filters = page.locator(".call-filters summary")
            await filters.click()
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), width
            await filters.click()
            if width in (360, 390):
                await entry.scroll_into_view_if_needed()
                bounds = await scroll.bounding_box()
                y = (await entry.bounding_box())["y"] + 12
                start = bounds["x"] + bounds["width"] - 25
                if width == 360:
                    session = await page.context.new_cdp_session(page)
                    await session.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
                    for step in range(7):
                        await session.send("Input.dispatchTouchEvent", {
                            "type": "touchStart" if step == 0 else "touchMove",
                            "touchPoints": [{"x": start-step*25, "y": y}],
                        })
                    await session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                    await session.send("Emulation.setTouchEmulationEnabled", {"enabled": False})
                    await session.detach()
                else:
                    await page.mouse.move(start, y)
                    await page.mouse.down()
                    await page.mouse.move(start-150, y, steps=8)
                    await page.mouse.up()
                await page.wait_for_function("document.querySelector('.table-scroll').scrollLeft > 40", timeout=3000)
            await scroll.evaluate("e=>e.scrollLeft=e.scrollWidth")
            await expect(entry.get_by_role("button", name="详情")).to_be_in_viewport()
            await entry.get_by_role("button", name="详情").click()
            await expect(popup.locator(".log-address").last).to_have_text(address)
            await expect(popup.locator(".call-target")).to_contain_text("Cloudflare")
            assert await popup.locator(".log-address").last.evaluate("e=>e.scrollWidth<=e.clientWidth+1"), width
            assert await popup.locator(".dialog-body").evaluate("e=>e.scrollWidth<=e.clientWidth+1"), width
            await popup.get_by_role("button", name="关闭", exact=True).click()
        await page.get_by_label("调用入口", exact=True).select_option("native")
        await page.get_by_role("searchbox").fill("cf-cli")
        before_filter = await headers.evaluate_all("cols=>cols.map(c=>c.getBoundingClientRect().width)")
        await page.get_by_role("button", name="搜索", exact=True).click()
        await page.wait_for_url("**/*source=native*")
        await expect(tall).to_have_count(0)
        await expect(headers).to_have_count(8)
        assert await headers.evaluate_all("cols=>cols.map(c=>c.getBoundingClientRect().width)") == before_filter
        await page.get_by_role("button", name="选择全部筛选结果").click()
        await expect(entry.get_by_role("checkbox")).to_be_checked()
        await page.get_by_role("button", name="重置筛选").click()
        await expect(entry.get_by_role("checkbox")).not_to_be_checked()
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.goto(url + "/#/mcps")
        service = page.locator(f'tr[data-row-id="{row["id"]}"]')
        await service.get_by_role("checkbox").check()
        async with page.expect_download() as download:
            await page.get_by_role("button", name="导出", exact=True).click()
        assert (await download.value).suggested_filename == "mcp-services.json"
        await expect(service).to_be_visible()
        await expect(page.get_by_text("Failed to fetch", exact=True)).to_have_count(0)

        await page.route("**/api/v1/mcps/*/capabilities/tools/*", lambda route: route.fulfill(json={
            "name": long_name, "inputSchema": {"type": "object", "description": large_value},
        }))
        await page.route("**/api/v1/mcps/*/test", lambda route: route.fulfill(json={
            "content": [{"type": "text", "text": large_value}],
        }))
        await service.get_by_role("button", name="能力/测试", exact=True).click()
        directory = page.get_by_role("dialog", name="Echo · 能力目录", exact=True)
        await expect(directory.locator(".capability-card")).to_have_count(2)
        await directory.get_by_role("button", name="查看完整定义", exact=True).first.click()
        await expect(directory.locator(".capability-definition pre")).to_contain_text("END_OF_COMPLETE_RESULT")
        await directory.get_by_role("button", name="调用测试", exact=True).first.click()
        tool = page.get_by_role("dialog", name="测试 · " + long_name, exact=True)
        assert await tool.evaluate("(n)=>n.scrollWidth<=n.clientWidth+1 && n.querySelector('.dialog-body').scrollWidth<=n.querySelector('.dialog-body').clientWidth+1")
        assert (await tool.locator(".dialog-head button").bounding_box())["width"] >= 50
        await tool.get_by_role("button", name="执行工具", exact=True).click()
        await expect(tool.locator("pre")).to_contain_text("END_OF_COMPLETE_RESULT")
        await expect(page.get_by_text("结果较大，界面仅显示有限预览", exact=True)).to_have_count(0)
        await tool.locator(".dialog-head").get_by_role("button", name="关闭", exact=True).click()

        responses = []
        await page.route("**/api/v1/mcps/*/capabilities?*", lambda route: route.fulfill(json={
            "items": ([{"name": "after-refresh"}] if responses else []),
            "total": 1 if responses else 0, "generation": "new" if responses else "",
            "next_cursor": None, "refresh_required": not responses,
        }))
        await page.route("**/api/v1/mcps/*/refresh", lambda route: (responses.append("refreshed"), route.fulfill(json={"status": "ready", "tool_count": 1}))[1])
        await directory.locator(".dialog-head").get_by_role("button", name="关闭", exact=True).click()
        await service.get_by_role("button", name="能力/测试", exact=True).click()
        directory = page.get_by_role("dialog", name="Echo · 能力目录", exact=True)
        await directory.get_by_role("button", name="刷新发现缓存", exact=True).click()
        await expect(directory.locator(".capability-card")).to_contain_text("after-refresh")
        assert errors == []
        await browser.close()
