# AGENTS.md

本文件面向**修改本仓库**的自动化 Agent。MMG 的网关使用指南（工具发现/调用/迁移/提议/审批边界）已移入 `SKILL/mmg/SKILL.md`，使用 MMG 网关的 Agent 请先加载该 skill。

## 1. 项目心智模型

MMG 是 MCP 网关，不是工具本身。

- 客户端只连接 MMG；
- MMG 保存下游 MCP 配置、权限和能力目录；
- 搜索目录不会启动 `lazy` 服务；
- `gateway_call` 才会按需启动并执行目标工具；
- Agent 可以提交 MCP 提议，但不能绕过人类审批直接创建服务；
- 服务批准后会进入网关目录，客户端通常不需要重启。

除非当前会话确实提供 `gateway_*` 工具，否则不要假设已经连接到 MMG。

## 2. 修改本仓库

### 运行环境

- Python 由 `uv` 管理；
- 运行 Python、测试或项目命令时使用 `uv run ...`；
- 不直接调用系统 `python`；
- 只修改任务范围内的文件，不覆盖用户已有改动。

常用命令：

~~~console
uv sync --frozen --group dev
uv run mmg --version
uv run pytest -q
uv run pytest -q --suite quick
uv run pytest -q --suite performance
node --test tests/frontend/core.test.mjs
uv build
~~~

### 测试选择与耗时

- `uv run pytest -q` 是日常功能回归，包含浏览器和安全边界测试，默认最多 4 个 worker；`-n 0` 串行调试，显式 `-n N` 优先。
- 长耗时压力测试标为 `performance`，默认排除；只有显式 `--suite performance`、`--run-performance`、正向 `-m performance` 或指定对应文件/节点才运行。性能集默认串行。
- 真实外部服务测试标为 `live`，需显式选择且仍需原有凭据/环境开关；`--suite all` 不隐式运行 live。
- `--suite quick/backend/browser`、`--domain <name>` 和 `--changed-from <GIT_REF>` 可做定向验证。未知源码或基础授权/配置/数据库/运行时改动应保守扩大到日常回归。
- 分类维护在 `tests/suite_manifest.py`，不得仅按文件名中的 capacity/scale/browser 排除测试。新增未分类测试默认进入 integration，并覆盖所有业务域，避免漏测。
- 可选 TestScope 的记录与增量命令见 `wiki/development/testing.md`。smart 结果仅为增量验证。默认命令不得隐式缩小覆盖范围。
- 每次运行保存 setup/call/teardown JSON 耗时报告；默认路径为 `.pytest_cache/d/mmg/timings.json`，可用 `--timing-report <PATH>` 保留独立报告。
- 用例合并、删除和缩小数据须列明保留的断言、边界与替代位置；授权隔离、撤权竞态、未知结果不重放等关键回归不得因耗时直接删除。
- 分组及完整命令详见 `wiki/development/testing.md`。报告必须区分定向、日常功能、性能、live 和数据库后端矩阵的验证结果。

### 代码边界

- 后端代码：`src/mcp_manager/`
- 前端：`src/mcp_manager/static/`
- 数据库迁移：`src/mcp_manager/migrations/`
- 测试：`tests/backend/<领域>/`、`tests/browser/`、`tests/deployment/`、`tests/live/`。共享夹具与选测策略保留在 `tests/`。移动文件后同步清单路径、夹具导入与 `pytest_plugins`。
- 公开文档：`wiki/`
- 用户入口文档：英文 `README.md`、中文 `README.zh-CN.md`

### 后端模块边界

- 组合入口为 `app.py`、`cli.py`、`server.py`。顶层仅另留 `__init__.py`、`about.py`、`config.py`、`cors.py`、`database.py`、`db_types.py`、`diagnostics.py`、`environment.py`、`paging.py`。
- `core/` 仅放多个领域共用的基础类型和独立函数，每个模块只依赖 Python 标准库。不要放入数据库、路由、运行时状态或业务编排。
- 新代码按职责放入领域包。身份与令牌用 `identity/`，上游服务认证用 `upstream_oauth/`，租约与运行时用 `gateway/`，传输和能力协议用 `protocol/`，能力目录与导入用 `catalog/`，检索与向量用 `search/`。
- 底层存储用 `storage/`，领域表映射用 `persistence/`，跨领域清理与迁移用 `maintenance/`，启动装配用 `bootstrap/`，跨域 HTTP 路由用 `api/`，审计与日志用 `audit/`，出站代理用 `network/`，提议审批用 `proposals/`，后台任务用 `jobs/`，设置与运维用 `operations/`。预留 `mcp_oauth/` 供下游授权，`identity_providers/` 供第三方账号登录。
- 领域不得依赖组合入口。模块与包均禁止导入环，包括延迟导入。核心与迁移只能使用核心和持久化定义。已有例外和跨领域依赖按模块对记录在 `tests/import_boundaries.txt`，只减不增。新增顶层文件或确需调整边界时须单独说明理由并审查。
- 移动模块时同步检查相对导入、字符串引用、测试选集、包资源、迁移及文档路径。保持入口和插件组名稳定，不留旧路径转发。运行 `uv run pytest -q tests/test_import_boundaries.py`。

### 公开文档规则

- 对外文档只写稳定功能和通用示例；
- 不链接未公开的开发过程目录；
- 不包含个人用户名、真实本机路径、真实 Token、密钥或内部环境描述；
- 路径、域名和凭据统一使用明显占位符；
- 用户可见行为变化时同步更新 `README.md`、`README.zh-CN.md` 与 `wiki/`，并保持三者互链。

### 实现原则

- 保持授权、缓存和运行实例按正确用户/服务/会话作用域隔离；
- 凭据与授权失败应 fail closed；
- 搜索和目录操作不得意外启动 `lazy` 下游；
- 不破坏精确 `gateway_name`、完整 `inputSchema` 和稳定分页契约；
- 新增传输实现应遵守 `mcp_manager.transports` entry point 约定；
- 数据库变更必须通过迁移脚本，不在启动路径临时修改表结构；
- Windows 与 POSIX 行为都要考虑，POSIX 语义不能只用 `sys.platform == "linux"` 判断。

### 验证与报告

按风险选择最小但真实的验证：

1. 先运行直接覆盖改动的测试；
2. 再运行相邻模块测试；
3. 文档变更检查链接、命令、包构建和 Markdown；
4. 不把定向测试通过描述成全量回归通过；
5. 报告运行了什么、结果如何，以及未运行什么。

提交前至少检查：

~~~console
git diff --check
git status --short
~~~

本仓库的用户价值优先级是：减少 Agent 启动和上下文成本、实现渐进式发现与懒启动、让一次配置可被多个 Agent 长期复用，同时保留人类对权限、隔离、测试和批准的最终控制权。
