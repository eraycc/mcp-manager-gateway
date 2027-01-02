"""Console export, cross-page batch selection, and cached capability summaries."""
import json
import os
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.async_api import async_playwright, expect

from browser.test_browser_profile_settings import login, running_gateway  # noqa: F401


@pytest.fixture
async def console_page(running_gateway):  # noqa: F811
    _, _, url, _, _ = running_gateway
    async with async_playwright() as pw:
        executable = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        browser = await pw.chromium.launch(
            headless=True, executable_path=executable if os.path.exists(executable) else None,
        )
        page = await browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await login(page, url)
        yield page, url
        assert errors == []
        await browser.close()


def service(index):
    return {
        "id": f"row-{index}", "name": f"Service {index}", "username": f"user-{index}",
        "slug": f"service-{index}", "description": "Cached service description",
        "transport": "stdio", "mode": "lazy", "status": "pending", "role": "user",
        "created_at": "2026-01-01T00:00:00Z", "test_status": "pending",
        "scope_mode": "all", "cache_status": "ready", "cache_at": "2026-01-01T00:00:00Z",
        "tool_count": 2, "resource_count": 3, "prompt_count": 4, "template_count": 5,
    }


async def mock_records(page, path, rows, submissions):
    async def handler(route):
        request = route.request
        parsed = urlparse(request.url)
        if request.method != "GET":
            data = request.post_data_json
            submissions.append((parsed.path, data))
            count = len((data or {}).get("ids", []))
            if parsed.path.endswith(("/batch", "/delete")) and path in ("/mcps", "/logs"):
                result = {"id": "selection-job", "status": "completed", "total": count,
                          "completed": count, "succeeded": count}
            elif path == "/tokens":
                result = {}
            elif path == "/users":
                result = {"ok": True, "count": count}
            else:
                result = {"results": [{"id": item, "ok": True} for item in data.get("ids", [])]}
            await route.fulfill(json=result)
            return
        query = parse_qs(parsed.query)
        number = int(query.get("page", ["1"])[0])
        size = int(query.get("page_size", ["20"])[0])
        filtered = [row for row in rows if query.get("q", [""])[0] in row["name"]]
        await route.fulfill(json={
            "items": filtered[(number - 1) * size:number * size], "total": len(filtered),
            "page": number, "page_size": size, "total_pages": (len(filtered) + size - 1) // size,
            "order_total": len(rows),
        })
    await page.route("**/api/v1" + path + "?*", handler)
    await page.route("**/api/v1" + path + "/*", handler)


@pytest.mark.parametrize("module,path,action", [
    ("mcps", "/mcps", "设为禁用"),
    ("proposals", "/mcp-proposals", "批量删除"),
    ("tokens", "/tokens", "批量禁用"),
    ("logs", "/logs", "删除选中"),
    ("users", "/users", "批量禁用"),
])
async def test_cross_page_selection_and_confirmed_batch(console_page, module, path, action):
    page, url = console_page
    submissions = []
    await mock_records(page, path, [service(i) for i in range(23)], submissions)
    await page.goto(url + "/#/" + module + "?page_size=10")
    first = page.locator('tr[data-row-id="row-0"] input[type=checkbox]')
    await first.check()
    await page.get_by_role("button", name="下一页", exact=True).click()
    await expect(page.locator("tbody tr")).to_have_count(10)
    await expect(page.get_by_text("已选 1 项", exact=True)).to_be_visible()
    await page.locator('tr[data-row-id="row-10"] input[type=checkbox]').check()
    await page.get_by_role("button", name="上一页", exact=True).click()
    await expect(first).to_be_checked()
    await expect(page.get_by_text("已选 2 项", exact=True)).to_be_visible()

    await page.get_by_role("button", name=action, exact=True).click()
    confirmation = page.get_by_role("dialog", name="确认操作", exact=True)
    await expect(confirmation).to_be_visible()
    await expect(page.get_by_text("已选 2 项", exact=True)).to_be_visible()
    await confirmation.get_by_role("button", name="关闭", exact=True).click()
    assert submissions == []
    await expect(first).to_be_checked()
    await page.get_by_role("button", name=action, exact=True).click()
    await confirmation.get_by_role("button", name="确认执行", exact=True).click()
    await expect(page.get_by_text("已选 0 项", exact=True)).to_be_visible()
    if module == "tokens":
        assert {entry[0].rsplit("/", 1)[-1] for entry in submissions} == {"row-0", "row-10"}
    else:
        assert submissions[0][1]["ids"] == ["row-0", "row-10"]


