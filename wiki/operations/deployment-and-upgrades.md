# 部署与升级

## 单节点边界

MMG 当前设计为单节点、单网关运行时。不要用多个 worker 或多个副本共享同一套下游进程调度与数据目录。

生产部署应具备：

- 持久数据卷；
- HTTPS 反向代理；
- 正确的 `PUBLIC_URL`；
- 可恢复的数据库与 `secret.key` 备份；
- 运行下游 stdio 服务所需的依赖；
- 最小权限的操作系统账户。

## Docker Compose

~~~console
docker compose up --build -d
~~~

默认端口映射为 `127.0.0.1:8765:8765`，数据卷为 `mcp-manager-data`。容器内 stdio 命令必须安装在容器中；Node.js 等额外依赖应放进派生镜像。

上传的代理 CA 保存为 `<MCP_MANAGER_HOME>/credentials/proxy-ca.pem`（默认 home 为 `~/.mcp-manager`）。默认 Compose 使用 `MCP_MANAGER_HOME=/data` 并持久化 `/data`，会一并保留 CA。自定义部署也必须将整个 home 挂载到持久卷；否则容器重建后 CA 文件会丢失，需重新上传。备份时应包含 `credentials/`。详见[出站网络与代理](outbound-proxy.md)。

升级源码构建：

~~~console
git pull
docker compose build --pull
docker compose up -d
~~~

如果使用预构建镜像，应先拉取目标版本，再重建容器。不要在运行容器内部用 pip 或 uv 自行修改镜像内容。

## 原生服务

可以用操作系统服务管理器运行 `mmg serve`。只启动一个进程，并配置优雅停止时间，使网关有机会排空调用和关闭子进程。

反向代理应转发：

- `/mcp` 与 `/oauth/mcp`；
- `/gateway/v1`；
- `/api`；
- `/.well-known/` 下的 OAuth 发现文档；
- Web 控制台静态资源；
- 使用 CIMD 时，公开 `/oauth/client-metadata.json`，并保证浏览器可访问 OAuth 回调。

反向代理还应传递 `proxy_set_header X-Forwarded-Proto https;`（TLS 在代理终止时），否则应用看到的 scheme 是 http，OAuth 授权与令牌端点可能提示 `HTTPS required`；宝塔反代默认配置常漏这一行。

注意宝塔等面板默认常有点文件拒绝或 ACME 专用规则，会拦截 `/.well-known/`。公网部署启用 MCP OAuth 前，确认站点规则和 WAF/防火墙放行 `/.well-known/oauth-protected-resource/oauth/mcp` 与 `/.well-known/oauth-authorization-server` 并转发到 MMG，同时保留 `/.well-known/acme-challenge/` 的证书验证路径。两个地址都应返回 JSON；返回 404 时客户端无法完成 OAuth 发现，DCR/CIMD 都会不可用。

Nginx 与 `PUBLIC_URL` 的完整示例见 [OAuth 与公网 HTTPS](../guides/oauth.md#公网-https-与-nginx)。

<a name="real-client-ip"></a>

## CDN 与反向代理的真实客户端 IP

MMG 从请求的客户端地址记录新建登录会话，也用该地址进行登录限流。通过 CDN 或反向代理接入时，在 MMG 用户目录的 `.env` 或服务进程环境变量中设置 `FORWARDED_ALLOW_IPS`。它接受逗号分隔的代理 IP 和 CIDR，默认仅信任 `127.0.0.1`。显式设置 `FORWARDED_ALLOW_IPS=` 可关闭代理头信任。配置后重启 MMG。既有会话保留登录时记录的地址。

- **CDN 直连 MMG**：填入 CDN 实际使用的源站回连网段，并确认 CDN 会设置或追加 `X-Forwarded-For`。Cloudflare 的回连网段以[官方 IPv4 和 IPv6 列表](https://www.cloudflare.com/ips/)为准。
- **CDN → Nginx → MMG**：建议由 Nginx 还原客户端地址，再覆盖发给 MMG 的 `X-Forwarded-For`。这种部署只需让 MMG 信任它所看到的 Nginx 或容器网络入口地址。如果由各层代理逐跳追加地址，则将参与转发的可信代理 IP 或网段都列入 `FORWARDED_ALLOW_IPS`。Uvicorn 从右向左取第一个不在可信范围内的地址。参见 [Uvicorn 设置](https://uvicorn.dev/settings/#http)。
- **仅使用 Nginx**：让 Nginx 以 `proxy_set_header X-Forwarded-For $remote_addr;` 覆盖入站头。Docker 部署可在网关容器的进程环境中传入 `FORWARDED_ALLOW_IPS`，或配置持久数据卷内的 `/data/.env`。按容器实际看到的连接来源填写地址。

例如使用 Cloudflare 和 Nginx 时，在 Nginx 的 `server` 中引用包含 Cloudflare 官方网段的文件，文件内每个网段一条 `set_real_ip_from`，并配置客户端地址来源。将 `proxy_set_header` 添加到转发 MMG 请求的 `location`，保留原有的 TLS 和代理设置。参见 [Nginx Real IP 模块](https://nginx.org/en/docs/http/ngx_http_realip_module.html)及 [Cloudflare 访客 IP 请求头](https://developers.cloudflare.com/fundamentals/reference/http-headers/#cf-connecting-ip)。

~~~nginx
# server
include /etc/nginx/cloudflare-real-ip.conf;
real_ip_header CF-Connecting-IP;

# location /
proxy_set_header X-Forwarded-For $remote_addr;
~~~

请将信任范围限定在由部署方控制或核验的代理，避免在公网入口使用 `*`。如需记录访客的原始 IPv6 地址，请让 Cloudflare 的 Pseudo IPv4 保持 Off 或使用 Add Header。重启后通过公网域名重新登录，在 **个人资料 → 登录会话** 核对当前会话。参见 [Cloudflare Pseudo IPv4](https://developers.cloudflare.com/network/pseudo-ipv4/)。

## 软件包升级

### uv tool

~~~console
uv tool upgrade mcp-manager-gateway
mmg --version
~~~

### pip

在安装 MMG 的虚拟环境中：

~~~console
pip install --upgrade mcp-manager-gateway
mmg --version
~~~

### 源码

~~~console
git pull
uv sync --frozen --group dev
uv run mmg --version
~~~

升级前建议备份数据目录和数据库。升级后启动网关，检查健康状态、后台迁移、MCP 目录和代表性工具。

## 数据库迁移命令

~~~console
mmg upgrade
~~~

这个命令只应用数据库 Schema 迁移，不下载或安装新版本。服务启动也会初始化数据库，因此普通包升级通常不需要额外手动运行。

适合手动执行的情况：

- 运维流程要求启动应用前单独迁移；
- 需要在维护窗口中先验证数据库迁移；
- 服务进程已完全停止。

## 为什么不提供通用自更新

同一个 `mmg` 可能来自 uv tool、pip 虚拟环境、源码 checkout、系统包或 Docker 镜像。运行中的程序无法可靠判断哪个工具拥有它，也不应擅自修改宿主 Python 或容器层。

因此包升级由安装工具负责，MMG CLI 只管理应用运行和数据迁移。

部署后自检：`curl https://<域名>/.well-known/oauth-authorization-server` 与 `curl https://<域名>/.well-known/oauth-protected-resource/oauth/mcp` 均应返回 JSON（开启 MCP OAuth 时）；返回 404 多为反向代理/防火墙拦截 `/.well-known/`。
