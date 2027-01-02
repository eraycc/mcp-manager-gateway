# MCP Manager Gateway

[![PyPI version](https://img.shields.io/pypi/v/mcp-manager-gateway?label=PyPI)](https://pypi.org/project/mcp-manager-gateway/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-manager-gateway?label=Python)](https://pypi.org/project/mcp-manager-gateway/)
[![License](https://img.shields.io/github/license/eraycc/mcp-manager-gateway?label=License)](https://github.com/eraycc/mcp-manager-gateway/blob/master/LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/eraycc/mcp-manager-gateway?label=Release)](https://github.com/eraycc/mcp-manager-gateway/releases)

[![Docker Hub](https://img.shields.io/docker/v/eraycc/mcp-manager-gateway?label=Docker%20Hub)](https://hub.docker.com/r/eraycc/mcp-manager-gateway)
[![GHCR](https://img.shields.io/badge/GHCR-eraycc%2Fmcp--manager--gateway-blue)](https://ghcr.io/eraycc/mcp-manager-gateway)

[English](README.md) · [Wiki](wiki/README.md)

![MMG 控制台首页](wiki/demo/mmg-dashboard.png)

MCP Manager Gateway（MMG）是一个自托管的 MCP 网关，统一接入你已有的 MCP 服务。每套服务只配置一次，Codex、Claude、DSH 等各类 Agent 都只需连接同一个 `/mcp` 端点。Agent 从缓存目录按需查找工具，`lazy` 服务只在第一次真实调用时才启动。

![MMG 操作演示](wiki/demo/mmg-demo.gif)

系统设置按需加载各个分类。管理员可在系统设置的[通知管理](wiki/operations/notifications.md)中配置多渠道推送、事件筛选、消息模板和自动重试，管理历史策略，分别查看事件状态、各渠道的发送原文与投递结果。模板编辑器按事件列出可用变量、说明和示例值，点击即可插入标题或正文。所有事件默认关闭，可在各事件标题右侧勾选「启用通知」。

[控制台仪表盘](wiki/development/module-layout.md#控制台前端)展示总调用次数、运行中服务、访问令牌、活跃租约、OAuth 客户端和绑定平台。总调用次数对管理员显示全站数据，对普通用户显示本人数据。运行中服务显示全站运行数和 MCP 服务总数。其余四项只统计本人，管理员也一样。同一客户端在本人的多个令牌上有有效授权时只计一次。已绑定的平台停用后仍计入，解绑后移除。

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

在 `gateway_search_mcps` 中，`lazy` 服务的目录可以是 `ready`，进程仍为 `stopped`，调用工具时可按需启动。健康条目省略故障诊断字段。使用缓存工具前请留意 `cache_stale`。简单工具可能没有调用模板，请按完整 `inputSchema` 构造参数。详见[网关返回字段](wiki/reference/gateway-tools.md)。

### Skills over MCP（Beta）

**调用日志**统一展示工具调用和资源读取。原生协议与 `gateway_read_resource` 都会记录服务、资源类型、名称、URL 和响应摘要，可按入口、结果和错误码等条件筛选。资源读取日志不保存正文或提示词参数值。[查看调用日志指南](wiki/guides/call-logs.md)

MMG 聚合上游原生技能、可生成完整清单的资源型技能和内置 [MMG 使用指南](SKILL/mmg/SKILL.md)。升级后请刷新发现缓存。客户端可用 `skills/list` 发现技能，启用资源工具后也可用 `gateway_search_resources` 检索 `{"kind":"skill"}`。详见[来源标签、配置和客户端排障](wiki/guides/skills-over-mcp.md)。

### MCP Apps 和用户交互

交互组件需要使用原生模式令牌和支持 Apps 的宿主。升级后请刷新目标服务的能力目录。MMG 将 UI 资源路由到获准访问的服务，宿主负责渲染和征询用户。原生工具和 `gateway_call` 均可转发多轮交互。详见[客户端能力与兼容范围](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/mcp-interactions.md)。

### OAuth

OAuth 保留预注册、CIMD 和 DCR。自动发现授权服务器元数据时要求声明 PKCE S256。新表单可选择是否为后台刷新申请离线访问。[OAuth 设置](wiki/guides/oauth.md)

**登录会话**支持管理员在「用户管理 → 会话」查看登录时间、IP 和 UA，跨页撤销或永久删除选中会话，也可一次清理多名用户的失效记录。[登录会话管理](wiki/guides/interface-translation-and-updates.md#登录会话批量管理)

**第三方账号登录**支持 GitHub、LinuxDO、Discord、Telegram、微信网站扫码、OpenID Connect 和自定义 OAuth 平台。在「系统设置 → 第三方登录」配置平台。内网可使用浏览器能访问且平台接受的 HTTP 或 HTTPS 回调地址，推荐 HTTPS。登录和注册独立控制，默认关闭。已有用户可在个人资料中绑定。[接入与账号恢复](wiki/guides/third-party-login.md) · [模块边界与维护路径](wiki/development/module-layout.md)

**MCP 客户端登录**默认关闭。在「系统设置 → MCP OAuth 认证」启用。默认允许本机和局域网访问，同机可直接使用 `http://127.0.0.1:8765/oauth/mcp`。局域网请配置私网 IP 和 `PUBLIC_URL`，仅在可信网络使用 HTTP。关闭本地访问后仅允许远程 HTTPS。OAuth 客户端连接独立的 `/oauth/mcp` 地址，与 `/mcp` 的令牌/匿名访问互不影响，可同时开启。公网部署需确认反向代理与防火墙放行 `/.well-known/` 发现地址。打开「个人资料 → 连接 MCP 客户端 → OAuth MCP 认证」复制接入地址，在 Agent 客户端选择 OAuth。授权时绑定本人的访问令牌，没有可用令牌可当场创建，无需向客户端粘贴令牌明文。修改权限即时生效，在访问令牌页可单独解绑。关闭总开关将撤销全部授权。[客户端登录指南、Codex 与预置文档管理](wiki/guides/mcp-oauth.md) · [增量测试](wiki/development/testing.md)

### 备份

`migrate-db` 需要空目标库。系统自动创建且未修改的六个登录平台预设不影响迁移。备份或迁移时一起保留 `DATA_DIR`、数据库、MMG 主目录的 `.env` 和原密钥。密钥默认保存在 `secret.key` 文件中；若你显式配置了 `SECRET_KEY` 环境变量，则保留该值。缺少原密钥将无法解密已有的加密凭据。 [备份与迁移指南](wiki/operations/backup-and-migration.md)

### 升级

`mmg upgrade` 只迁移数据库 Schema。软件包本身用原安装工具更新，uv 用户可运行 `uv tool upgrade mcp-manager-gateway`。 [CLI 参考](wiki/reference/cli.md)

## 文档

- **安全与权限** · 调用返回 `outcome_unknown` 时，操作可能已在下游生效。重试前先核对结果，MMG 不会自动重放写操作。 [安全模型](wiki/security/security-model.md)
- **迁移已有 MCP** · 直接导入配置，或让 Agent 批量提交审批。 [迁移指南](wiki/guides/migrate-mcps.md)
- **服务管理** · 运行策略、实例隔离和个人凭据。 [服务管理](wiki/guides/manage-services.md) · [OAuth](wiki/guides/oauth.md)
- **部署** · HTTPS、CDN 访客 IP、数据库和版本升级。 [部署与升级](wiki/operations/deployment-and-upgrades.md) · [SQLite 与 MySQL](wiki/database-deployment.md)
- [常见问题](wiki/troubleshooting/common-issues.md) · [参与开发](wiki/development/contributing.md) · [完整 Wiki](wiki/README.md)

Copyright 2026 eraycc。采用 [GNU Affero General Public License v3.0](LICENSE)。
