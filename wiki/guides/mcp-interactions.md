# MCP Apps、MRTR 与用户输入

MMG 在客户端和目标 MCP 服务之间转发交互。客户端所在的宿主负责显示页面、向用户提问和收集选择。本文所说的原生模式是令牌的 `discovery_mode=native`，与原生资源列表开关相互独立。

## 如何使用交互页面

1. 为支持 [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) 的宿主创建原生令牌。建议将能执行写操作的应用限制在单服务、最小权限范围。升级后重新发现目标服务，让目录记录工具可见性和 UI 声明。
2. 需要浏览原生资源时，在系统设置中开启原生资源暴露。宿主声明 `extensions["io.modelcontextprotocol/ui"].mimeTypes` 包含 `text/html;profile=mcp-app`。旧协议在初始化时声明，现代协议在每次请求的客户端能力中声明。
3. 通过 `tools/list` 找到带 `_meta.ui.resourceUri` 的工具。宿主按该地址调用 `resources/read`。MMG 返回相同的外部 URI、HTML、媒体类型和资源安全元数据。下游可以仅在工具上绑定页面，省略 `resources/list` 的对应项。
4. 宿主在沙箱中加载 UI，完成 `ui/initialize` 握手，按需将工具输入、结果和组件专用元数据传给页面。页面需要调用其他工具时，由宿主检查可见性、用户授权和目标范围，再使用网关公布的精确工具名。

### 示例与排查

以目标服务的 `ui://firecrawl/usage.html` 为例，原生工具对外引用的地址形如 `ui://mmg/<服务标识>/<签名>/<资源键>`。地址属于当前调用身份与服务目录。即使两台服务声明相同 URI，也各自读取原服务。目录变化或权限调整后重新列出工具。不要手工拼接地址、修改签名或复用别人的地址。

| 现象 | 核对项 |
| --- | --- |
| 资源列表能看见 HTML，调用只得到文字 | 确认宿主支持 Apps、声明了 MIME，并使用原生令牌。检查工具的 UI 绑定和下游返回值 |
| 开启原生资源仍找不到页面 | 先从工具声明读取。该开关控制列表，关闭后已授权工具仍可以引用页面 |
| 只有 `gateway_call` | 当前为渐进式发现。它提供普通工具和文字结果，无法给通用入口静态绑定多个页面 |
| 页面已显示但按钮报工具不存在 | 使用 `slug__name`。当且仅当路由只含一台已启用的可见服务时，才支持无网关前缀的应用回调名 |
| URI 失效或读取被拒绝 | 使用同一身份重新列出。确认目录未变化，目标只返回匹配 URI 的一份 Apps HTML 内容，并检查下游权限 |
| 宿主未支持交互页面 | 模型可用的工具保留普通调用方式。使用下游提供的文字或结构化回退结果 |

应用专用工具（`visibility: ["app"]`）不通过发现工具执行。支持 Apps 的原生宿主会收到可见性元数据，应从模型的工具列表排除应用专用条目，并拒绝页面调用仅供模型的工具。协议能力声明本身无法证明某条请求来自 iframe。聚合多个服务时，宿主应限制组件只使用获准的服务工具。保留 CSP 和 permissions，禁止直接在受信任的管理页执行下游 HTML。

## 多轮交互与 Elicitation

[现代 MRTR](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/mrtr) 可用于 `tools/call`、`resources/read`、`prompts/get`。原生工具与 [gateway_call](../reference/gateway-tools.md) 共享续轮机制。支持表单和 HTTPS URL 交互。未声明的模式不会转交用户。MMG 不代用户作答，也不代理 sampling 或 roots。

下面两段是请求参数示意。省略每轮必需的协议元数据。多数 SDK 会自动驱动续轮，调用方只需提供匹配的表单或 URL 回调。

~~~json
{
  "name": "gateway_call",
  "arguments": {"name": "demo__report", "arguments": {"month": "2026-12"}}
}
~~~

若上轮返回 `resultType="input_required"`，包含键 `language` 和网关返回的 `requestState`，宿主询问用户，再用新的 JSON-RPC 请求 ID 提交同一方法。

~~~json
{
  "name": "gateway_call",
  "arguments": {"name": "demo__report", "arguments": {"month": "2026-12"}},
  "requestState": "<上轮返回的原值>",
  "inputResponses": {
    "language": {"action": "accept", "content": {"language": "zh"}}
  }
}
~~~

- 保持身份、令牌、租期、能力、入口、方法和业务参数不变。每一轮只使用最新状态。无问题、仅状态的响应允许稍后续轮，省略 `inputResponses`。多项问题须按原键分别回答。
- `decline`、`cancel` 按原动作传递。表单只接收普通字段。密码、密钥与支付等敏感操作使用可信 HTTPS 页面。URL 的 `accept` 只表示同意打开，实际结果由目标服务确认。参见 [Elicitation](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation)。
- 网关状态仅在当前进程内有效。多实例部署需保持请求路由到原实例。单链最多 16 个等待轮次，总有效期 5 分钟，单个中间结果上限 64 KiB，每个租期最多 32 个待处理状态，每进程最多 1024 个。原连接、租期、权限或凭据失效后不能继续。
- 只有明确的中间结果允许续轮。连接中断、超时或 `outcome_unknown` 时先核实业务状态，禁止将原工具当作新请求自动重发。

## 兼容范围

| 宿主与服务 | 处理方式 |
| --- | --- |
| 现代宿主和现代服务 | 每轮独立派发。等待用户时释放业务并发槽，后续请求重新鉴权 |
| 旧式会话宿主和现代服务 | 网关或 stdio 桥接在原调用中发起反向提问，取得响应后继续现代请求。宿主需提供反向通道 |
| 旧式宿主直连 MMG HTTP 入口，旧式目标服务 | 按租期隔离反向请求，串行处理。受目标调用超时约束 |
| 现代宿主与仅支持旧式反向请求的服务 | 不把旧式挂起请求转换为无会话续轮。使用服务的非交互路径，或切换支持现代协议的服务 |
| stdio 桥接 | 桥接到 MMG 使用自己的协议连接。以该连接和目标服务实际协商的版本为准 |

另见[网关工具参考](../reference/gateway-tools.md)、[运行时与生命周期](../concepts/runtime-and-lifecycle.md)、[文档首页](../README.md)。