async def test_current_page_select_all_jump_size_filter_and_list_scope(console_page):
    page, url = console_page
    await mock_records(page, "/mcps", [service(i) for i in range(23)], [])
    await page.goto(url + "/#/mcps?page_size=10")
    await expect(page.locator('option[value="refresh_failed"]')).to_have_text("最近刷新失败")
    await page.get_by_role("checkbox", name="选择当前页", exact=True).check()
    await expect(page.get_by_text("已选 10 项", exact=True)).to_be_visible()
    await page.get_by_label("跳转页码", exact=True).fill("3")
    await page.get_by_role("button", name="跳转", exact=True).click()
    await expect(page.locator("tbody tr")).to_have_count(3)
    await expect(page.get_by_text("已选 10 项", exact=True)).to_be_visible()
    await page.get_by_role("checkbox", name="选择当前页", exact=True).check()
    await expect(page.get_by_text("已选 13 项", exact=True)).to_be_visible()
    await page.get_by_label("每页条数", exact=True).select_option("20")
    await expect(page.locator('tr[data-row-id="row-0"] input')).to_be_checked()
    await expect(page.get_by_role("checkbox", name="选择当前页", exact=True)).not_to_be_checked()
    assert await page.get_by_role("checkbox", name="选择当前页", exact=True).evaluate("(n) => n.indeterminate")
    await page.get_by_role("button", name="选择全部筛选结果", exact=True).click()
    await expect(page.get_by_text("已选 23 项", exact=True)).to_be_visible()
    await page.get_by_role("button", name="清空选择", exact=True).click()
    await expect(page.get_by_text("已选 0 项", exact=True)).to_be_visible()
    await page.locator('tr[data-row-id="row-0"] input').check()
    await page.get_by_role("searchbox", name="搜索", exact=True).fill("Service 1")
    await page.get_by_role("button", name="搜索", exact=True).click()
    await expect(page.get_by_text("已选 0 项", exact=True)).to_be_visible()
    await page.locator("tbody input[type=checkbox]").first.check()
    await page.locator('a[aria-label="仪表盘"]').click()
    await expect(page.get_by_role("heading", name="仪表盘", exact=True)).to_be_visible()
    await page.locator('a[aria-label="MCP 服务"]').click()
    await expect(page.get_by_text("已选 0 项", exact=True)).to_be_visible()


async def test_export_all_requires_confirmation_and_ignores_selection_and_filter(console_page, tmp_path):
    page, url = console_page
    submissions = []
    await mock_records(page, "/mcps", [service(i) for i in range(23)], [])
    exported = {"mcpServers": {"first": {"command": "first"}, "last": {"url": "https://example.com/mcp"}}}

    async def export(route):
        submissions.append(route.request.post_data_json)
        await route.fulfill(json=exported)
    await page.route("**/api/v1/mcps/export", export)
    await page.goto(url + "/#/mcps?page_size=10&q=Service+1")
    await expect(page.locator(".page-heading .actions .button-label")).to_have_text(["导入配置", "导出配置", "新增服务"])
    await page.locator("tbody input[type=checkbox]").first.check()
    await page.get_by_role("button", name="导出配置", exact=True).click()
    confirmation = page.get_by_role("dialog", name="确认操作", exact=True)
    await expect(confirmation).to_contain_text("全部 MCP 服务配置")
    await confirmation.get_by_role("button", name="关闭", exact=True).click()
    assert submissions == []
    await page.get_by_role("button", name="导出配置", exact=True).click()
    async with page.expect_download() as pending:
        await confirmation.get_by_role("button", name="确认执行", exact=True).click()
    download = await pending.value
    assert download.suggested_filename == "mcp-services.json"
    target = tmp_path / download.suggested_filename
    await download.save_as(target)
    assert json.loads(target.read_text(encoding="utf-8")) == exported
    assert submissions == [{"include_secrets": False}]
    await expect(page.get_by_text("已选 1 项", exact=True)).to_be_visible()


