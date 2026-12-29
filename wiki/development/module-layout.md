# 模块边界与维护路径

[Wiki 首页](../README.md) · [参与开发](contributing.md) · [测试与选测](testing.md)

## 按问题找到入口

下表的代码路径相对 `src/mcp_manager/`。测试镜像同一业务域。排查问题时先定位负责决策的模块，再沿调用链查看数据来源。

| 需求或现象 | 首选入口 | 相邻验证 |
| --- | --- | --- |
| 进程启动、装配路由、周期任务 | `app.py`，命令入口在 `cli.py`、`server.py` | `tests/test_import_boundaries.py`、启动相关测试 |
| 账号、会话、用户令牌与权限 | `identity/access.py`、`identity/identity.py` | `tests/backend/identity/` |
| 从其他网站登录 MMG | `identity_providers/flows.py`，身份映射在 `protocol.py` | `tests/backend/identity_providers/` |
| 客户端访问 MMG 的授权与解绑 | `mcp_oauth/authorize.py`、`tokens.py`、`management.py` | `tests/backend/mcp_oauth/`、`tests/backend/gateway/test_gateway.py` |
| MMG 连接外部 MCP 服务时重新授权 | `upstream_oauth/`，网络策略在 `network/` | `tests/backend/upstream_oauth/` |
| 工具列表、调用与租约 | `gateway/gateway.py`、`gateway/runtime.py`、`gateway/leases_api.py` | `tests/backend/gateway/` |
| 目录、导入、检索与向量 | `catalog/`、`search/` | 对应后端目录及目录契约 |
| 数据库结构和生命周期 | `persistence/`、`migrations/versions/`、`bootstrap/`、`maintenance/` | `tests/backend/core/test_migration_matrix.py` |
| 控制台交互 | `static/app.js` 负责会话与装配，`static/shell/routes.js` 注册页面 | `tests/browser/`、`tests/frontend/` |

## 控制台前端

[中文入口](../../README.zh-CN.md) · [English](../../README.md)

仪表盘的六项统计随内容区宽度排成六列、三列或两列。总调用次数对管理员显示全站数据，对普通用户显示本人数据。「运行中服务」显示全站已有就绪实例的服务数，旁边以小字显示全站 MCP 服务总数。同一服务的多个实例只算一次，服务列表与操作权限不变。访问令牌、活跃租约、OAuth 客户端和绑定平台都只统计当前登录账号，管理员也一样。OAuth 客户端按本人令牌上的活跃授权去重，同一个客户端绑定多个令牌只计一次。绑定平台按个人资料中实际保留的第三方账号绑定计数，平台停用不影响计数，解绑后扣减。并发调用、排队、连接和服务总数在「调用结果」下方显示。

前端位于 `src/mcp_manager/static/`，使用浏览器原生 ES 模块。入口为 `index.html`、`app.js` 和 `styles.css`，无需构建前端资源。

| 要修改的内容 | 入口 |
| --- | --- |
| 侧栏分组、链接、图标、管理员可见性 | `shell/routes.js` |
| 折叠、窄屏抽屉、焦点和顶栏菜单 | `shell/layout.js`、`shell/shell-controls.js`、`shell/layout.css` |
| 主题、控件、表格、表单与弹窗 | `core/base.css`、`core/components.css`、`core/table.css`、`core/dom.js`、`core/forms.js` |
| 请求、分页、表格选择、后台任务 | `core/http.js`、`core/pagination.js`、`core/table.js`、`core/jobs.js` |
| 指标、趋势和最近调用 | `features/dashboard.js`、`features/dashboard.css`，数据来自 `GET /api/v1/dashboard` |
| 服务列表、编辑、凭据、能力和审批 | `features/services/` 下的 `list.js`、`editor.js`、`credentials.js`、`capability-browser.js` 和 `proposals.js` |
| 用户、令牌、个人资料和登录 | `features/access/`、`features/profile/`、`features/identity/`、`features/oauth/` |
| 连接、日志和设置 | `features/leases.js`、`features/logs/`、`features/settings/` |

新增页面时，在对应的功能目录导出 `async function mount(main, signal, context)`，在 `shell/routes.js` 注册唯一的 `key`、标题 `label`、图标 `symbol`、分组 `section` 和 `mount`。管理员页面设置 `adminOnly: true`，服务端仍需独立校验权限。页面请求传递 `signal`，离开时清理轮询。专用样式与功能放在一起，在 `styles.css` 引用。

新增操作按钮时，在当前页面使用 `button`，表格行操作和批量操作分别使用 `tablePage` 的 `rowActions` 和 `bulk`。需要确认时用 `ask` 或 `formAction`。公共组件通过参数接收回调，避免反向导入页面和会话入口。运行 [Node 与浏览器测试](testing.md)，检查折叠、窄屏、深色模式和不同角色下的访问。

## 保持依赖单向

1. 在组合入口装配路由、服务或回调。例如，第三方登录平台列表经 `app.state.login_providers` 提供给登录页，基础身份模块无需导入第三方登录路由。
2. 不依赖框架和数据库的通用定义放在 `core/`。需要配置或 HTTP 语义的 OAuth 公共校验放在 `identity/oauth_common.py`。业务授权流程仍由各自模块负责。
3. ORM 表通过 `persistence/base.py` 的注册表接入，`database.py` 负责注册。使用显式迁移，保留从旧版本升级的验证数据。SQLite 上重建被引用表前要检查外键级联。
4. 只有实际需要的跨包依赖才登记在 `tests/import_boundaries.txt`。测试会同时检查过期记录、模块环和包环。把 import 移进函数仍会被检查。
5. 新传输沿用 [传输插件](transport-plugins.md) 的 entry point。身份平台模板与传输插件各有自己的扩展入口。

## 示例：新增一个身份平台

先尝试[自定义平台](../guides/third-party-login.md)。普通 OAuth 授权码或 OIDC 平台通常只需填写端点、范围、映射和准入条件。需要内置支持时，在 `identity_providers/platforms.py` 定义模板，经新迁移提供默认关闭的种子行。处理平台特有的换码或用户信息格式时，保留 `flows.py` 对浏览器、会话、平台版本和时效的统一复核。新增测试使用模拟响应验证成功、拒绝、重放与用户隔离。

## 示例：更改权限或令牌

先验证令牌持有人、有效范围、禁用状态与到期时间。检查普通 Bearer 和 OAuth 授权两条路径，分别覆盖权限缩小、令牌轮换、单项解绑和其他客户端不受影响。不要把客户端的授权范围永久复制到服务权限中。调用前需按当前状态复核。

## 日常开发验证

~~~console
uv run pytest -q -n 0 tests/test_import_boundaries.py
uv run pytest -q tests/backend/identity_providers tests/backend/mcp_oauth
uv run pytest -q tests/browser/test_browser_profile_settings.py::test_provider_console_and_registration
uv run pytest -q tests/browser/test_browser_profile_settings.py::test_mcp_oauth_consent_after_login
~~~

新增测试同步维护 `tests/suite_manifest.py` 中的业务域、测试层及跨文件夹具依赖。对授权、数据库或核心配置的改动，智能选测可能扩大到日常回归。需要限制耗时时直接指定测试文件或节点。详见[测试与选测](testing.md)。
