# 网关工具参考

discovery Token 默认提供三个核心工具。资源与提议工具按 Token 权限额外启用。

工具列表保留简短用途和必要约束，参数说明各不超过 10 个英文词；每个工具的 `inputSchema.examples` 提供一条最小调用示例。下表均为工具参数，尖括号值必须替换为搜索返回的精确值；`gateway_call.arguments` 应根据实际下游 Schema 填写。

| 工具 | 最小参数示例 |
| --- | --- |
| `gateway_search_mcps` | `{"query":"files"}` |
| `gateway_search_tools` | `{"mcp":"<service-id>","tool":"<tool-name>"}` |
| `gateway_call` | `{"name":"<gateway_name>","arguments":{}}` |
| `gateway_search_resources` | `{"keyword":"config","kind":"resource"}` |
| `gateway_read_resource` | `{"uri":"<returned-uri>"}` |
| `gateway_mcp_proposals` | `{"name":"Example","transport":"streamable-http","config":{"url":"https://mcp.example/mcp","auth":{"type":"oauth","auth_mode":"cimd_only"}}}` |

## `gateway_search_mcps`

搜索服务或列出全部授权服务。

主要参数：

| 参数 | 说明 |
| --- | --- |
| `query` | 空或 `*` 表示全部；其他值搜索名称、slug、描述和标签 |
| `limit` | 每页 1–200 条，默认 50 条 |
| `cursor` | 下一页游标 |

结果包括服务 ID、名称、slug、描述、标签、工具数量、目录状态和下一步可用的 `mcp` 值。不会返回连接配置或凭据。

- `mode` 表示启动策略，`catalog_status` 表示目录状态，`status` 表示进程状态。`lazy` 服务的目录为 `ready`、进程为 `stopped` 且无故障时，可以继续查找工具，`gateway_call` 可按需启动服务。
- 目录就绪且进程处于 `stopped`、`ready` 或 `running` 时，若无过期标志、失败计数或错误记录，响应省略整组诊断字段。此时可将缺失的 `startup_failure_count` 视为 0、`cache_stale` 视为 false，不要从缺失的 `failure_scope` 推断隔离方式。
- 有异常或目录未就绪时，保留 `failure_reason`、`failure_scope`、`recovery`、启动失败计数、缓存和刷新诊断。即使计数为 0，`cache_stale: true` 仍表示当前使用上次成功的目录。

`tools_list` 是最多 50 个名称的有界预览，不等于完整目录。出现 `tools_list_truncated` 时，使用该服务 ID 调用 `gateway_search_tools` 并跟随 cursor 枚举完整定义。空缓存返回明确状态，搜索不会为它启动下游。

## `gateway_search_tools`

搜索工具并默认返回完整输入契约。已知工具名或任务关键词时，可直接从这里开始。

| `mcp` | `tool` | 行为 |
| --- | --- | --- |
| 指定服务 | 空或 `*` | 列出该服务全部工具 |
| 指定服务 | 查询词 | 服务内搜索 |
| 空或 `*` | 查询词 | 跨授权服务搜索 |
| 空或 `*` | 空或 `*` | 分页遍历完整授权目录 |

工具项提供精确 `gateway_name`、完整 `inputSchema`，并保留原有的描述、注解和有效示例。`invocation.template` 是可选指引。布尔型 `additionalProperties` 单独出现时不会触发模板，嵌套对象、数组、引用、组合和条件等复杂结构仍可获得模板。提供方在响应的 `mcps` 中。用 `tools` 按原始工具名或网关名精确批量查询，`tool` 与 `tools` 互斥。

- `include_output_schema: true` 返回完整定义，包括上游声明的 `outputSchema`。
- `names_only: true` 返回名称摘要，同时忽略 `include_output_schema`。
- 使用 `next_cursor` 时保持搜索参数与返回范围一致。

查询先选轻量候选，再读取返回页的定义。服务名称歧义时不会暗中选择一个。未找到指定服务时不会扩大成全局搜索。

## `gateway_call`

支持 MRTR 的客户端通过协议层回答下游问题，`requestState` 和 `inputResponses` 放在 `tools/call.params`，不要写进 `gateway_call.arguments`。交互页面使用原生工具模式。参见 [MCP Apps 与用户输入](../guides/mcp-interactions.md)。

~~~json
{
  "name": "example__tool",
  "arguments": {
    "required_field": "value"
  }
}
~~~

`name` 必须来自搜索结果，`arguments` 必须是对象并符合原始 Schema。精确名称通过索引定位目标工具，不使用模糊路由或启动其他服务。执行前重新检查权限、凭据、配置版本和当前 Schema；校验器按 Schema 哈希有界复用。

