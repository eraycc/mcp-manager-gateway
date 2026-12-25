# 参与开发

## 环境

Python 由 uv 管理：

~~~console
uv sync --frozen --group dev
uv run mmg --version
~~~

运行 Python 模块、测试和工具时使用 `uv run`。

## 目录

- `src/mcp_manager/`：后端与运行时；
- `src/mcp_manager/static/`：Web 前端；
- `src/mcp_manager/migrations/`：数据库迁移；
- `tests/`：自动化测试；
- `wiki/`：公开文档；
- `AGENTS.md`：Agent 使用与仓库协作约束。

公开文档只写稳定功能和通用示例，不加入开发现场、个人路径、真实凭据或内部过程记录。

### 后端结构

定位问题和扩展功能时，可按[模块边界与维护路径](module-layout.md)查找业务入口、依赖方向及对应测试。

`src/mcp_manager/` 的 `app.py`、`cli.py` 和 `server.py` 负责组装应用与启动服务。配置、数据库、数据类型、诊断、分页、跨域、版本和环境检查留在顶层。新增功能按职责进入下列目录。

| 子包 | 职责 |
| --- | --- |
| `core/` | 只依赖标准库的异常、服务定义、文件引用和支持取消的阻塞调用 |
| `identity/` | 用户、会话和访问令牌 |
| `identity_providers/` | 第三方登录、账号绑定、首次建号与身份平台配置 |
| `mcp_oauth/` | MCP 客户端发现、授权同意、令牌家族与授权管理 |
| `upstream_oauth/` | MMG 作为客户端连接上游 MCP 时的授权与凭据 |
| `gateway/` | MCP 入口、运行时、租约与资源发现 |
| `protocol/` | 传输插件、工具请求头、模式验证、提示词和技能协议 |
| `catalog/` | 能力目录、清单、导入与操作回执 |
| `network/` | 出站网络、代理与证书 |
| `search/` | 向量检索与工具索引 |
| `storage/` | 文件、派生索引、备份与存储策略 |
| `persistence/` | ORM 注册基类、领域表映射、目录标识与查询预算 |
| `maintenance/` | 跨领域迁移、保留、清理和空间治理 |
| `bootstrap/` | 数据库初始化与工作目录迁移 |
| `api/` | 连接审计、凭据、向量与存储服务的 HTTP 路由 |
| `audit/` | 审计与日志 |
| `proposals/` | 提议、测试和审批 |
| `jobs/` | 后台任务 |
| `operations/` | 系统设置、更新与翻译 |

从定义模块直接导入符号。共享异常 `GatewayError` 位于 `core/errors.py`，服务规格 `ServerSpec` 位于 `core/services.py`。会话、令牌鉴权及写入前的授权复核由 `identity/access.py` 提供，业务模块无需导入登录路由。代理连接实现位于 `network/pinned_proxy.py`。传输实现位于 `protocol/transports.py`，插件注册组名仍为 `mcp_manager.transports`。

`tests/test_import_boundaries.py` 使用 Python 语法树检查包间导入。组合入口可以引用所有模块。领域包可以引用核心模块，禁止反向引用入口。跨领域引用和核心、迁移中的历史例外按模块对登记在 `tests/import_boundaries.txt`。删除依赖时同步移除记录。模块和包两层都必须保持单向依赖，函数内的延迟导入也会接受检查。

数据库连接由 `bootstrap/database.py` 的 `Database` 初始化。底层会话和设置读取位于 `database.py`，模型共享 `persistence/base.py` 的注册表。存储模块只操作数据，跨目录、向量和任务的清理流程由 `maintenance/` 调用。业务模块读取向量设置时使用 `search/embedding_config.py`，无需导入管理路由。

## 常用验证

~~~console
uv run pytest tests -q
node --test tests/frontend/core.test.mjs
uv build
git diff --check
git status --short
~~~

日常命令默认并行运行功能回归，长耗时性能与真实外部服务测试需显式选择。完整分组、按改动选测、串行调试、耗时报告及用例精简规则见[测试与验证](testing.md)。

先运行直接覆盖改动的定向测试，再根据风险扩大范围。不要把定向通过表述为日常全量或显式性能回归通过。

## 核心契约

修改时必须保持：

- 搜索目录不启动 `lazy` 服务；
- discovery 返回精确 `gateway_name` 和完整 `inputSchema`；
- 执行只按精确名称路由；
- 权限在目录、排队和派发阶段都正确检查；
- OAuth、缓存和实例按正确主体隔离；
- 结果未知的业务调用不自动重放；
- Windows 与 POSIX 平台行为明确；
- 数据库变化通过迁移脚本实现。

## 文档更新

用户可见行为变化时同时更新：

1. 根 `README.md` 与 `README.zh-CN.md` 的简明说明；
2. `wiki/` 中对应详细文档，并保持 README、Wiki 首页和专题文档之间可导航；
3. `AGENTS.md` 中影响 Agent 行为的硬规则；
4. CLI `--help` 或控制台提示。

所有相对链接必须在仓库中存在，示例凭据必须是明显占位符。
