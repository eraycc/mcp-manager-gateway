import { el, icon } from '../../core/dom.js';
import { check, field } from '../../core/forms.js';
import { copyValue, management } from './oauth-management.js';

const methods = [
  [
    'cimd',
    'CIMD 元数据文档',
    '自动识别 HTTPS 客户端文档，适合通用 AI Agent。',
    '客户端使用 HTTPS 文档地址标识自己。MMG 读取文档核对回调地址。本机和局域网也可用。网关可通过出站代理获取文档，或由管理员在下方预置已核实的文档。',
  ],
  [
    'dcr',
    'DCR 动态注册',
    '允许客户端自行注册，适合作为向后兼容的回退方案。',
    '客户端首次连接时申请客户端 ID。可在下方限制回调主机。本机客户端需要允许它实际使用的回环回调主机。',
  ],
  [
    'preregistered',
    '预注册客户端',
    '由管理员登记回调地址和认证方式。',
    '先保存设置，再在下方预注册精确回调地址。仅允许预注册客户端时，请同时关闭 CIMD 和 DCR。',
  ],
];

export function oauthSettings(original, fields, signal) {
  const panel = el('div', { class: 'stack oauth-panel' });
  const toggle = (key, label) => {
    const control = check(label, original[key]);
    fields[key] = [control.input, 'check'];
    return control;
  };
  const enabled = toggle('mcp_oauth_enabled', '启用 MCP OAuth 认证');
  const local = toggle('mcp_oauth_allow_local', '允许本机和局域网访问');
  const localPolicy = el(
    'div',
    { class: 'oauth-method' },
    local.node,
    el(
      'small',
      { class: 'muted' },
      '默认开启。允许使用与 PUBLIC_URL 一致的回环地址或私网 IP。关闭后撤销本机和局域网授权，仅允许远程 HTTPS。',
    ),
    el(
      'details',
      {},
      el('summary', {}, '如何配置本机和局域网'),
      el(
        'p',
        {},
        '同机运行可用默认地址 http://127.0.0.1:8765。局域网请将 HOST 和 PUBLIC_URL 配置为服务器的私网 IP 和实际端口，重启后在客户端使用同一地址。',
      ),
      el('p', {}, 'HTTP 会明文传输凭据，仅限可信网络。跨设备推荐使用 HTTPS。请勿把未加密的端口暴露到公网。'),
    ),
  );
  const message = el(
    'p',
    { class: 'notice' },
    'OAuth 客户端连接独立的 /oauth/mcp 地址，与 /mcp 的令牌/匿名访问互不影响，可同时开启。关闭总开关会撤销全部授权。关闭单个接入方式只限制新授权，现有授权可在下方单独解绑。',
  );
  const badge = el(
    'span',
    { class: 'badge ' + (original.mcp_oauth_enabled ? 'good' : '') },
    original.mcp_oauth_enabled ? '运行中' : '未启用',
  );
  const header = el(
    'section',
    { class: 'card stack' },
    el('div', { class: 'oauth-row' }, el('h2', {}, icon('key'), ' MCP OAuth 认证'), badge, enabled.node),
    message,
    localPolicy,
    el(
      'div',
      { class: 'oauth-methods' },
      methods.map(([key, label, help, detail]) =>
        el(
          'div',
          { class: 'oauth-method' },
          toggle('mcp_oauth_' + key + '_enabled', label).node,
          el('small', { class: 'muted' }, help),
          el('details', {}, el('summary', {}, '了解' + label), el('p', {}, detail)),
        ),
      ),
    ),
  );
  const policies = el('section', { class: 'card stack' }, el('h2', {}, '有效期与注册限制'));
  for (const [kind, title, minimum] of [
    ['access', '访问令牌', 60],
    ['refresh', '刷新令牌', 3600],
  ]) {
    const key = 'mcp_oauth_' + kind + '_token_ttl_seconds',
      control = field(title + '有效期（秒，0 为永不过期）', original[key], 'number');
    const hint = el('small', { class: 'muted' });
    Object.assign(control.input, { min: 0, required: true });
    control.input.oninput = () => {
      const seconds = Number(control.input.value);
      hint.textContent =
        seconds === 0
          ? '永不过期，直到手动解绑或禁用'
          : (seconds % 86400 === 0
              ? seconds / 86400 + ' 天'
              : seconds % 3600 === 0
                ? seconds / 3600 + ' 小时'
                : Math.round(seconds / 60) + ' 分钟') +
            ' · 无上限，非 0 时至少 ' +
            minimum +
            ' 秒';
    };
    control.input.oninput();
    control.node.append(hint);
    fields[key] = [control.input, 'number'];
    policies.append(control.node);
  }
  const strict = toggle('mcp_oauth_require_offline_access', '严格离线访问（offline_access）');
  policies.append(
    el(
      'div',
      { class: 'oauth-method' },
      strict.node,
      el(
        'small',
        { class: 'muted' },
        '开启后，仅当客户端申请并获准 offline_access 时才发放刷新令牌，否则访问令牌到期后需要重新登录。已有授权刷新时也会检查。关闭时使用兼容模式，支持刷新的客户端无需申请该范围即可获得刷新令牌。',
      ),
    ),
  );
  const hosts = 'mcp_oauth_dcr_allowed_redirect_hosts';
  const allowed = field(
    'DCR 回调主机白名单',
    original[hosts].join('\n'),
    'textarea',
    '每行一个小写主机名，不填协议或路径。留空允许所有合法回调。',
  );
  allowed.input.placeholder = 'client.example.com';
  fields[hosts] = [allowed.input, 'hosts'];
  policies.append(allowed.node);
  const urls = el('section', { class: 'card stack' }, el('h2', {}, '连接与发现'));
  const admin = management(original, signal, ({ origin, ready, local }) => {
    urls.replaceChildren(el('h2', {}, '连接与发现'));
    if (original.mcp_oauth_enabled) {
      badge.textContent = ready ? '运行中' : '等待配置';
      badge.className = ready ? 'badge good' : 'badge';
    }
    if (!ready) {
      urls.append(
        el(
          'p',
          { class: 'notice' },
          local
            ? '当前 PUBLIC_URL 是本地地址。请开启本机和局域网访问并保存，或改用远程 HTTPS 地址。'
            : '请配置有效的 PUBLIC_URL 并重启。支持 HTTPS、回环地址和局域网私网 IP。',
        ),
      );
      return;
    }
    if (local)
      urls.append(
        el(
          'p',
          { class: 'notice' },
          local === 'loopback'
            ? '本机连接 · 请在运行 MMG 的设备上启动客户端。'
            : '局域网连接 · 仅允许回环或私网来源。',
        ),
      );
    urls.append(
      copyValue('OAuth MCP 地址', origin + '/oauth/mcp'),
      copyValue('Issuer', origin),
      copyValue('资源元数据', origin + '/.well-known/oauth-protected-resource/oauth/mcp'),
      copyValue('授权服务器', origin + '/.well-known/oauth-authorization-server'),
      el(
        'small',
        { class: 'muted' },
        '在支持 OAuth 的 MCP 客户端中填入上方地址并选择自动发现。基础范围为 mcp，需要离线刷新时可另申请 offline_access。',
      ),
    );
  });
  urls.classList.add('oauth-urls');
  panel.append(header, policies, urls, admin.node);
  return { node: panel, activate: admin.activate };
}
