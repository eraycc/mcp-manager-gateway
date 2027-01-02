# MCP Manager Gateway

[![PyPI version](https://img.shields.io/pypi/v/mcp-manager-gateway?label=PyPI)](https://pypi.org/project/mcp-manager-gateway/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-manager-gateway?label=Python)](https://pypi.org/project/mcp-manager-gateway/)
[![License](https://img.shields.io/github/license/eraycc/mcp-manager-gateway?label=License)](https://github.com/eraycc/mcp-manager-gateway/blob/master/LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/eraycc/mcp-manager-gateway?label=Release)](https://github.com/eraycc/mcp-manager-gateway/releases)

[![Docker Hub](https://img.shields.io/docker/v/eraycc/mcp-manager-gateway?label=Docker%20Hub)](https://hub.docker.com/r/eraycc/mcp-manager-gateway)
[![GHCR](https://img.shields.io/badge/GHCR-eraycc%2Fmcp--manager--gateway-blue)](https://ghcr.io/eraycc/mcp-manager-gateway)

[简体中文](https://github.com/eraycc/mcp-manager-gateway/blob/master/README.zh-CN.md) · [Wiki](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/README.md)

![MMG dashboard](https://raw.githubusercontent.com/eraycc/mcp-manager-gateway/master/wiki/demo/mmg-dashboard.png)

MCP Manager Gateway (MMG) is a self-hosted MCP gateway that provides unified access to your existing MCP services. Each service only needs to be configured once, and all kinds of agents — Codex, Claude, DSH, and others — only need to connect to the same `/mcp` endpoint. Agents look up tools on demand from a cached catalog, and `lazy` services only start on the first real call.

![MMG demo](https://raw.githubusercontent.com/eraycc/mcp-manager-gateway/master/wiki/demo/mmg-demo.gif)

System Settings loads each tab on demand. Administrators can configure [notifications](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/operations/notifications.md) in System Settings. Search channels, filter events, edit templates, manage policy history and compare event outcomes with the messages and delivery results for each channel. The template editor explains each event’s variables, shows example values and lets you insert them into the title or body at the cursor. Notifications are off by default. Use the checkbox beside each event title to enable them for that event.

The [console dashboard](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/development/module-layout.md#控制台前端) shows calls, running services, access tokens, active leases, OAuth clients and linked sign-in providers. Administrators see all calls and other users see only their own. Everyone sees the number of running services and the total number of MCP services across the site. The other four counts are personal, including for administrators. Each client with active grants on your tokens counts once. A provider stays in the count until you unlink it.

## Why MMG

| What you need | How MMG helps |
| --- | --- |
| **Keep agent startup light** | Agents can search the cached catalog and fetch the schemas they need. This keeps large tool catalogs out of the initial context. |
| **Control when services run** | `lazy` is the default and starts a service on its first real call. Catalog search leaves it idle. Use `eager` to keep a service running after startup, or `disabled` to block calls. |
| **Manage access in one place** | Change a server's configuration once for all connected clients. Grant access by user and token, and review calls and audit events in the console. |
| **Separate stateful instances** | `service` is the default and shares an instance among authorized users. `user` gives each user their own instance, and `session` gives each stdio session its own instance. Prefer user or session isolation for browsers and signed-in accounts. |
| **Review agent proposals before installation** | An authorized agent can batch-submit existing MCP configurations. Submitting a proposal only queues it for review. An administrator inspects and tests the configuration, then approves it before MMG creates the service. |

**Call logs** show tool executions and resource reads together. Filter by MCP service, target, type, entry point, status or error code. Both native MCP reads and `gateway_read_resource` include readable resource URLs and response summaries. Resource bodies and prompt argument values are excluded from read logs. [Call log guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/call-logs.md)

Optional embedding search is off by default. When enabled, it re-ranks authorized candidates using search text and descriptive catalog metadata. Downstream credentials and tool arguments stay out of embedding requests. [Discovery and search](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/concepts/progressive-discovery.md)

## Quick start

### Start MMG

Use Python 3.12 or newer and install uv before running these commands.

~~~console
uv tool install mcp-manager-gateway
mmg
~~~

If you use Docker, run the published image with a volume for your data. On first start, MMG creates its data directory, configuration, database, and root key automatically.

~~~sh
docker run -d --name mmg -p 127.0.0.1:8765:8765 -v mmg-data:/data eraycc/mcp-manager-gateway:latest
~~~

For pip, GHCR, or a source checkout, see the [installation guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/getting-started/installation.md).

### Add a server and connect an agent

1. Open <http://127.0.0.1:8765> and register. The first account becomes the administrator and can manage servers and policies, grant user access, issue tokens, and review audit logs.
2. In **MCP Services**, add a server or import an existing configuration, then test the connection.
3. Create a token for that server. The default **discovery** mode exposes a small set of gateway tools; **native** mode exposes the full tool catalog available to that token. Copy the generated client configuration from your profile.

For Streamable HTTP clients, connect with a Bearer token.

~~~text
URL: http://127.0.0.1:8765/mcp
Authorization: Bearer <MCP_MANAGER_TOKEN>
~~~

For stdio clients, copy the bridge configuration from your profile or use this command with your token. [Client setup guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/connect-clients.md)

~~~console
mmg stdio --url http://127.0.0.1:8765 --token "YOUR_MCP_MANAGER_TOKEN"
~~~

Ask the agent to find a tool on the server you added and try a read-only call. In discovery mode, it uses `gateway_search_tools` to fetch the schema and `gateway_call` to run the tool. [First-run guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/getting-started/quick-start.md)

In `gateway_search_mcps`, a `lazy` service can be `stopped` with a `ready` catalog. Calling a tool can start it on demand. Healthy entries omit failure details. Check `cache_stale` before relying on cached tools. Simple tools may omit the call template, so use the full `inputSchema`. [Gateway response fields](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/reference/gateway-tools.md)

### Skills over MCP (Beta)

MMG publishes native skills, eligible resource-based skills and its built-in [agent guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/SKILL/mmg/SKILL.md). Refresh discovery after upgrading. Clients can use `skills/list` or search with `gateway_search_resources` and `{"kind":"skill"}` when resource tools are enabled. [Source labels, setup and client troubleshooting](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/skills-over-mcp.md)

### MCP Apps and user input

Use a native token and an Apps-capable host for interactive widgets. Refresh the server catalog after upgrading. MMG routes UI resources back to the authorized server. The host renders the page and handles user input. Both native tools and `gateway_call` support multi-round elicitation. See [host capabilities and compatibility](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/mcp-interactions.md).

### OAuth

OAuth keeps pre-registration, CIMD and DCR. Automatic metadata discovery requires PKCE S256. New forms let you choose offline access for background refresh. [OAuth settings](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/oauth.md)

**Console sessions** — In User Management, open **Sessions** to inspect login times, IP addresses and user agents. Revoke selected logins to require sign-in again, permanently delete records, or clean up inactive sessions across users. [Session management](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/interface-translation-and-updates.md#登录会话批量管理)

**Third-party account login** supports GitHub, LinuxDO, Discord, Telegram, WeChat website login, OpenID Connect and custom OAuth providers. Configure providers in System Settings. For intranet deployments, use a browser-reachable HTTP or HTTPS `PUBLIC_URL` accepted by the identity provider. Prefer HTTPS. Sign-in and new account registration are independently controlled and off by default. Existing users can link accounts in their profile. [Setup and account recovery](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/third-party-login.md) · [Module layout](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/development/module-layout.md)

**MCP client sign-in** is off by default. Enable MCP OAuth in System Settings. Local access is allowed by default. Use `http://127.0.0.1:8765/oauth/mcp` on the same machine or set `PUBLIC_URL` to a private IP origin on a trusted LAN. Turning off local access revokes local grants and requires remote HTTPS. OAuth clients connect to the separate `/oauth/mcp` endpoint, independent of token or anonymous access on `/mcp`, and both can be enabled at once. For public deployments, make sure the reverse proxy and firewall allow the `/.well-known/` discovery URLs. In Profile, open Connect MCP Client → OAuth MCP Authentication and copy the server URL. Select OAuth in your agent and bind one of your own access tokens. You can create a token on the consent screen without pasting its value into the client. Its permissions apply immediately. Unbind a client under Access Tokens. Disabling OAuth revokes every grant. [Client sign-in guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/mcp-oauth.md) · [Incremental tests](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/development/testing.md)

### Backups

`migrate-db` requires an empty target database. The six untouched sign-in providers created during initialization are accepted. Back up `DATA_DIR`, the database, the MMG home `.env`, and the original key together. The default key is stored in `secret.key`; if you set a `SECRET_KEY` environment variable instead, keep that value. Without the original key, encrypted credentials cannot be decrypted. [Backup and migration](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/operations/backup-and-migration.md)

### Upgrades

`mmg upgrade` only applies database schema migrations. Update the package itself with the tool you installed it with, for example `uv tool upgrade mcp-manager-gateway`. [CLI reference](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/reference/cli.md)

## Documentation

- **Safety and permissions** · A call marked `outcome_unknown` may already have taken effect. Check the downstream system before retrying. MMG does not automatically replay writes. [Security model](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/security/security-model.md)
- **Existing MCPs** · Import configurations or submit them for approval. [Migration guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/migrate-mcps.md)
- **Service management** · Runtime policies, isolation, and personal credentials. [Manage services](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/manage-services.md) · [OAuth](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/oauth.md)
- **Deployment** · HTTPS, CDN client IPs, databases, and version upgrades. [Deployment and upgrades](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/operations/deployment-and-upgrades.md) · [SQLite and MySQL](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/database-deployment.md)
- [Troubleshooting](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/troubleshooting/common-issues.md) · [Contributing](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/development/contributing.md) · [Full Wiki](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/README.md)

Copyright 2026 eraycc. Licensed under the [GNU Affero General Public License v3.0](https://github.com/eraycc/mcp-manager-gateway/blob/master/LICENSE).