网关在派发前发现下游工具参数不符合 Schema 时，`invalid_arguments` 包含字段路径和诊断，并在权限复核后附带此次校验使用的完整 `error.inputSchema`。按错误和 Schema 修正参数即可调用同一工具。如果完整错误超过 1 MiB 响应预算，则返回有界诊断和精确查询提示。

Schema 校验只解析自包含定义中的本地引用，不自动读取远程 URL 或本机文件。无法本地解析的引用返回 `schema_reference_unavailable`；服务应提供完整 `$defs`。披露的原始 Schema 不会因此被删改。

## `gateway_search_resources`

使用启用了资源工具的发现模式令牌检索授权目录。省略 `kind` 时默认使用 `all`。

| `kind` | 返回内容 |
| --- | --- |
| `all` | 资源、技能、提示词和模板。排序和分页前，在同一服务的授权目录内按上游主文件 URI 去重，优先返回技能 |
| `skill` | 已发布的原生技能、资源型技能入口和内置指南。仅有原始资源的条目标记为 `resource_only: true` |
| `resource` | 资源文件，包括可见的技能主文件、索引、附件和内置指南 |
| `prompt`、`template` | 分别检索提示词、资源模板 |

查找内置指南可用 `{"keyword":"mmg"}`。精确限定来源可用 `{"kind":"skill","mcp":"builtin:mmg","keyword":"mmg","match":"exact"}`。核对结果来源为 `builtin:mmg` 后，按 `read_with` 读取。关闭「发布 MMG 使用指南」后，列表和读取入口均不再提供该指南。

关闭上游技能发布只影响 Skills 扩展，不改变令牌资源工具和原生资源。旧客户端在过渡期仍可显式传入布尔参数 `include_skills`。仅在 `kind="all"` 下，`false` 保留旧版搜索范围，`true` 等同新默认值。新调用直接使用 `kind`。

支持 `mcp`、`keyword`、`kind`（`resource` / `prompt` / `template` / `skill` / `all`）、`match`（`exact` / 默认 `fuzzy` / `keyword_only`）及下游原始 `uri_prefix`。`keyword` 为空或仅为 `*`（允许首尾空白）时浏览全部授权条目，跳过 embedding，仍保留类型、URI 前缀筛选与 `limit`/`cursor` 分页；这不启用其他通配符表达式。精确匹配区分名称大小写；关键词模式跳过 embedding；模糊模式使用有界候选和向量融合，成功状态为 `hybrid` / `ready`，失败时明确报告关键词降级原因。静态资源向量在后台构建；查询不启动下游服务。

系统设置 `embedded_resource.inject` 默认关闭。开启时合并当前会话或租约的工具内嵌资源快照，临时资源先于静态条目、按生成时间倒序显示，返回提供方、精确 URI、`temporary` 标记及后续读取方式。`keyword` 支持 `source_uri` 子串和分词匹配，例如 `admin/layout.tsx`、`layout.tsx` 或 `admin layout tsx`。已认证无状态请求复用当前隐式 retention 租约，不因缺少显式会话头静默漏掉新快照。关闭时停止捕获并清空全部临时快照，旧 URI 不再可读，工具响应原样透传；重新开启后必须重新调用工具。临时资源不参与向量索引。会话要求、容量、GitHub MCP 示例与 HTTP 参数镜像见[内嵌资源兼容与检索](../guides/embedded-resources.md)。

创建或编辑 Token 时，勾选“启用资源工具”会同时开放 `gateway_search_resources` 和 `gateway_read_resource`；未勾选时两者均不披露。已勾选的 Token 无需重建。升级后客户端应重启或重连，刷新工具目录后使用新名称。

不传参数（`{}`）时，仅返回授权目录的第一页，默认最多 **20 条**元数据，涵盖资源、提示词和模板；`limit` 范围为 **1–100**，没有一次性返回全部条目的选项。响应提供 `total`、`returned` 与 `next_cursor`。继续读取时保持筛选条件与 `limit` 不变，仅追加返回的 `cursor`；空参数首查可用 `{"cursor": "<next_cursor>"}` 续页。目录、权限或查询条件变化后游标失效，客户端应重新搜索，不能沿用旧游标。

搜索结果省略内部语义索引字段 `semantic_hash`。读取时使用条目提供的精确 URI，提示词保留 `get_with`，技能文件校验信息不变。

搜索仅返回当前页元数据与 `read_with` 等读取提示，不预加载资源正文；需要内容时再调用读取工具，保持渐进式披露。单页还受响应字节上限约束，实际数量可能少于 `limit`，应以 `next_cursor` 判断是否还有下一页。

