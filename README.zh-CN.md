# MCP Manager Gateway

[![PyPI version](https://img.shields.io/pypi/v/mcp-manager-gateway?label=PyPI)](https://pypi.org/project/mcp-manager-gateway/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-manager-gateway?label=Python)](https://pypi.org/project/mcp-manager-gateway/)
[![License](https://img.shields.io/github/license/eraycc/mcp-manager-gateway?label=License)](https://github.com/eraycc/mcp-manager-gateway/blob/master/LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/eraycc/mcp-manager-gateway?label=Release)](https://github.com/eraycc/mcp-manager-gateway/releases)

[![Docker Hub](https://img.shields.io/docker/v/eraycc/mcp-manager-gateway?label=Docker%20Hub)](https://hub.docker.com/r/eraycc/mcp-manager-gateway)
[![GHCR](https://img.shields.io/badge/GHCR-eraycc%2Fmcp--manager--gateway-blue)](https://ghcr.io/eraycc/mcp-manager-gateway)

[English](README.md) · [Wiki](wiki/README.md)

MCP Manager Gateway（MMG）是一个自托管的 MCP 网关，统一接入你已有的 MCP 服务。每套服务只配置一次，Codex、Claude、DSH 等各类 Agent 都只需连接同一个 `/mcp` 端点。Agent 从缓存目录按需查找工具，`lazy` 服务只在第一次真实调用时才启动。

![MMG 控制台首页](wiki/demo/mmg-dashboard.png)

![MMG 操作演示](wiki/demo/mmg-demo.gif)

## 为什么用 MMG

| 你要什么 | MMG 怎么做 |
| --- | --- |
| **减少 Agent 的启动开销** | Agent 可以搜索缓存目录，按需获取工具的参数定义。服务再多，也无需在启动时把所有工具定义加载进上下文。 |
| **按需要运行 MCP** | 默认 `lazy`，第一次实际调用才启动，目录搜索直接读取缓存。需要常驻可选 `eager`，暂时停用则选 `disabled`，阻止调用。 |
| **集中管理服务和权限** | 一套配置可在多个 Agent 间复用。在控制台按用户和令牌分配访问权限，并查看调用和审计记录。 |
| **为有状态的下游提供独立实例** | 默认 `service`，有权限的用户共享同一实例。`user` 为每位用户提供独立实例，`session` 为每个 stdio 会话提供独立实例。浏览器和已登录账号优先选用户或会话隔离。 |
| **由人审核 Agent 的提议** | 已授权的 Agent 可以批量提交现有 MCP 配置。提交后只进入审批队列，由管理员检查、测试并批准后，MMG 才创建服务。 |

Embedding 语义检索默认关闭。启用后，用搜索词和描述性目录元数据对已授权候选重排，下游凭据和工具调用参数不会进入 embedding 请求。 [渐进式发现与检索](wiki/concepts/progressive-discovery.md)

## 快速开始

### 启动 MMG

使用 Python 3.12 或更新版本。安装 uv 后运行以下命令。

~~~console
uv tool install mcp-manager-gateway
mmg
~~~

如果使用 Docker，可以直接运行发布镜像，并用数据卷保存配置和数据。首次启动会自动创建数据目录、配置文件、数据库和根密钥。

~~~sh
docker run -d --name mmg -p 127.0.0.1:8765:8765 -v mmg-data:/data eraycc/mcp-manager-gateway:latest
~~~

使用 pip、GHCR 或源码时，参见[安装指南](wiki/getting-started/installation.md)。

### 添加服务并连接 Agent

1. 打开 <http://127.0.0.1:8765> 注册。第一个账户为管理员，可以添加服务、设置运行策略、分配用户权限、创建令牌和查看审计记录。
2. 进入「MCP 服务」，添加一个服务或导入已有配置，再测试连接。
3. 创建可以访问该服务的令牌。默认的 **discovery（按需发现）** 模式只向 Agent 提供少量网关工具；**native（原生目录）** 模式直接公开该令牌有权访问的完整工具目录。选好后从个人资料复制客户端配置。

Streamable HTTP 客户端使用以下地址和 Bearer 请求头。

~~~text
URL: http://127.0.0.1:8765/mcp
Authorization: Bearer <MCP_MANAGER_TOKEN>
~~~

stdio 客户端可从个人资料复制桥接配置，也可以把令牌填入下面的命令。 [客户端配置指南](wiki/guides/connect-clients.md)

~~~console
mmg stdio --url http://127.0.0.1:8765 --token "YOUR_MCP_MANAGER_TOKEN"
~~~

让 Agent 在刚添加的服务里找一个工具，试一次只读调用。在发现模式下，Agent 用 `gateway_search_tools` 获取参数定义，再用 `gateway_call` 调用。 [首次使用指南](wiki/getting-started/quick-start.md)

### Skills over MCP（Beta）

连接网关后，即使还没有添加上游服务，也能读取内置的 [MMG 使用指南](SKILL/mmg/SKILL.md)（`skill://mmg/SKILL.md`）。添加服务并刷新发现缓存后，从「MCP 服务」或「个人资料 → 可访问的服务」打开能力目录。列表和弹窗顶级导航均显示工具、资源、提示词、资源模板四项总数。资源总数包含技能，点开「资源」即可分别查看「普通资源」和「技能资源」的数量和内容。「技能资源」包含所有 `skill://` 条目，索引和附件不计入技能入口数。同一服务内重复发布的主文件只计一次。两个列表均可点击服务名称复制完整名称，成功提示显示 3 秒。横向拖动仍可滚动列表。

- 标记「资源型」的技能由上游通过 `skill://…/SKILL.md` 资源提供。它们可通过资源工具检索和读取，无原生清单校验。
- 支持扩展的客户端可通过 HTTP 或 stdio 桥调用 `skills/list`、`skills/get` 和 `resources/read`。
- 同时开启「发布 MMG 使用指南」和「对外暴露原生资源」时，仅支持资源的客户端也能通过 `resources/list` 找到指南，再用 `resources/read` 读取。
- 启用资源工具的发现模式令牌可用 `gateway_search_resources` 搜索 `{"keyword":"mmg"}`，再按结果中的 `read_with` 读取。默认 `kind="all"` 包含技能，同一服务内重复的主文件只返回技能条目。只查技能入口用 `kind="skill"`，查资源文件用 `kind="resource"`。

「系统设置 → 工具检索 → [资源兼容](wiki/guides/embedded-resources.md)」中，「向 Agent 发布上游技能」控制上游技能，「发布 MMG 使用指南」单独控制内置指南。两项均默认开启。关闭上游技能发布后，Agent 也无法通过普通资源入口访问上游 `skill://` 条目和已登记的技能主文件。列表中的资源总数保持不变，弹窗内的「资源 → 技能资源」会标注「已停用」。MMG 按原生技能清单校验文件，Agent 客户端决定如何展示和加载。读取不会安装技能或授权执行脚本。[技能与缓存](wiki/concepts/progressive-discovery.md)

### OAuth

OAuth 保留预注册、CIMD 和 DCR。自动发现授权服务器元数据时要求声明 PKCE S256。新表单可选择是否为后台刷新申请离线访问。[OAuth 设置](wiki/guides/oauth.md)

### 备份

备份或迁移时一起保留 `DATA_DIR`、数据库、MMG 主目录的 `.env` 和原密钥。密钥默认保存在 `secret.key` 文件中；若你显式配置了 `SECRET_KEY` 环境变量，则保留该值。缺少原密钥将无法解密已有的加密凭据。 [备份与迁移指南](wiki/operations/backup-and-migration.md)

### 升级

`mmg upgrade` 只迁移数据库 Schema。软件包本身用原安装工具更新，uv 用户可运行 `uv tool upgrade mcp-manager-gateway`。 [CLI 参考](wiki/reference/cli.md)

## 文档

- **安全与权限** · 调用返回 `outcome_unknown` 时，操作可能已在下游生效。重试前先核对结果，MMG 不会自动重放写操作。 [安全模型](wiki/security/security-model.md)
- **迁移已有 MCP** · 直接导入配置，或让 Agent 批量提交审批。 [迁移指南](wiki/guides/migrate-mcps.md)
- **服务管理** · 运行策略、实例隔离和个人凭据。 [服务管理](wiki/guides/manage-services.md) · [OAuth](wiki/guides/oauth.md)
- **部署** · HTTPS、CDN 访客 IP、数据库和版本升级。 [部署与升级](wiki/operations/deployment-and-upgrades.md) · [SQLite 与 MySQL](wiki/database-deployment.md)
- [常见问题](wiki/troubleshooting/common-issues.md) · [参与开发](wiki/development/contributing.md) · [完整 Wiki](wiki/README.md)

Copyright 2026 eraycc。采用 [Apache License 2.0](LICENSE)。