async def test_service_and_profile_show_cached_capability_counts_and_description(console_page):
    page, url = console_page
    rows = [{**service(0), "description": "Cached service description https://example.com/" + "x" * 200 + "中文" * 60}, {**service(1), "cache_status": "empty", "cache_at": None,
                         "description": "", "tool_count": 0},
            {**service(2), "cache_status": "ready", "tool_count": 0, "resource_count": 0,
             "prompt_count": 0, "template_count": 0}]
    await mock_records(page, "/mcps", rows, [])
    await page.route("**/api/v1/mcps/credentials/status-batch", lambda route: route.fulfill(json={"items": []}))
    await page.goto(url + "/#/mcps")
    await expect(page.get_by_role("columnheader", name="能力列表", exact=True)).to_be_visible()
    row = page.locator('tr[data-row-id="row-0"]')
    await expect(row.get_by_role("button", name="能力/测试", exact=True)).to_be_visible()
    for text in ("工具 2", "资源 3", "提示词 4", "资源模板 5"):
        await expect(row.locator(".capability-summary")).to_contain_text(text)
    counts = row.locator(".capability-summary > span")
    positions = await counts.evaluate_all("nodes => nodes.map(n => n.getBoundingClientRect().top)")
    assert len(positions) == 4 and positions == sorted(set(positions))
    await expect(page.locator('tr[data-row-id="row-1"]')).to_contain_text("暂无能力缓存")
    await page.goto(url + "/#/profile")
    available = page.locator(".credential-service").filter(has_text="Service 0")
    await expect(available).to_contain_text("Cached service description")
    for text in ("工具 2", "资源 3", "提示词 4", "资源模板 5"):
        await expect(available.locator(".capability-summary")).to_contain_text(text)
    await expect(page.locator(".credential-service").filter(has_text="Service 1").locator(".capability-summary")).to_have_count(0)
    await expect(page.locator(".credential-service").filter(has_text="Service 2").locator(".capability-summary")).to_contain_text("工具 0")
    await page.set_viewport_size({"width": 320, "height": 844})
    await expect(page.locator(".shell")).to_have_css("margin-left", "0px")
    overflow = await available.evaluate("""node => {
        const scroller = node.closest('.table-scroll');
        const description = node.querySelector('.service-description');
        return {bodyFits: document.body.scrollWidth <= innerWidth,
                horizontalScroll: scroller.scrollWidth > scroller.clientWidth,
                descriptionFits: description.scrollWidth <= description.clientWidth + 1};
    }""")
    assert all(overflow.values()), overflow


@pytest.mark.parametrize("module,path,action", [
    ("users", "/users", "批量禁用"),
    ("proposals", "/mcp-proposals", "批量删除"),
    ("mcps", "/mcps", "设为禁用"),
])
async def test_all_matching_batch_respects_five_hundred_item_limit(console_page, module, path, action):
    page, url = console_page
    submissions = []
    await mock_records(page, path, [service(i) for i in range(501)], submissions)
    await page.goto(url + "/#/" + module)
    await page.get_by_role("button", name="选择全部筛选结果", exact=True).click()
    await expect(page.get_by_text("已选 501 项", exact=True)).to_be_visible()
    await page.get_by_role("button", name=action, exact=True).click()
    await page.get_by_role("button", name="确认执行", exact=True).click()
    await expect(page.get_by_text("已选 0 项", exact=True)).to_be_visible()
    assert [len(body["ids"]) for _, body in submissions] == [500, 1]
    assert [item for _, body in submissions for item in body["ids"]] == [f"row-{i}" for i in range(501)]


