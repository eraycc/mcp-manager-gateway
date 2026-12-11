# MMG Skills

本目录包含 MMG 网关的 Agent Skill，用于指导 AI 助手主动、正确地使用 MCP Manager Gateway。

## 目录结构

```
SKILL/
└── mmg/
    └── SKILL.md    # 主 skill 文件
```

## 如何安装使用

Skill 文件采用标准 frontmatter 格式（`name` + `description`），可被多种 Agent 框架识别。

### 安装到各 Agent 框架

将 `SKILL/mmg/` 目录**移动或复制**到对应框架的 skill 目录：

| Agent 框架 | 目标路径 |
|---|---|
| **DSH** | `C:\Users\<用户名>\.dsh\skills\mmg\`（Linux: `~/.dsh/skills/mmg/`） |
| **Codex** | `C:\Users\<用户名>\.codex\skills\mmg\`（Linux: `~/.codex/skills/mmg/`） |
| **Claude** | `C:\Users\<用户名>\.claude\skills\mmg\`（Linux: `~/.claude/skills/mmg/`） |
| **通用** | `C:\Users\<用户名>\.agents\skills\mmg\`（Linux: `~/.agents/skills/mmg/`） |

> 各框架扫描同一目录树时，**同名 skill 只加载一份**（first-wins），所以只需放一处即可。

#### 方式一：手动移动

~~~powershell
# Windows
Move-Item -Recurse -Force "SKILL\mmg" "$env:USERPROFILE\.agents\skills\mmg"
~~~

~~~sh
# Linux / macOS
mv SKILL/mmg ~/.agents/skills/mmg
~~~

#### 方式二：npx skills 安装

~~~console
npx skills add https://github.com/eraycc/mcp-manager-gateway/tree/master/SKILL/mmg
~~~

### 验证安装

安装后，在 Agent 会话中：

1. 当任务涉及 MMG 网关操作时，skill 应自动出现在可用 skill 列表中；
2. 可手动调用 `skill` 工具加载：`skill(name: "mmg")`；
3. 检查 skill 描述是否匹配当前任务。

## 更新

如果本仓库中的 skill 内容有更新，重新执行安装命令即可覆盖：

~~~powershell
# Windows
Move-Item -Recurse -Force "SKILL\mmg" "$env:USERPROFILE\.agents\skills\mmg"
~~~

~~~sh
# Linux / macOS
mv SKILL/mmg ~/.agents/skills/mmg
~~~

或重新执行 npx 命令：

~~~console
npx skills add https://github.com/eraycc/mcp-manager-gateway/tree/master/SKILL/mmg
~~~

## Skill 内容概览

`mmg` skill 覆盖以下主题：

- **核心心智模型**：MMG 是网关不是工具，懒启动机制
- **标准工具调用流程**：搜索 → 获取 Schema → 构造参数 → 调用
- **硬规则**：不猜测 slug/工具名/参数名，`outcome_unknown` 禁止自动重试
- **资源工作流**：只读资源，不混入业务调用
- **MCP 配置迁移**：提议提交、批量迁移、审核状态查询
- **人类审批边界**：提议 ≠ 安装成功，需用户审批
- **清理旧配置**：破坏性操作的硬规则
- **凭据与隐私**：不回显 Token/密码，不擅自上传凭据
- **状态与失败处理**：mode vs status，失败报告原则
- **何时主动使用 MMG**：触发场景清单
