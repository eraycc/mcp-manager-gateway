# MMG Skills

本目录包含 MMG 网关的 Agent Skill，用于指导 AI 助手主动、正确地使用 MCP Manager Gateway。

## 目录结构

```
SKILL/
└── mmg/
    └── SKILL.md    # 主 skill 文件
```

## 通过网关读取（Beta）

MMG 将 [mmg/SKILL.md](mmg/SKILL.md) 随发行包一起提供。在支持 Skills over MCP 的客户端连接网关后，从技能列表选择远程 `mmg`，其 URI 为 `skill://mmg/SKILL.md`。客户端决定如何展示和加载该技能。只有工具能力的客户端可按[连接指南](../wiki/guides/connect-clients.md#agent-skill)检索和读取。

「系统设置 → 工具检索 → 资源兼容 → 发布 MMG 使用指南」默认开启。指南可独立于上游技能发布。开启「对外暴露原生资源」后，还可在 `resources/list` 中找到同一份指南。关闭指南发布时，网关停止提供所有指南入口。升级并重启网关后，重新连接可获取新版本。参见[技能与缓存](../wiki/concepts/progressive-discovery.md#技能发现与读取)。

## 手动安装本地副本（可选）

仅在需要离线使用或客户端无法读取远程指南时考虑手动安装。先检查可信版本的文件内容，确认目标位置没有需要保留的同名文件。不要移动仓库中的源文件，构建发行包时需要它。手动安装的本地副本由用户独立更新和删除。

| 客户端 | 示例目标目录 |
| --- | --- |
| DSH | `~/.dsh/skills/mmg/` |
| Codex | `~/.codex/skills/mmg/` |
| Claude Code | `~/.claude/skills/mmg/` |
| 支持通用技能目录的客户端 | `~/.agents/skills/mmg/` |

例如，使用通用目录时可从项目根目录运行以下命令。目标已存在时停止并先核对差异。

~~~powershell
$target = Join-Path $HOME '.agents/skills/mmg'
if (Test-Path -LiteralPath $target) { throw '目标目录已存在' }
New-Item -ItemType Directory -Path $target | Out-Null
Copy-Item -LiteralPath 'SKILL/mmg/SKILL.md' -Destination $target
~~~

~~~sh
mkdir -p "$HOME/.agents/skills" &&
  mkdir "$HOME/.agents/skills/mmg" &&
  cp SKILL/mmg/SKILL.md "$HOME/.agents/skills/mmg/"
~~~

也可使用兼容的安装工具，从项目仓库选择目标客户端。

~~~console
npx skills add https://github.com/eraycc/mcp-manager-gateway/tree/master/SKILL/mmg
~~~

刷新客户端的技能列表，确认名称、来源和描述。若同时存在本地指南和远程指南，先核对来源，避免误用旧版。收到远程技能时不要自动安装到本地技能目录。

## Skill 内容概览

`mmg` skill 覆盖以下主题：

- **核心心智模型**：MMG 是网关不是工具，懒启动机制
- **标准工具调用流程**：搜索 → 获取 Schema → 构造参数 → 调用
- **硬规则**：不猜测 slug/工具名/参数名，`outcome_unknown` 禁止自动重试
- **资源和技能**支持按需检索、读取主文件和附件，保留来源和权限边界
- **MCP 配置迁移**：提议提交、批量迁移、审核状态查询
- **人类审批边界**：提议 ≠ 安装成功，需用户审批
- **清理旧配置**：破坏性操作的硬规则
- **凭据与隐私**：不回显 Token/密码，不擅自上传凭据
- **状态与失败处理**：mode vs status，失败报告原则
- **何时主动使用 MMG**：触发场景清单