@pytest.mark.parametrize("outcome", ["http_error", "partial_failure"])
async def test_failed_batch_preserves_cross_page_selection(console_page, outcome):
    page, url = console_page
    await mock_records(page, "/mcp-proposals", [service(i) for i in range(23)], [])
    await page.goto(url + "/#/proposals?page_size=10")
    await page.locator('tr[data-row-id="row-0"] input').check()
    await page.get_by_role("button", name="下一页", exact=True).click()
    await page.locator('tr[data-row-id="row-10"] input').check()

    async def failure(route):
        if outcome == "http_error":
            await route.fulfill(status=503, json={"detail": "Temporary batch failure"})
        else:
            await route.fulfill(json={"results": [
                {"id": "row-0", "ok": True}, {"id": "row-10", "ok": False, "error": "Cannot delete"},
            ]})
    await page.route("**/api/v1/mcp-proposals/batch", failure)
    await page.get_by_role("button", name="批量删除", exact=True).click()
    confirmation = page.get_by_role("dialog", name="确认操作", exact=True)
    await confirmation.get_by_role("button", name="确认执行", exact=True).click()
    if outcome == "http_error":
        await expect(confirmation.get_by_role("alert")).to_contain_text("Temporary batch failure")
        await confirmation.get_by_role("button", name="关闭", exact=True).click()
    else:
        result = page.get_by_role("dialog", name="批量操作结果", exact=True)
        await expect(result).to_contain_text("Cannot delete")
        await result.get_by_role("button", name="关闭", exact=True).click()
    await expect(page.get_by_text("已选 2 项", exact=True)).to_be_visible()
    await expect(page.locator('tr[data-row-id="row-10"] input')).to_be_checked()
    await page.get_by_role("button", name="上一页", exact=True).click()
    await expect(page.locator('tr[data-row-id="row-0"] input')).to_be_checked()


async def test_admin_personal_capabilities_show_own_authentication_and_user_totals(console_page):
    page, url = console_page
    rows = [service(i) for i in range(4)]
    rows[0]["personal_credentials"] = {
        "current_user_configured": True, "configured_users": 3, "total_users": 4,
    }
    rows[1]["personal_credentials"] = {
        "current_user_configured": False, "configured_users": 2, "total_users": 4,
    }
    rows[3].update(cache_status="error", tool_count=0, resource_count=0, prompt_count=0, template_count=0)
    rows[3]["personal_credentials"] = {
        "current_user_configured": True, "configured_users": 3, "total_users": 4,
    }
    await mock_records(page, "/mcps", rows, [])
    await page.goto(url + "/#/mcps")
    own = page.locator('tr[data-row-id="row-0"] .service-capabilities')
    await expect(own).to_contain_text("当前用户能力列表")
    await expect(own).to_contain_text("已认证 3 / 4")
    labels = own.locator(".capability-summary > span")
    await expect(labels).to_have_text(["工具 2", "资源 3", "提示词 4", "资源模板 5"])
    positions = await labels.evaluate_all("nodes => nodes.map(n => n.getBoundingClientRect().top)")
    assert positions == sorted(set(positions)), positions
    missing = page.locator('tr[data-row-id="row-1"] .service-capabilities')
    await expect(missing).to_contain_text("当前用户未认证")
    await expect(missing).to_contain_text("已认证 2 / 4")
    await expect(missing.locator(".capability-summary")).to_have_count(0)
    await expect(page.locator('tr[data-row-id="row-2"] .capability-summary')).to_contain_text("工具 2")
    failed = page.locator('tr[data-row-id="row-3"] .service-capabilities')
    await expect(failed).to_contain_text("当前用户能力列表")
    await expect(failed.locator(".capability-summary > span")).to_have_text(
        ["工具 0", "资源 0", "提示词 0", "资源模板 0"],
    )
    await expect(failed).to_contain_text("已认证 3 / 4")


async def test_capability_cards_do_not_render_null_placeholders(console_page):
    page, url = console_page
    await mock_records(page, "/mcps", [service(0)], [])

    async def summaries(route):
        kind = parse_qs(urlparse(route.request.url).query)["kind"][0]
        await route.fulfill(json={
            "items": [{"name": kind, "uri": "dbx://notes", "uriTemplate": "dbx://{id}"}],
            "capability_counts": {"tools": 2, "resources": 1, "prompts": 4, "templates": 5},
            "total": 1, "resource_counts": {"total": 1, "ordinary": 1, "skills": 0},
        })

    await page.route("**/api/v1/mcps/row-0/capabilities?*", summaries)
    await page.goto(url + "/#/mcps")
    await page.get_by_role("button", name="能力/测试", exact=True).click()
    dialog = page.locator("dialog .capability-browser")
    for label, kind in (("工具", "tools"), ("资源", "resources"), ("提示词", "prompts"), ("资源模板", "templates")):
        await dialog.get_by_role("tab", name=label, exact=True).click()
        await expect(dialog.locator(".capability-name")).to_have_text(kind)
        await expect(dialog.locator(".capability-tabs .capability-quantity")).to_have_text(["2", "1", "4", "5"])
        await expect(dialog.locator(".capability-card")).not_to_contain_text("null")


