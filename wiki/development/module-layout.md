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
| 控制台交互 | `static/app.js` 负责路由与装配，各功能使用独立 ES 模块 | `tests/browser/`、`tests/frontend/` |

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