## `gateway_read_resource`

网关读工具和原生 `resources/read`、`prompts/get`、`skills/get` 的调用可在[调用日志](../guides/call-logs.md)中区分入口、查询目标名称和 URL、查看响应摘要及错误码。

使用列表结果中的精确 URI 读取资源、技能文件或提示词。原生技能主文件响应中的 `skill.resources` 提供可读附件的精确 URI。`skill.verified` 仅表示通过清单校验。成功转换的资源型技能同样提供清单。动态技能返回 `resources="dynamic"` 和 `verified=false`。只有原始资源时，可在同一服务内按 `uri_prefix` 查找可用附件。参见[技能发现与读取](../concepts/progressive-discovery.md)。该入口是只读资源/提示词协议适配，不等价于执行任意业务工具。

提示词项提供 `uri`、`read_with` 和原生 `prompts/get` 的 `get_with`。兼容 URI 形如 `mcp-manager://<server-id>/prompt://example/workflow`，应直接使用列表返回值，不自行猜测名称。读取时网关精确查找授权提示词并调用下游 `prompts/get`，不会将资源读取失败后盲目重试为提示词。真实声明的同 URI 资源优先按资源处理。

~~~json
{
  "uri": "mcp-manager://<server-id>/prompt://example/workflow",
  "arguments": {"topic": "example"}
}
~~~

`arguments` 只用于提示词，参数值必须是字符串；读取普通资源时应省略，非空参数会被拒绝。缺少必填参数或参数名错误时返回 `invalid_arguments`，并说明具体字段；不启动下游。工具响应保留完整 `messages`，同时在 `contents` 中提供完整提示词结果的 JSON。原生 `resources/read` 也可读取无需参数的兼容提示词 URI；需要参数时使用原生 `prompts/get` 或上述工具入口。

## `gateway_mcp_proposals`

仅对启用提议权限的管理员 Token 可见。

单条提交使用提议字段；批量提交使用 `proposals` 数组，最多 100 条。OAuth 配置放在 `config.auth`，设置 `type: "oauth"`，`auth_mode` 支持 `pre_registration`、`prefer_cimd_fallback_dcr`、`cimd_only`、`dcr_only`；预注册模式需要 `client_id`。各模式前提、CIMD 元数据和 DCR 回退规则见 [OAuth 指南](../guides/oauth.md)。`mode`、`isolation`、`config_isolation` 仍由审批人设置。查询状态：

~~~json
{
  "action": "list",
  "status": "pending",
  "page": 1,
  "page_size": 50
}
~~~

状态包括 `pending`、`incomplete`、`approved`、`rejected`。提议不能设置 `mode`、`isolation`、`config_isolation` 等审批字段。

## 分页规则

- 跟随 `next_cursor`；
- 查询参数保持不变；
- 目录变化后旧游标可能返回 `catalog_changed`；
- 单个工具定义不会跨页拆分；
- 超大目录条目会返回明确错误而不是静默删字段。

## 调用原则

可靠 Agent 应始终：

1. 搜索服务；
2. 搜索工具；
3. 读取完整 Schema；
4. 使用精确名称；
5. 校验参数；
6. 对副作用工具避免自动重试。

## 失败目录、拼写容错与旧入口

调用与手动、定时能力刷新共用连续失败计数，任一次调用或完整刷新成功即清零。未达阈值时搜索保留上次成功目录，并提供 `cache_stale`、失败次数和原因；默认连续 3 次失败才清空该归属目录并报告 `failed`。达到阈值后，工具搜索与原生列表不再披露旧能力；已授权的精确调用可先重新发现当前定义，再校验并执行，恢复失败返回明确错误，业务调用不会自动重放。

关键词检索首先查询精确词项，未命中时对长度 4–32 的 ASCII 单词尝试单字符删除、插入、替换或相邻交换。候选哈希总数最多 4096，结果候选最多 200；只查询授权目录的现有词项索引，不扫描或读取全目录 Schema。此容错仅用于发现；`gateway_call` 与精确检查始终使用准确名称。

旧 `gateway_search` 和 `gateway_inspect` 入口继续兼容，但读取新版索引。`gateway_search` 的文本结果仍为名称摘要数组，支持 `query`、`limit`、`cursor`，默认每页 50；结构化结果包含 `items`、`total`、`next_cursor`。续页时保持原查询和 limit 不变。`gateway_inspect` 用精确 `name` 返回完整单工具 Schema，不启动下游，也不把无前缀或拼写近似的名称路由到工具。新客户端优先使用上述三个核心发现与调用工具。