async def test_resource_only_badge_and_unverified_preview(console_page):
    page, url = console_page
    await mock_records(page, "/mcps", [service(0)], [])
    root = "**/api/v1/mcps/row-0"
    entry = {"name": "diagram", "uri": "skill://design/diagram/SKILL.md", "resource_only": True}

    async def summaries(route):
        kind = parse_qs(urlparse(route.request.url).query)["kind"][0]
        items = [entry] if kind == "skills" else []
        await route.fulfill(json={
            "items": items, "total": len(items), "skill_status": "resource_only",
            "resource_counts": {"total": 1, "ordinary": 0, "skills": 1},
        })

    await page.route(root + "/capabilities?*", summaries)
    await page.route(root + "/capabilities/resources/**", lambda route: route.fulfill(json=entry))
    await page.route(root + "/skill-preview", lambda route: route.fulfill(json={
        "text": "# Diagram", "verified": False, "truncated": False,
    }))
    await page.goto(url + "/#/mcps")
    await page.get_by_role("button", name="能力/测试", exact=True).click()
    dialog = page.locator("dialog .capability-browser")
    await dialog.get_by_role("tab", name="资源", exact=True).click()
    badge = dialog.get_by_text("资源型", exact=True)
    await badge.focus()
    assert "无原生技能清单" in await badge.evaluate("n => getComputedStyle(n, '::after').content")
    await dialog.get_by_role("button", name="查看完整定义").click()
    await expect(dialog.locator(".capability-definition")).to_contain_text(entry["uri"])
    await dialog.get_by_role("button", name="读取 SKILL.md").click()
    await expect(dialog.locator(".skill-preview")).to_contain_text("未校验")
    await expect(dialog.locator(".skill-preview")).to_contain_text("# Diagram")
    await expect(dialog.locator(".capability-card")).not_to_contain_text("undefined")


async def test_profile_scroll_width_follows_current_page_actions(console_page):
    page, url = console_page
    rows = [{**service(index), "sort_index": index + 1} for index in range(11)]
    await mock_records(page, "/mcps", rows, [])

    async def credentials(route):
        items = [{
            "id": "row-10", "required": True, "isolation": "user", "auth_type": "oauth",
            "config_isolation": "user", "action": "authorize", "state": "pending_authorization",
        }] if "row-10" in route.request.post_data_json["ids"] else []
        await route.fulfill(json={"items": items})

    await page.route("**/api/v1/mcps/credentials/status-batch", credentials)
    await page.set_viewport_size({"width": 900, "height": 740})
    await page.goto(url + "/#/profile?services_size=10")
    services = page.get_by_role("region", name="服务列表")
    scroller = services.locator(".table-scroll")
    await expect(services.get_by_role("button", name="查看能力")).to_have_count(10)
    assert await scroller.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    counts = services.locator(".credential-service").first.locator(".capability-summary > span")
    vertical_positions = await counts.evaluate_all("nodes => nodes.map(node => node.getBoundingClientRect().top)")
    assert len(vertical_positions) == 4 and vertical_positions == sorted(set(vertical_positions))

    await page.set_viewport_size({"width": 390, "height": 844})
    assert await scroller.evaluate("node => node.scrollWidth > node.clientWidth")
    await scroller.evaluate("node => node.scrollLeft = node.scrollWidth")
    available = services.get_by_role("button", name="查看能力").first
    right_gap = await available.evaluate("node => node.closest('.table-scroll').getBoundingClientRect().right"
                                         " - node.getBoundingClientRect().right")
    assert 0 <= right_gap <= 18, right_gap

    await page.set_viewport_size({"width": 900, "height": 740})
    await services.get_by_role("button", name="下一页", exact=True).click()
    await expect(services.get_by_role("button", name="OAuth 配置")).to_be_visible()
    sizes = await scroller.evaluate("node => [node.scrollWidth, node.clientWidth]")
    assert sizes[0] > sizes[1], sizes
    await scroller.evaluate("node => node.scrollLeft = node.scrollWidth")
    await expect(services.get_by_role("button", name="授权", exact=True)).to_be_in_viewport()

    await services.get_by_role("button", name="上一页", exact=True).click()
    await expect(services.get_by_role("button", name="查看能力")).to_have_count(10)
    assert await scroller.evaluate("node => node.scrollWidth <= node.clientWidth + 1 && node.scrollLeft === 0")


