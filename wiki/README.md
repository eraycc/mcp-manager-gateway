# MCP Manager Gateway Wiki

这里是 MCP Manager Gateway（MMG）的公开文档中心。先阅读 [English README](../README.md) 或[简体中文 README](../README.zh-CN.md)了解项目价值并完成首次运行；本 Wiki 提供部署、迁移、运行机制和扩展开发的详细说明。两份 README 都会链接回本页，下面的索引继续连接各专题文档。

## 推荐阅读路径

### 第一次使用

1. [安装 MMG](getting-started/installation.md)
2. [完成首次启动](getting-started/quick-start.md)
3. [连接 Agent 或 MCP 客户端](guides/connect-clients.md)
4. [迁移已有 MCP](guides/migrate-mcps.md)

### 管理员

- [通知管理与告警排查](operations/notifications.md)
- [服务管理与测试](guides/manage-services.md)
- [Skills over MCP（Beta）与客户端排障](guides/skills-over-mcp.md)
- [第三方登录、注册与用户绑定](guides/third-party-login.md)
- [MCP 客户端登录、令牌绑定与授权管理](guides/mcp-oauth.md)
- [OAuth 预注册、CIMD、DCR 与公网 HTTPS](guides/oauth.md)
- [连接管理与租期断开](guides/manage-connections.md)
- [调用日志与资源读取排障](guides/call-logs.md)
- [审计日志查询、保留与清理](guides/audit-logs.md)
- [配置与数据目录](operations/configuration.md)
- [出站网络与代理](operations/outbound-proxy.md)
- [控制台外观、翻译与版本提醒](guides/interface-translation-and-updates.md)
- [SQLite 与 MySQL 部署、迁移和备份](database-deployment.md)
- [存储架构、预算与回收](operations/storage-governance.md)
- [部署与升级](operations/deployment-and-upgrades.md)
- [备份与迁移](operations/backup-and-migration.md)
- [安全模型](security/security-model.md)
- [常见问题](troubleshooting/common-issues.md)

### Agent 与集成开发者

- [渐进式发现](concepts/progressive-discovery.md)
- [Skills over MCP 与内置使用指南](concepts/progressive-discovery.md#技能发现与读取)
- [运行时与生命周期](concepts/runtime-and-lifecycle.md)
- [状态机：启动策略、运行状态与隔离](concepts/state-machine.md)
- [网关工具参考](reference/gateway-tools.md)
- [MCP Apps、MRTR 与用户输入](guides/mcp-interactions.md)
- [工具内嵌资源兼容与资源检索](guides/embedded-resources.md)
- [能力目录与审批诊断 API](reference/catalog-api.md)
- [CLI 参考](reference/cli.md)
- [传输插件](development/transport-plugins.md)
- [模块边界与维护路径](development/module-layout.md)
- [参与开发](development/contributing.md)
- [测试分组、耗时与精简规则](development/testing.md)

## 文档边界

本目录只包含适合公开发布的稳定功能、通用示例和操作说明。示例中的域名、目录、用户名和凭据均为占位符，不能直接用于生产环境。

若文档和当前安装版本的命令帮助不一致，以本机 `mmg --help`、`mmg <command> --help` 和 Web 控制台生成的客户端配置为准。
