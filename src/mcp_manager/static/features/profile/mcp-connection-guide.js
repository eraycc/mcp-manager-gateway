import { button, el, pretty } from '../../core/dom.js';
import { api } from '../../core/http.js';
import { copyMcpValue } from '../../core/mcp-copy.js';
import { navigate, tabPanels } from '../../core/navigation.js';
import { ownTokens, usable } from '../oauth/oauth-token.js';

function copyBlock(label, text) {
  const code = el('pre', { translate: 'no' }, text);
  return el(
    'div',
    { class: 'stack' },
    el('h3', {}, label),
    code,
    button('复制' + label, () => copyMcpValue(code, label)),
  );
}

function oauthGuide({ isAdmin, create, signal }) {
  const status = el('div', { class: 'oauth-row', 'aria-live': 'polite' });
  const address = el('div');
  const available = el('strong', { 'aria-live': 'polite' });
  const step = (title, ...content) =>
    el('section', { class: 'oauth-record' }, el('h3', {}, title), ...content);
  const node = el(
    'div',
    { class: 'oauth-panel oauth-guide stack' },
    step(
      '1 · 确认网关已开启 OAuth',
      status,
      el(
        'p',
        {},
        '请管理员前往「系统设置 → MCP OAuth 认证」开启并保存。默认允许本机和局域网接入。同机使用无需公网域名，默认地址为 http://127.0.0.1:8765/oauth/mcp。局域网使用管理员配置的私网 IP，仅在可信网络中使用 HTTP。远程接入需要 HTTPS。',
      ),
    ),
    step(
      '2 · 准备自己的访问令牌',
      available,
      el('p', {}, '按 Agent 的任务选择所需服务、工具发现模式和到期时间。也可以在登录后的授权页创建令牌。'),
      el(
        'div',
        { class: 'oauth-row' },
        button('创建访问令牌', create, 'primary'),
        button('管理访问令牌', () => navigate('tokens')),
      ),
    ),
    step(
      '3 · 在 Agent 客户端连接 MMG',
      el(
        'p',
        {},
        '添加远程 MCP 服务器，使用 Streamable HTTP，填入下方地址并选择 OAuth 自动发现。无需粘贴令牌明文。',
      ),
      address,
      el(
        'details',
        {},
        el('summary', {}, '手动配置授权参数'),
        el(
          'p',
          {},
          '基础范围为 mcp，需要离线刷新时再申请 offline_access。公开客户端令牌认证选 none，预注册客户端按管理员提供的方式填写。',
        ),
      ),
    ),
    step(
      '4 · 登录并绑定权限',
      el('p', {}, '在浏览器登录 MMG，核对账户、客户端和回调主机，选择自己的有效令牌，再点「同意授权」。'),
      el(
        'p',
        { class: 'muted' },
        'Agent 只能访问你和所选令牌共同获准的服务。权限修改同步生效，可在「访问令牌 → OAuth 客户端」单独解绑。',
      ),
    ),
  );
  let revision = 0;
  async function refresh() {
    const current = ++revision;
    status.replaceChildren('正在检查网关配置…');
    available.textContent = '';
    address.replaceChildren();
    try {
      const { mcp_oauth_enabled } = await api('/bootstrap', { signal });
      if (signal.aborted || current !== revision) return;
      status.replaceChildren(
        el('strong', {}, mcp_oauth_enabled ? '已开启 MCP OAuth 认证' : '管理员尚未开启 MCP OAuth 认证'),
      );
      if (isAdmin)
        status.append(button('配置 MCP OAuth', () => navigate('settings', { settings_tab: 'mcp-oauth' })));
      if (!mcp_oauth_enabled) {
        address.textContent = '开启后可在这里复制 MCP 地址。';
        return;
      }
      const [metadata, tokens] = await Promise.all([
        fetch('/.well-known/oauth-protected-resource/oauth/mcp', {
          signal,
          credentials: 'omit',
          cache: 'no-store',
          redirect: 'error',
        }).then((res) => (res.ok ? res.json() : null)),
        ownTokens(signal),
      ]);
      if (signal.aborted || current !== revision) return;
      const count = tokens.filter(usable).length;
      available.textContent = count
        ? '当前账户有 ' + count + ' 个可用令牌'
        : '没有可用的访问令牌，已禁用或已过期的令牌无法绑定。';
      const endpoint = metadata?.resource;
      if (!endpoint) {
        status.firstElementChild.textContent = '当前 OAuth 地址不可用';
        address.textContent = '请管理员检查「允许本机和局域网访问」开关及 PUBLIC_URL 配置。';
        return;
      }
      const code = el('code', { translate: 'no' }, endpoint);
      address.replaceChildren(
        el(
          'div',
          { class: 'oauth-value' },
          el('span', { class: 'muted' }, 'MCP 地址'),
          code,
          button('复制 MCP 地址', () => copyMcpValue(code, 'MCP 地址')),
        ),
        el(
          'details',
          {},
          el('summary', {}, '使用 Codex CLI 登录'),
          el(
            'p',
            {},
            '首次添加时若未自动发起授权，再执行登录命令。在浏览器中选择已创建的令牌。已添加同名服务器时请先核对地址，勿同时配置静态 Bearer。',
          ),
          copyBlock(
            'Codex OAuth 命令',
            'codex mcp add mmg --url ' + endpoint + '\ncodex mcp login mmg --scopes mcp,offline_access',
          ),
          el(
            'p',
            { class: 'muted' },
            '若客户端自动注册失败，可请管理员开启 DCR，再在支持该选项的 Codex 中为登录命令追加 --oauth-client-registration dcr。',
          ),
        ),
      );
    } catch {
      if (signal.aborted || current !== revision) return;
      status.replaceChildren(
        el('strong', {}, '无法确认 OAuth 接入信息，请检查网关配置。'),
        button('重试', refresh),
      );
    }
  }
  return { node, refresh };
}