async def test_console_service_sort_and_profile_pagination(console_page, running_gateway):  # noqa: F811
    from mcp_manager.database import McpServer

    page, url = console_page
    app, _, _, _, _ = running_gateway
    description = "A readable service description " * 12 + "end of the description."
    async with app.state.db.locked() as session:
        for index in range(12):
            session.add(McpServer(
                slug=f"sort-{index:02}", name=f"Sort {index:02}",
                description=description if index != 7 else "Short description",
                transport="stdio", mode="lazy", config=app.state.catalog.seal({"command": "never"}),
            ))
            await session.flush()

    async def assert_description_clamped(description):
        visible, total, line_height = await description.evaluate("""node => [
            node.clientHeight, node.scrollHeight, parseFloat(getComputedStyle(node).lineHeight)
        ]""")
        assert 2 * line_height < visible <= 3 * line_height + 1
        assert total > visible

    async def assert_centered_controls(row, count):
        offsets, input_width = await row.evaluate("""row => {
            const center = node => {
                const {top, height} = node.getBoundingClientRect();
                return top + height / 2;
            };
            const controls = row.querySelectorAll('input[type="checkbox"], [data-service-sort-handle], [data-service-position]');
            return [Array.from(controls, node => Math.abs(center(node) - center(row))),
                row.querySelector('[data-service-position]').getBoundingClientRect().width];
        }""")
        assert len(offsets) == count and max(offsets) <= 1, offsets
        assert input_width <= 40

    async def uniform_row_height(rows, expected=None):
        heights = await rows.evaluate_all("nodes => nodes.map(node => node.getBoundingClientRect().height)")
        assert len(heights) > 1 and max(heights) - min(heights) <= 1, heights
        if expected is not None:
            assert abs(heights[0] - expected) <= 1, heights
        return heights[0]

    async def horizontal_drag(scroller, target, *, touch=False):
        await scroller.evaluate("node => node.scrollLeft = 0")
        await target.scroll_into_view_if_needed()
        box = await target.bounding_box()
        x = min(box["x"] + box["width"] / 2, page.viewport_size["width"] - 20)
        y = box["y"] + box["height"] / 2
        if touch:
            cdp = await page.context.new_cdp_session(page)
            await cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            for delta in range(20, 141, 20):
                await cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x - delta, "y": y}]})
            await cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            await cdp.detach()
        else:
            await page.mouse.move(x, y)
            await page.mouse.down()
            await page.mouse.move(x - 140, y, steps=8)
            await page.mouse.up()
        await page.wait_for_function("node => node.scrollLeft > 20", arg=await scroller.element_handle(), timeout=4000)
        await scroller.evaluate("node => node.scrollLeft = 0")

    async def drag(name, target, *, touch=False):
        source = page.get_by_title(f"拖动排序 Sort {name}").first
        destination = page.get_by_title(f"拖动排序 Sort {target}").first
        await source.scroll_into_view_if_needed()
        await destination.scroll_into_view_if_needed()
        a, b = await source.bounding_box(), await destination.bounding_box()
        start = {"x": a["x"] + a["width"] / 2, "y": a["y"] + a["height"] / 2}
        end = {"x": b["x"] + b["width"] / 2, "y": b["y"] + b["height"] / 2}
        path = "/me/mcp-order" if touch else "/mcps/order"
        async with page.expect_response(lambda res: res.url.endswith(path) and res.request.method == "PATCH") as saved:
            if touch:
                cdp = await page.context.new_cdp_session(page)
                await cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [start]})
                await cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [end]})
                await cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                await cdp.detach()
            else:
                await page.mouse.move(start["x"], start["y"])
                await page.mouse.down()
                await page.mouse.move(end["x"], end["y"], steps=8)
                await page.mouse.up()
        assert (await saved.value).ok

    clipboard = """() => {
        window.copiedNames = [];
        const schedule = window.setTimeout;
        window.setTimeout = (fn, ms, ...args) => {
            if (document.querySelector('#toast.show')?.textContent.startsWith('已复制服务名称'))
                window.copyDelay ??= ms;
            return schedule(fn, ms, ...args);
        };
        Object.defineProperty(navigator, "clipboard", {configurable: true, value: {
            writeText: async name => window.copiedNames.push(name)
        }});
    }"""
    await page.evaluate(clipboard)
    await page.goto(url + "/#/mcps?page_size=10")
    position = page.get_by_role("spinbutton", name="Sort 11 的全局序号", exact=True)
    await expect(position).to_have_value("1")
    admin_rows = page.locator(".service-table tbody tr")
    await assert_centered_controls(admin_rows.first, 3)
    assert await admin_rows.first.locator("td").evaluate_all(
        "cells => cells.every(cell => getComputedStyle(cell).verticalAlign === 'middle')"
    )
    desktop_height = await uniform_row_height(admin_rows)
    visible_description = page.get_by_text(description.strip(), exact=True).first
    await expect(visible_description).to_be_visible()
    await assert_description_clamped(visible_description)
    await visible_description.hover()
    await expect(page.get_by_role("button", name="查看 Sort 11 的完整描述")).to_have_attribute("title", description)
    await drag("10", "11")
    await expect(position).to_have_value("2")
    async with page.expect_response(lambda res: res.url.endswith("/mcps/order") and res.request.method == "PATCH") as saved:
        await position.fill("12")
        await position.press("Enter")
    assert (await saved.value).ok
    await expect(position).to_have_count(0)

    admin_scroll = page.locator(".service-table .table-scroll")
    await page.set_viewport_size({"width": 900, "height": 740})
    await uniform_row_height(admin_rows, desktop_height)
    name = admin_rows.first.get_by_role("button", name="复制服务名称 Sort 10", exact=True)
    await horizontal_drag(admin_scroll, name)
    assert await page.evaluate("window.copiedNames") == []
    await name.click()
    await expect(page.locator("#toast")).to_contain_text("已复制")
    assert await page.evaluate("window.copiedNames") == ["Sort 10"]
    assert await page.evaluate("window.copyDelay") == 3000
    await horizontal_drag(admin_scroll, admin_rows.first.locator(".service-description"))
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.evaluate("async () => (await import('/shell/shell-controls.js')).setTheme('dark')")
    await expect(page.locator("body.dark")).to_be_visible()
    await uniform_row_height(admin_rows, desktop_height)
    await assert_centered_controls(admin_rows.first, 3)
    assert await page.locator("body").evaluate("node => node.scrollWidth <= innerWidth")
    await page.goto(url + "/#/profile")
    services = page.get_by_role("region", name="服务列表")
    await services.get_by_label("每页条数").select_option("10")
    await services.get_by_label("跳转页码").fill("2")
    await services.get_by_role("button", name="跳转", exact=True).click()
    await expect(services.get_by_role("spinbutton", name="Sort 11 的全局序号")).to_have_value("12")
    await services.get_by_role("button", name="上一页", exact=True).click()
    await drag("09", "10", touch=True)
    await expect(services.get_by_role("spinbutton", name="Sort 09 的全局序号")).to_have_value("1")
    await page.reload()
    await expect(services.get_by_role("spinbutton", name="Sort 09 的全局序号")).to_have_value("1")
    profile_rows = services.locator(".credential-service")
    mobile_height = await uniform_row_height(profile_rows)
    await assert_centered_controls(profile_rows.first, 2)
    await page.evaluate(clipboard)
    await horizontal_drag(services.locator(".table-scroll"), profile_rows.first.locator("strong"), touch=True)
    assert await page.evaluate("window.copiedNames") == []
    name = profile_rows.first.get_by_role("button", name="复制服务名称 Sort 09", exact=True)
    await name.click()
    await expect(page.locator("#toast")).to_contain_text("已复制")
    assert await page.evaluate("window.copiedNames") == ["Sort 09"]
    assert await page.evaluate("window.copyDelay") == 3000
    await assert_description_clamped(services.locator(".service-description").first)
    assert await page.locator("body").evaluate("node => node.scrollWidth <= innerWidth")
    await services.get_by_role("button", name="查看 Sort 09 的完整描述").click()
    details = page.get_by_role("dialog", name="Sort 09 · 服务描述")
    await expect(details.locator(".service-description-full")).to_have_text(description)
    await details.get_by_role("button", name="关闭").click()
    await page.set_viewport_size({"width": 1440, "height": 900})
    await uniform_row_height(profile_rows, mobile_height)
    await assert_centered_controls(profile_rows.first, 2)
