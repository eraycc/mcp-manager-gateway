# 调用日志

[文档首页](../README.md) · [English README](../../README.md) · [中文 README](../../README.zh-CN.md) · [审计日志](audit-logs.md)

在控制台打开「调用日志」，可以按时间查看工具执行和资源读取。选「全部」追踪一个工具返回资源后发生的读取，选「工具」或「资源」可单独排查其中一类。手机和电脑使用同一张表格。宽度不足时，用手指左右滑动表格或按住鼠标左键横向拖动，最右侧是「详情」。普通用户只能查看和导出自己的记录，管理员可以查看全部记录并执行清理。

## 哪些调用会记录

| 调用入口 | 方法 | 记录内容 |
| --- | --- | --- |
| 网关工具 | `gateway_call` | 下游工具名、参数和结果，沿用工具日志的脱敏规则 |
| 网关工具 | `gateway_read_resource` | 普通资源、技能文件、提示词、模板展开后的资源或临时资源 |
| 原生协议 | `tools/call` | 客户端直接调用的下游工具 |
| 原生协议 | `resources/read` | 通过客户端读取资源 URI，包括技能正文和附件 |
| 原生协议 | `prompts/get` | 通过提示词名称获取消息 |
| 原生协议 | `skills/get` | 显式获取技能清单，包括命中本地目录的请求 |
| 控制台测试 | 工具测试、`skill-preview` | 测试工具或在能力目录预览 SKILL.md |

「入口 / 方法」列直接显示 `gateway_call` 或 `gateway_read_resource`，可按名称搜索和筛选。旧工具日志只保留了网关来源，统一归入 `gateway_call`，无法追溯当时是否由客户端直接发起原生调用。

HTTP 与 stdio 桥客户端使用同一套记录规则。一次读取只产生一条列表记录。通过提示词 URI 转发到 `prompts/get`、补查技能清单、连接前续期都不会额外增加业务调用次数。客户端分别获取清单和读取文件时，对应两次调用。目录列举、搜索以及刷新目录时的内部文件读取不计入资源调用日志。认证失败或请求格式错误可能在进入调用处理前就被拒绝。

模板展开后，客户端只提交具体 URI。MMG 优先识别目录内的同名精确资源，再根据当前目录中的 URI 模板推断名称。该分类只用于展示，无法确认匹配时按普通资源展示。模板本身的列举不会触发读取。

## 查找一次读取失败

1. 选「资源」，输入服务名称、资源名、资源 URL 或错误码。例如搜索 `cf-cli`，将调用类型设为「技能资源」。
2. 用「调用入口」区分网关工具、原生协议和控制台测试。按结果筛选失败请求。也可直接搜索连接异常类型，例如 `ConnectError`。高级筛选可按服务 ID、令牌 ID、精确目标名称、工具名称、资源 URL、协议方法、错误码和时间范围定位。管理员还可按用户名和用户 ID 筛选。
3. 点「详情」查看 MCP 名称、调用目标、类型、入口、方法、结果和耗时。可直接复制资源 URL、上游 URL 和匹配到的模板 URL。相同地址只展示一次。原生提示词按名称读取，详情提供对应的提示词 URI。
4. 对照错误码排查。例如 `startup_failed` 结合 `ConnectError` 表示建立下游连接失败。出现 `credential_changed` 或 `permission_revoked` 时检查授权归属和目标目录是否在请求期间发生变化。需要核对 OAuth 续期或管理员操作时，查看[审计日志](audit-logs.md)。

资源日志保留可读 URL，包括普通查询参数和片段。密码、访问令牌和已识别的签名参数值会替换为 `[REDACTED]`。请避免把机密信息直接写进资源路径、名称或自定义查询参数。响应摘要显示消息数、内容项数、字符数或校验状态等适用字段。资源日志不保存正文、二进制载荷、提示词参数值或下游原始错误文本。下载和导出遵循相同规则。工具调用的原始结果仍按既有规则保留，详见[内嵌资源](embedded-resources.md)。

## 筛选、导出和保留

- 「导出筛选结果」下载当前条件下的全部匹配记录。管理员可单选、多选、选择当前页，或选择全部筛选结果后删除。切换筛选条件会重置选择。删除全部匹配前请核对范围。
- `GET /api/v1/logs` 和 `GET /api/v1/logs/export` 共用筛选参数。按类型使用 `call_kind=tool|resources|resource|skill|prompt|template|embedded`，其中 `resources` 包含全部资源类型，`resource` 只包含普通资源。入口为 `source=gateway|native|test`。支持 `q` 关键词和 `target_name`、`resource_uri`、`method`、`error_code` 等精确条件。
- 示例请求为 `GET /api/v1/logs?call_kind=skill&source=native&q=cf-cli`。调用详情可通过 `GET /api/v1/logs/<log-id>/preview` 预览，通过 `GET /api/v1/logs/<log-id>/download` 下载。
- 工具和资源共用 `logs/calls/YYYY-MM-DD.jsonl`、调用日志保留天数和可重建的 SQLite 查询索引。已有工具日志继续可查，旧记录保留原入口标记。升级前没有记录的资源读取无法补录。仪表盘和令牌调用统计包含网关与原生调用，排除控制台测试。

相关指南：[资源搜索与读取](../reference/gateway-tools.md#gateway_read_resource) · [技能](skills-over-mcp.md) · [OAuth 续期](oauth.md) · [存储治理](../operations/storage-governance.md)
