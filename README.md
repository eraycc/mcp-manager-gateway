# MCP Manager Gateway

[![PyPI version](https://img.shields.io/pypi/v/mcp-manager-gateway?label=PyPI)](https://pypi.org/project/mcp-manager-gateway/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-manager-gateway?label=Python)](https://pypi.org/project/mcp-manager-gateway/)
[![License](https://img.shields.io/github/license/eraycc/mcp-manager-gateway?label=License)](https://github.com/eraycc/mcp-manager-gateway/blob/master/LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/eraycc/mcp-manager-gateway?label=Release)](https://github.com/eraycc/mcp-manager-gateway/releases)

[![Docker Hub](https://img.shields.io/docker/v/eraycc/mcp-manager-gateway?label=Docker%20Hub)](https://hub.docker.com/r/eraycc/mcp-manager-gateway)
[![GHCR](https://img.shields.io/badge/GHCR-eraycc%2Fmcp--manager--gateway-blue)](https://ghcr.io/eraycc/mcp-manager-gateway)

[简体中文](https://github.com/eraycc/mcp-manager-gateway/blob/master/README.zh-CN.md) · [Wiki](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/README.md)

MCP Manager Gateway (MMG) is a self-hosted MCP gateway that provides unified access to your existing MCP services. Each service only needs to be configured once, and all kinds of agents — Codex, Claude, DSH, and others — only need to connect to the same `/mcp` endpoint. Agents look up tools on demand from a cached catalog, and `lazy` services only start on the first real call.

![MMG dashboard](https://raw.githubusercontent.com/eraycc/mcp-manager-gateway/master/wiki/demo/mmg-dashboard.png)

![MMG demo](https://raw.githubusercontent.com/eraycc/mcp-manager-gateway/master/wiki/demo/mmg-demo.gif)

## Why MMG

| What you need | How MMG helps |
| --- | --- |
| **Keep agent startup light** | Agents can search the cached catalog and fetch the schemas they need. This keeps large tool catalogs out of the initial context. |
| **Control when services run** | `lazy` is the default and starts a service on its first real call. Catalog search leaves it idle. Use `eager` to keep a service running after startup, or `disabled` to block calls. |
| **Manage access in one place** | Change a server's configuration once for all connected clients. Grant access by user and token, and review calls and audit events in the console. |
| **Separate stateful instances** | `service` is the default and shares an instance among authorized users. `user` gives each user their own instance, and `session` gives each stdio session its own instance. Prefer user or session isolation for browsers and signed-in accounts. |
| **Review agent proposals before installation** | An authorized agent can batch-submit existing MCP configurations. Submitting a proposal only queues it for review. An administrator inspects and tests the configuration, then approves it before MMG creates the service. |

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

### Skills over MCP (Beta)

MMG ships with its own [agent guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/SKILL/mmg/SKILL.md) at `skill://mmg/SKILL.md`. You can read it before adding a server. After refreshing discovery, open the capability catalog from the service list or your profile. Both lists and the catalog tabs show totals for tools, resources, prompts and resource templates. The resource total includes skills. Under **Resources**, the skill resource count includes all `skill://` items, including indexes and attachments. The catalog shows the number of skill entry points separately. MMG counts a shared entry URI once per service. Click a service name in either list to copy its full name. The confirmation lasts three seconds. Drag horizontally to scroll.

- **Resource-only skills** use a `skill://…/SKILL.md` resource without a native skill manifest. Find them with `gateway_search_resources` using `{"kind":"skill"}` and follow `read_with`. They remain available through the resource protocol. Their contents have no manifest verification.
- Clients that support the extension use `skills/list`, `skills/get` and `resources/read` over HTTP or the stdio bridge.
- When both guide publication and native resource listing are on, clients can also find the guide in `resources/list` and read it through `resources/read`.
- With resource tools enabled on a discovery token, use `gateway_search_resources` with `{"keyword":"mmg"}` and follow `read_with`. The default `kind="all"` includes skills and returns one entry per shared skill URI within a service. Use `kind="skill"` for skill entries or `kind="resource"` for files.

[Resource compatibility settings](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/embedded-resources.md) have independent switches for the guide and upstream skills. Both default to on. Turning off upstream skills also blocks Agent access through ordinary resource links to upstream `skill://` entries and known skill entry files. The resource total stays unchanged. The skills section under **Resources** shows the disabled status. MMG verifies native skill files against their manifests on demand. The client decides how to display and load remote skills. Reading one never installs it or authorizes scripts. [Skills and caching](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/concepts/progressive-discovery.md)

### OAuth

OAuth keeps pre-registration, CIMD and DCR. Automatic metadata discovery requires PKCE S256. New forms let you choose offline access for background refresh. [OAuth settings](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/oauth.md)

### Backups

Back up `DATA_DIR`, the database, the MMG home `.env`, and the original key together. The default key is stored in `secret.key`; if you set a `SECRET_KEY` environment variable instead, keep that value. Without the original key, encrypted credentials cannot be decrypted. [Backup and migration](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/operations/backup-and-migration.md)

### Upgrades

`mmg upgrade` only applies database schema migrations. Update the package itself with the tool you installed it with, for example `uv tool upgrade mcp-manager-gateway`. [CLI reference](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/reference/cli.md)

## Documentation

- **Safety and permissions** · A call marked `outcome_unknown` may already have taken effect. Check the downstream system before retrying. MMG does not automatically replay writes. [Security model](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/security/security-model.md)
- **Existing MCPs** · Import configurations or submit them for approval. [Migration guide](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/migrate-mcps.md)
- **Service management** · Runtime policies, isolation, and personal credentials. [Manage services](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/manage-services.md) · [OAuth](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/guides/oauth.md)
- **Deployment** · HTTPS, CDN client IPs, databases, and version upgrades. [Deployment and upgrades](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/operations/deployment-and-upgrades.md) · [SQLite and MySQL](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/database-deployment.md)
- [Troubleshooting](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/troubleshooting/common-issues.md) · [Contributing](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/development/contributing.md) · [Full Wiki](https://github.com/eraycc/mcp-manager-gateway/blob/master/wiki/README.md)

Copyright 2026 eraycc. Licensed under the [Apache License 2.0](https://github.com/eraycc/mcp-manager-gateway/blob/master/LICENSE).
