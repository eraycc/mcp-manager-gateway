# 连接 Agent 与 MCP 客户端

MMG 对外提供一个统一网关。每个 Agent 只需要保存这一条连接，不必重复配置全部下游 MCP。

支持 OAuth 的客户端可按[客户端登录指南](mcp-oauth.md)完成授权，并在访问令牌页面查看或解绑。

## mcpServers 配置

「个人资料 → 连接 MCP 客户端」中的 HTTP 接入与本地 stdio 页签会按当前访问地址生成 JSON。选择客户端支持的一种格式，替换令牌占位符。使用 OAuth 时请改用 [OAuth 登录](mcp-oauth.md)，无需将令牌明文写入客户端。

~~~json
{
  "mcpServers": {
    "mmg": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {"Authorization": "Bearer <你的令牌>"}
    }
  }
}
~~~

~~~json
{
  "mcpServers": {
    "mmg": {
      "type": "stdio",
      "command": "mmg",
      "args": ["stdio", "--url", "http://127.0.0.1:8765/mcp"],
      "env": {"MCP_MANAGER_TOKEN": "<你的令牌>"}
    }
  }
}
~~~

## Streamable HTTP

统一端点：

~~~text
http://127.0.0.1:8765/mcp
~~~

使用 Bearer Token：

~~~http
Authorization: Bearer <MCP_MANAGER_TOKEN>
~~~

支持 MCP 会话的客户端可在退出时发送 DELETE 释放会话。通用 HTTP 客户端由网关维护保留租约并按空闲策略回收实例。

## stdio 桥接

网关必须已经运行。桥接只代理到 MMG，不在本地重复运行下游服务。

~~~console
mmg stdio --url http://127.0.0.1:8765 --token <MCP_MANAGER_TOKEN>
~~~

推荐通过环境变量传递 Token：

### PowerShell

~~~powershell
$env:MCP_MANAGER_TOKEN = "<MCP_MANAGER_TOKEN>"
mmg stdio --url http://127.0.0.1:8765
~~~

### POSIX Shell

~~~sh
MCP_MANAGER_TOKEN="<MCP_MANAGER_TOKEN>" mmg stdio --url http://127.0.0.1:8765
~~~

也可以设置 `MCP_MANAGER_URL`，省略 `--url`。

通用客户端配置：

~~~json
{
  "mcpServers": {
    "mcp-manager": {
      "command": "mmg",
      "args": ["stdio", "--url", "http://127.0.0.1:8765"],
      "env": {
        "MCP_MANAGER_TOKEN": "<MCP_MANAGER_TOKEN>"
      }
    }
  }
}
~~~

## discovery 与 native

| 模式 | 客户端看到的工具 | 适用场景 |
| --- | --- | --- |
| `discovery` | 少量搜索、调用和可选扩展工具 | MCP 较多，希望减少启动与上下文成本 |
| `native` | 当前权限内的全部下游工具 | 工具较少，或客户端依赖原生工具目录 |

推荐 `discovery`。无论哪种模式，实际调用都继续经过 Token 范围、用户授权、工具过滤、OAuth 和运行时隔离检查。

## 远程访问

默认只监听本机。需要从其他设备访问时：

~~~dotenv
HOST=0.0.0.0
PUBLIC_URL=https://mcp.example.com
COOKIE_SECURE=true
~~~

生产环境建议：

- 使用 HTTPS 反向代理；
- 防火墙只开放必要来源；
- 设置允许的 Host/IP；
- 将跨域来源从 `*` 收紧为客户端真实来源；
- 不在 URL 查询参数中携带 Token。

`PUBLIC_URL` 用于 OAuth 回调，也是反向代理场景的可信来源。改变它后需要同步更新 OAuth 提供方登记的回调地址。

## 连接检查

1. `mmg --version` 能正常执行；
2. 浏览器能打开控制台；
3. Token 未禁用、未过期；
4. Token 已分配目标 MCP；
5. 客户端地址包含 `/mcp`；
6. stdio 桥接的 stdout 没有混入普通日志；
7. OAuth 服务已经由当前 Token 所属用户授权。

## Agent Skill

MMG 默认通过 Skills over MCP（Beta）提供[内置使用指南](../../SKILL/mmg/SKILL.md)。连接 HTTP 或 stdio 桥后即可发现，不需要将文件复制到客户端的技能目录。

1. 支持扩展的客户端通过 `skills/list` 查找 `skill://mmg/SKILL.md`。以支持该功能的 Claude Code 终端为例，直接添加名为 `mmg` 的连接后，在 `/skills` 中查找 `mmg:mmg`。
2. 支持资源的客户端可通过 `resources/list` 查找同一份指南，再用 `resources/read` 读取。
3. 仅支持工具的客户端可以使用启用资源工具的发现模式令牌，向 `gateway_search_resources` 传入 `{"keyword":"mmg"}`，确认来源为 `builtin:mmg` 后按 `read_with` 读取。是否加入客户端的技能列表或快捷命令由客户端决定。
4. 指南缺失时，检查「系统设置 → 工具检索 → 资源兼容 → 发布 MMG 使用指南」，再检查客户端扩展支持和组织策略。修改设置后可重新连接以更新能力声明。

上游技能与内置指南独立管理。若需离线使用，可从可信发行版本手动安装一份[本地指南](../../SKILL/README.md)。客户端自行管理本地副本，网关开关不会删除它。详见 [Skills over MCP 客户端支持与排障](skills-over-mcp.md)。
