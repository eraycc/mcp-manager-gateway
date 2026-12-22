# Skills over MCP（Beta）

MMG 把多个已授权服务的技能合并到一个 MCP 连接。客户端负责决定是否展示、审批和加载远程技能。MMG 不会向客户端磁盘安装技能，也不会运行技能附带的脚本。

## 升级与验证

1. 升级并重启网关。对只通过资源提供技能的服务执行一次「刷新发现缓存」。旧目录不会在搜索时自动下载文件。
2. 在「MCP 服务」或个人资料的服务列表中，打开「能力目录 → 资源 → 技能资源」。服务和用户凭据决定可见范围。这里包括主文件、索引和附件，只有主文件可以成为独立技能。
3. 用支持 [Skills 扩展](https://skills.extensions.modelcontextprotocol.io/specification/beta/skills) 的客户端重新连接 HTTP 端点或 stdio 桥，检查初始化声明中的 `io.modelcontextprotocol/skills`。调用 `skills/list` 并跟随 `nextCursor`，用条目的完整 URI 调用 `skills/get`，再用 `resources/read` 读取主文件或清单内的附件。
4. 只有资源工具时，在访问令牌中开启「启用资源工具」，调用 `gateway_search_resources` 并传入 `{"kind":"skill","keyword":"*"}`。用返回的 `read_with` 读取。检索 `{"keyword":"mmg"}` 可定位内置指南，核对来源 `builtin:mmg`。

## 三个独立开关

「系统设置 → 工具检索 → 资源兼容」中的以下开关默认开启。

| 开关 | 开启 | 关闭 |
| --- | --- | --- |
| 对外暴露原生资源 | 发布上游资源、模板、提示词和会话临时资源目录，包含上游原有的技能文件 | 只隐藏这些目录。已授权的 `resources/read`、`prompts/get` 仍可用，已发布技能的正文和附件仍能读取 |
| 向 Agent 发布上游技能 | 通过 `skills/list` 和 `skills/get` 提供聚合技能 | 仅停止通过这两个方法提供上游技能。原始资源、已授权的读取与资源工具不受影响 |
| 发布 MMG 使用指南 | 独立将 `skill://mmg/SKILL.md` 加入两个目录和资源工具 | 从两个目录和资源工具移除，同时停止提供指南内容 |

例如，仅开启上游技能发布时，`resources/list` 为空，`skills/list` 仍包含合格的上游技能。仅开启指南时，两个目录都只有指南。两个技能发布开关都关闭时，新连接不再收到 Skills 扩展声明。已连接客户端可能需要重新连接。

令牌的「启用资源工具」单独控制发现模式的搜索和读取工具。隐藏目录与关闭工具都不会撤销服务权限。要阻止访问，需撤销服务授权或禁用服务。客户端已经获取的副本由客户端管理。

## 清单来源和完整性

「技能资源」中的标签表示上游来源，独立于 MMG 的发布开关。将鼠标移到标签上或用键盘聚焦，可查看对应协议。

| 标签 | 上游提供的入口 | 关闭上游技能发布、保留原生资源列表时 |
| --- | --- | --- |
| 扩展型 | 仅 `skills/list` | 该技能主文件不会自动加入资源列表 |
| 资源型 | 仅 `resources/list` | 文件仍在资源列表中。即使 MMG 成功生成技能清单，也保留单个资源型标签 |
| 扩展型、资源型 | 同一服务在两种协议中提供相同的主文件 URI | 文件仍在资源列表中。管理端显示一张卡片和两个标签，主文件只计一次 |

- **扩展型技能**沿用上游的名称、描述、文件大小和摘要。MMG 映射来源和 URI，避免同名服务或技能互相覆盖。同一授权目录内的同一主文件优先采用上游清单。原始资源仍可出现在 `resources/list` 中，默认混合搜索对同一入口只返回一次。
- **资源型技能**来自 `skill://…/SKILL.md`。刷新时，MMG 读取主文件与上游列出的同目录及子目录文件，校验 YAML 元数据，要求名称与目录匹配、描述有效。按原始字节生成大小及 SHA-256 摘要。无效主文件、附件缺失或文件超限时不发布残缺清单，原始资源仍保留。单个合成清单最多 512 个文件、合计 16 MiB。上游只列出部分文件时，网关无法推断未列出的附件。
- **动态技能**保留上游的 `resources="dynamic"`，没有固定摘要和文件清单。MMG 支持按技能入口读取主文件并检查元数据，资源工具返回 `verified=false`。网关不声明可选的目录读取能力。宿主可以拒绝加载动态技能，旧审批也不能保证后续内容一致。
- **索引和附件**仍是文件，不能单独变成技能。管理端的「资源型」标签说明来源。若工具返回 `resource_only: true`，表示只有资源，没有可校验的清单。

静态技能通过清单 URI 读取时会重新核对摘要、大小和主文件元数据。校验失败请刷新目录并重新确认内容。刷新资源型技能可能发出多次上游读取请求，受服务调用超时及发现预算限制。浏览、搜索与列举已缓存目录不会启动按需服务。详见[缓存与读取](../concepts/progressive-discovery.md#技能发现与读取)。

### 刷新有大量附件的服务时超时

启动超时（`startup_timeout`）控制建立连接和初始化。连接就绪后的目录采集、清单生成与入库受调用超时（`call_timeout`）约束。目录刷新耗时较长时，先核对失败阶段和错误码。只有出现明确的授权失败提示时才需要排查 OAuth。

MMG 优先复用上游原生清单。需要转换资源时，先校验主文件，再读取符合条件的附件。内置 MCP SDK 连接在一次刷新内最多并行读取 4 个文件，其他传输插件保持串行。每次刷新都会重新计算摘要，以识别 URI 和大小不变的内容更新。若上游响应较慢，确认是采集阶段超时后，可适当提高调用超时。

## 客户端支持与排障

以下按 2026 年 12 月公开资料整理。客户端版本、组织策略和登录方式都会影响结果。

| 客户端 | 使用入口和限制 |
| --- | --- |
| [Claude Code](https://code.claude.com/docs/en/mcp#use-skills-from-mcp-servers) | 直连 MCP 技能需要 2.1.331 或更高版本及受支持的模型和会话。终端用 `/skills` 查找，连接名为 `mmg` 时可用 `/mmg:mmg` 调用指南。每个服务器最多展示 100 个技能，聚合网关也作为一个服务器计数 |
| [MCP Inspector](https://github.com/modelcontextprotocol/inspector/blob/main/clients/cli/README.md) | CLI 可检查 `skills/list` 和 `skills/get`。用 `--verify` 检查文件摘要与元数据 |
| [mcpc](https://github.com/apify/mcpc/blob/main/docs/REFERENCE.md) | 连接后使用 `skills-list` 与 `skills-get` |
| [fast-agent](https://fast-agent.ai/mcp/skills-over-mcp/) | 用 `/skills registry` 查看服务提供的技能。仅在需要受信任的本地副本时使用 `/skills add` |
| [FLUJO](https://github.com/mario-andreschak/FLUJO/blob/main/docs/start-here/capabilities.md) | 项目将 MCP Skills 列为实验功能，检查当前版本和服务器配置 |
| [Codex](https://github.com/openai/codex/issues/48000)、Cursor、VS Code、Goose | 此处未确认各版本均会自动导入远程技能。先检查实际协议请求。仅看到资源列表时，可用已授权的资源工具。编辑器内的 Claude Code 扩展与编辑器自身的 MCP 客户端分开判断 |

### Claude Code 能看到工具却没有技能

先确认 MMG 已返回技能，再检查 [Claude Code 的可用条件](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)。使用 `/login` 登录的 Pro、Max、Ultra 个人方案通常可用。团队和企业账号需核对组织策略。云服务商还有独立的启用及端点要求。

自定义 `ANTHROPIC_BASE_URL`、`apiKeyHelper`、`ANTHROPIC_AUTH_TOKEN` 都在官方列出的不支持连接方式中。这里指 Claude Code 连接模型服务的方式，与把 MMG 配成 MCP 服务器的 URL、Bearer 令牌分属两条连接。若日志提示未收到组织策略，且客户端没有发出 `skills/list`，请先排查登录、模型和组织设置。修改 MMG 的资源列表开关不会改变该策略。

需要离线使用内置指南时，可以手动安装[受信任的本地副本](../../SKILL/README.md)。其更新和删除由用户管理。

[网关工具](../reference/gateway-tools.md) · [资源兼容](embedded-resources.md) · [Wiki](../README.md) · [中文首页](../../README.zh-CN.md) · [English README](../../README.md)