export function connectionGuide(options) {
  const oauth = oauthGuide(options);
  const endpoint = location.origin + '/mcp',
    command = 'mcp-manager stdio --url ' + endpoint;
  const http =
    'POST ' +
    endpoint +
    '\nAuthorization: Bearer <你的令牌>\nMCP-Protocol-Version: 2026-07-28\nContent-Type: application/json\nAccept: application/json, text/event-stream\n\n{"jsonrpc":"2.0","id":"discover-1","method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientInfo":{"name":"my-client","version":"1.0"},"io.modelcontextprotocol/clientCapabilities":{}}}}';
  const toml = '[mcp_servers.manager]\nurl = "' + endpoint + '"\nbearer_token_env_var = "MCP_MANAGER_TOKEN"';
  const httpJson = pretty({
    mcpServers: { mmg: { type: 'http', url: endpoint, headers: { Authorization: 'Bearer <你的令牌>' } } },
  });
  const json = pretty({
    mcpServers: {
      mmg: {
        type: 'stdio',
        command: 'mmg',
        args: ['stdio', '--url', endpoint],
        env: { MCP_MANAGER_TOKEN: '<你的令牌>' },
      },
    },
  });
  const stdio =
    ['mmg', 'mcp-manager', 'mcp-manager-gateway']
      .map((name) => name + ' stdio --url ' + endpoint)
      .join('\n') +
    '\n\n# 或显式传入令牌（任一入口均支持）\n' +
    command +
    ' --token "<你的令牌>"';
  return el(
    'section',
    { class: 'card' },
    el('h2', {}, '连接 MCP 客户端'),
    el(
      'p',
      { class: 'notice' },
      '先启动 MCP Manager 网关并保持运行，再连接客户端。支持 OAuth 的 Agent 可通过浏览器登录并绑定令牌。直接使用 Bearer 或 stdio 时，请替换示例中的令牌占位符。',
    ),
    tabPanels(
      [
        [
          'http',
          'HTTP 接入',
          el(
            'div',
            { class: 'stack' },
            el(
              'p',
              {},
              '支持 Streamable HTTP 的客户端可直接连接此端点。现代 SDK 会自动使用 server/discover，并在连接旧服务时回退 initialize 握手。',
            ),
            copyBlock('HTTP mcpServers JSON', httpJson),
            copyBlock('HTTP 请求示例', http),
          ),
        ],
        [
          'codex',
          'Codex / 客户端配置',
          el(
            'div',
            { class: 'stack' },
            el(
              'p',
              {},
              'Codex 使用 config.toml。先在运行 Codex 的环境中设置 MCP_MANAGER_TOKEN；以下配置通过环境变量读取令牌。',
            ),
            copyBlock('Codex TOML', toml),
            el(
              'p',
              {},
              '采用 mcpServers JSON 配置的客户端可使用本地 stdio 桥接。将下面示例合并到客户端配置中。',
            ),
            copyBlock('客户端 JSON', json),
          ),
        ],
        ['oauth', 'OAuth MCP 认证', oauth.node],
        [
          'stdio',
          '本地 stdio',
          el(
            'div',
            { class: 'stack' },
            el(
              'p',
              {},
              '使用 uv tool 安装 MCP Manager 后，可在任意目录运行以下命令。mmg、mcp-manager 与 mcp-manager-gateway 是等效入口，任选其一。可设置环境变量 MCP_MANAGER_TOKEN，也可使用 --token 参数。',
            ),
            copyBlock('stdio mcpServers JSON', json),
            copyBlock(
              '环境变量示例',
              'PowerShell:\n$env:MCP_MANAGER_TOKEN = "<你的令牌>"\n\nLinux / macOS:\nexport MCP_MANAGER_TOKEN="<你的令牌>"',
            ),
            copyBlock('启动命令', stdio),
          ),
        ],
      ],
      {
        key: 'connect_tab',
        label: '客户端接入方式',
        onChange: (id) => {
          if (id === 'oauth') void oauth.refresh();
        },
      },
    ),
    el(
      'div',
      { class: 'notice', style: 'margin-top:20px' },
      '工具目录读取缓存，不会仅因浏览目录而启动服务。新增或修改工具后，请联系管理员刷新目录缓存。默认空闲 24 小时回收服务，可由管理员调整；stdio 桥接退出会释放该客户端连接，共享服务仍可供其他客户端使用。',
    ),
  );
}
