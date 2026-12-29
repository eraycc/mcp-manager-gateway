import { button, el, run, toast } from '../../core/dom.js';
import { check, field, formDialog, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { copyMcpValue } from '../../core/mcp-copy.js';
import { mark } from './identity-login.js';

const path = '/oauth-identity-providers';
const guides = {
  github: [
    'GitHub Developer Settings',
    'https://github.com/settings/developers',
    '创建 OAuth App，填写 Homepage URL 和 Authorization callback URL。',
  ],
  linuxdo: ['LinuxDO Connect', 'https://connect.linux.do/', '登记应用回调地址，按需要设置最低信任等级。'],
  telegram: [
    'BotFather',
    'https://t.me/BotFather',
    '在机器人 Web Login 中登记站点和回调地址，使用 OIDC 客户端凭据，不要填写 Bot Token。',
  ],
  discord: [
    'Discord Developer Portal',
    'https://discord.com/developers/applications',
    '在 OAuth2 的 Redirects 中添加完整回调地址。',
  ],
  wechat: [
    '微信开放平台',
    'https://open.weixin.qq.com/',
    '申请开通网站应用微信登录权限，登记回调域名，填写 AppID 和 AppSecret。',
  ],
  oidc: ['身份平台控制台', '', '注册授权码客户端，登记回调地址，使用发现文档填充并核对签发者。'],
  custom: [
    '自定义 OAuth 应用',
    '',
    '使用授权码流程。身份字段必须为长期稳定的唯一 ID，请勿使用邮箱或用户名。',
  ],
};

function copyRow(label, value) {
  const code = el('code', { translate: 'no' }, value);
  return el(
    'div',
    { class: 'idp-copy' },
    el('small', { class: 'muted' }, label),
    code,
    button('复制', () => copyMcpValue(code, label)),
  );
}

function guide(provider, origin) {
  const [label, link, help] = guides[provider.preset_key];
  return el(
    'div',
    { class: 'idp-guide' },
    link
      ? el('a', { href: link, target: '_blank', rel: 'noopener noreferrer' }, label + ' ↗')
      : el('strong', {}, label),
    el('small', {}, help),
    origin
      ? [
          copyRow('应用主页', origin),
          copyRow('授权回调', provider.callback_url),
          provider.preset_key === 'wechat' ? copyRow('回调域名', new URL(origin).hostname) : null,
        ]
      : el('p', { class: 'error' }, '请先配置 PUBLIC_URL'),
  );
}

const presets = {
  gitlab: {
    name: 'GitLab',
    authorization_endpoint: 'https://gitlab.com/oauth/authorize',
    token_endpoint: 'https://gitlab.com/oauth/token',
    userinfo_endpoint: 'https://gitlab.com/api/v4/user',
    scopes: 'read_user',
  },
  gitea: {
    name: 'Gitea',
    authorization_endpoint: 'https://git.example.com/login/oauth/authorize',
    token_endpoint: 'https://git.example.com/login/oauth/access_token',
    userinfo_endpoint: 'https://git.example.com/api/v1/user',
    username_field: 'login',
    display_name_field: 'full_name',
    scopes: 'read:user',
  },
  keycloak: { name: 'Keycloak', issuer: 'https://id.example.com/realms/example', protocol: 'oidc' },
  authentik: { name: 'Authentik', issuer: 'https://id.example.com/application/o/example/', protocol: 'oidc' },
  oidc: { name: 'OpenID Connect', protocol: 'oidc' },
};

function policyEditor(policy) {
  const mode = selectField('匹配条件', policy?.mode || 'all', [
    ['all', '全部满足'],
    ['any', '任一满足'],
  ]);
  const list = el('div', { class: 'stack' }),
    rows = new Map();
  function append(rule) {
    const key = field('字段路径', rule?.field || '');
    key.input.placeholder = 'profile.active';
    key.input.required = true;
    const op = selectField('比较方式', rule?.op || 'eq', [
      ['eq', '等于'],
      ['contains', '数组包含'],
      ['gte', '整数至少为'],
    ]);
    const type = selectField('值类型', typeof (rule?.value ?? ''), [
      ['string', '文本'],
      ['number', '整数'],
      ['boolean', '布尔值'],
    ]);
    const expected = field('目标值', String(rule?.value ?? ''));
    expected.input.required = true;
    const node = el(
      'div',
      { class: 'idp-guide' },
      el('div', { class: 'form-grid' }, key.node, op.node, type.node, expected.node),
      button(
        '移除条件',
        () => {
          rows.delete(node);
          node.remove();
        },
        'danger',
      ),
    );
    rows.set(node, () => {
      let value = expected.input.value;
      if (type.input.value === 'number') {
        if (!/^-?\\d+$/.test(value) || !Number.isSafeInteger(Number(value)))
          throw Error('请输入安全范围内的整数');
        value = Number(value);
      } else if (type.input.value === 'boolean') {
        if (!['true', 'false'].includes(value)) throw Error('布尔值应填写 true 或 false');
        value = value === 'true';
      }
      if (op.input.value === 'gte' && type.input.value !== 'number') throw Error('至少为条件需要整数');
      return { field: key.input.value.trim(), op: op.input.value, value };
    });
    list.append(node);
  }
  for (const rule of policy?.rules || []) append(rule);
  return {
    node: el(
      'div',
      { class: 'stack' },
      el('h3', {}, '登录准入条件'),
      el('small', { class: 'muted' }, '留空不限制。只比较平台返回的字段，缺失字段不匹配。最多 16 个条件。'),
      mode.node,
      list,
      button('添加条件', () => {
        if (rows.size < 16) append();
      }),
    ),
    value: () => ({ mode: mode.input.value, rules: [...rows.values()].map((read) => read()) }),
  };
}

function editor(row, origin, reload) {
  const custom = !row || row.preset_key === 'custom';
  const controls = {},
    sections = [],
    policy = policyEditor(row?.access_policy);
  const add = (key, title, value = '', type = 'text') => {
    const current = row?.[key] ?? value;
    const control = Array.isArray(type)
      ? selectField(title, current, type)
      : type === 'check'
        ? check(title, current)
        : field(title, current, type);
    control.input.setAttribute('aria-label', title);
    controls[key] = { ...control, type };
    return control.node;
  };
  const value = (key) => controls[key].input.value;
  const write = (values) => {
    for (const [key, v] of Object.entries(values)) {
      const control = controls[key];
      if (control) control.input[control.type === 'check' ? 'checked' : 'value'] = v;
    }
  };
  const group = (...nodes) => el('div', { class: 'form-grid' }, nodes);
  const slug = add('slug', '平台标识', '');
  controls.slug.input.readOnly = !!row;
  controls.slug.input.required = true;
  controls.slug.input.placeholder = 'company-sso';
  if (!row) {
    const template = selectField('快速填充', '', [
      ['', '手动填写'],
      ...Object.entries(presets).map(([k, v]) => [k, v.name]),
    ]);
    sections.push(template.node);
    template.input.onchange = () => {
      const key = template.input.value;
      const preset = presets[key] || {};
      write({
        slug: key,
        name: '',
        protocol: 'oauth2',
        authorization_endpoint: '',
        token_endpoint: '',
        userinfo_endpoint: '',
        scopes: '',
        issuer: '',
        jwks_uri: '',
        discovery_url: '',
        user_id_field: 'id',
        username_field: 'username',
        display_name_field: 'name',
        avatar_field: 'avatar_url',
        ...preset,
      });
      controls.protocol.input.onchange();
      controls.slug.input.oninput();
    };
  }
  sections.push(
    group(
      add('name', '显示名称'),
      slug,
      add('sort_order', '显示顺序', 100, 'number'),
      add('enabled', '启用此平台', false, 'check'),
    ),
    group(add('icon_url', '图标地址（HTTPS）'), add('homepage_url', '平台主页（HTTPS）')),
    add('description', '平台说明'),
  );
  controls.name.input.required = true;
  const instructions = el('div');
  controls.slug.input.oninput = () => {
    instructions.replaceChildren(
      guide(
        row || {
          preset_key: 'custom',
          callback_url: origin + '/api/auth/oauth/' + (value('slug').toLowerCase() || '<slug>') + '/callback',
        },
        origin,
      ),
    );
  };
  controls.slug.input.oninput();
  const wx = row?.preset_key === 'wechat';
  sections.push(
    instructions,
    group(
      add('client_id', wx ? 'AppID' : 'Client ID'),
      add('client_secret', wx ? 'AppSecret' : 'Client Secret', '', 'password'),
    ),
    el(
      'small',
      { class: 'muted' },
      row?.has_client_secret
        ? '密钥已加密保存。留空保持不变。'
        : '密钥保存后无法查看。请先核对回调，再保存并启用平台。',
    ),
  );
  controls.client_secret.input.autocomplete = 'new-password';
  if (row?.preset_key === 'linuxdo') sections.push(add('min_trust_level', '最低信任等级', 0, 'number'));
  {
    sections.push(
      el('h3', {}, '协议与端点'),
      group(
        add('protocol', '登录协议', 'oauth2', [
          ['oauth2', 'OAuth 2.0'],
          ['oidc', 'OpenID Connect'],
        ]),
        add('auth_style', '令牌端点认证', 'basic', ['basic', 'post', 'none']),
      ),
      add('use_pkce', '使用 PKCE S256', true, 'check'),
      el('small', { class: 'muted' }, '仅在平台明确不支持 PKCE 时关闭。无密钥客户端必须启用。'),
    );
    const status = el('small', { 'aria-live': 'polite' });
    const discovery = el(
      'div',
      { class: 'idp-guide' },
      add('issuer', 'Issuer 签发者'),
      add('discovery_url', 'Discovery URL（可选）'),
      button('自动发现端点', async () => {
        status.textContent = '正在获取…';
        try {
          const data = await api(path + '/discovery', {
            method: 'POST',
            body: { issuer: value('issuer'), discovery_url: value('discovery_url') },
          });
          write({ userinfo_endpoint: '', ...data });
          status.textContent = '已填入端点，请核对域名后保存。';
        } catch (e) {
          status.textContent = e.message;
        }
      }),
      status,
      add('jwks_uri', 'JWKS 公钥地址'),
    );
    sections.push(
      discovery,
      add('authorization_endpoint', '授权端点'),
      add('token_endpoint', '令牌端点'),
      add('userinfo_endpoint', '用户信息端点'),
      add('scopes', '授权范围（以空格分隔）'),
      el('h3', {}, '用户信息映射'),
      el('small', { class: 'muted' }, '支持嵌套路径，例如 data.user.id。身份来源已有绑定时不可修改。'),
      group(
        add('user_id_field', '唯一 ID 字段', 'id'),
        add('username_field', '用户名字段', 'username'),
        add('display_name_field', '显示名字段', 'name'),
        add('email_field', '邮箱字段', 'email'),
        add('avatar_field', '头像字段', 'avatar_url'),
      ),
    );
    controls.protocol.input.disabled = !custom;
    const toggle = () => {
      const oidc = value('protocol') === 'oidc';
      discovery.hidden = !oidc;
      controls.user_id_field.input.readOnly = oidc;
      if (oidc) write({ user_id_field: 'sub' });
    };
    controls.protocol.input.onchange = () => {
      if (value('protocol') === 'oidc')
        write({
          scopes: 'openid profile email',
          username_field: 'preferred_username',
          avatar_field: 'picture',
        });
      else write({ user_id_field: 'id', issuer: '', discovery_url: '', jwks_uri: '' });
      toggle();
    };
    toggle();
    if (row?.binding_count) {
      for (const key of [
        'client_id',
        'issuer',
        'authorization_endpoint',
        'token_endpoint',
        'userinfo_endpoint',
        'jwks_uri',
        'user_id_field',
        'discovery_url',
      ]) {
        controls[key].input.readOnly = true;
      }
      controls.protocol.input.disabled = true;
      discovery.querySelector('button').disabled = true;
      sections.push(
        el('p', { class: 'notice' }, '已有账号绑定，身份来源和唯一 ID 字段已锁定。更换来源请新建平台。'),
      );
    }
  }
  sections.push(policy.node);
  if (row && row.preset_key !== 'custom' && Object.keys(row.preset_defaults || {}).length) {
    sections.push(
      el(
        'div',
        { class: 'idp-guide' },
        el(
          'small',
          { class: 'muted' },
          row.customized?.length
            ? '协议字段已手动修改（' + row.customized.join('、') + '），与预设不一致。'
            : '协议字段与预设一致。',
        ),
        row.binding_count
          ? null
          : button('重置为预设默认值', () => {
              if (!confirm('将协议与端点字段恢复为预设默认值？保存后生效。')) return;
              write(row.preset_defaults);
              toast('已填入预设默认值，保存后生效');
            }),
      ),
    );
  }
  formDialog(row ? '配置 ' + row.name : '新增身份平台', sections, async () => {
    const body = {};
    for (const [k, { type, input }] of Object.entries(controls)) {
      if (row && k === 'slug') continue;
      body[k] =
        type === 'check'
          ? input.checked
          : type === 'number'
            ? Number(input.value)
            : k === 'client_secret'
              ? input.value
              : input.value.trim();
    }
    body.access_policy = policy.value();
    if (row) body.revision = row.revision;
    if (
      row?.enabled &&
      !body.enabled &&
      row.binding_count &&
      !confirm('停用后有 ' + row.binding_count + ' 个绑定账号无法通过该平台登录，仍然停用吗？')
    )
      throw Error('配置未变更');
    await api(path + (row ? '/' + row.id : ''), { method: row ? 'PATCH' : 'POST', body });
    await reload();
    toast('平台配置已保存');
  });
}

export function identitySettings(original, fields, signal) {
  const node = el('div', { class: 'stack idp-panel' });
  const toggle = (key, label, desc) => {
    const control = check(label, original[key]);
    fields[key] = [control.input, 'check'];
    return el('div', { class: 'idp-option' }, control.node, el('small', { class: 'muted' }, desc));
  };
  const overview = el('div', { class: 'idp-origin' });
  const grid = el('div', { class: 'idp-grid' });
  let started = false,
    origin = '';
  const count = el('span', { class: 'badge blue' });
  const load = async () => {
    const result = await api(path, { signal });
    origin = result.origin;
    count.textContent =
      result.items.filter((p) => p.enabled).length + ' / ' + result.items.length + ' 已启用';
    overview.replaceChildren(
      origin
        ? copyRow('登录回调基址 PUBLIC_URL', origin)
        : el(
            'p',
            { class: 'notice' },
            '请设置有效的 PUBLIC_URL，仅填写 HTTP 或 HTTPS 地址和端口，不包含路径。',
          ),
      el(
        'small',
        { class: 'muted' },
        origin.startsWith('http:')
          ? '可使用本机或内网 HTTP 地址，须由第三方平台接受并能从登录浏览器访问。HTTP 会明文传输登录信息，建议使用 HTTPS。'
          : '修改地址后，请同步更新每个平台登记的回调地址。',
      ),
    );
    const items = [...result.items].sort(
      (a, b) => a.sort_order - b.sort_order || a.slug.localeCompare(b.slug),
    );
    grid.replaceChildren(
      ...items.map((p) => {
        const state = p.enabled ? '已启用' : p.client_id ? '已停用' : '待配置';
        const change = async () => {
          if (
            p.enabled &&
            p.binding_count &&
            !confirm('停用将影响 ' + p.binding_count + ' 个账号的后续登录。已有会话和绑定将保留。继续吗？')
          )
            return;
          if (!p.enabled && !p.client_id) return editor(p, origin, load);
          await api(path + '/' + p.id, {
            method: 'PATCH',
            body: { enabled: !p.enabled, revision: p.revision },
          });
          await load();
        };
        const remove = () =>
          formDialog(
            '删除身份平台',
            [el('p', {}, '确认删除 ' + p.name + '？已有绑定的平台无法删除。')],
            async () => {
              await api(path + '/' + p.id, { method: 'DELETE' });
              await load();
            },
            { saveLabel: '确认删除' },
          );
        return el(
          'article',
          { class: 'idp-provider', 'data-provider': p.slug },
          el(
            'div',
            { class: 'idp-line' },
            mark(p),
            el('strong', {}, p.name),
            el('span', { class: 'badge ' + (p.enabled ? 'good' : '') }, state),
          ),
          el(
            'small',
            { class: 'muted' },
            (p.preset_key === 'custom' ? '自定义' : '预设') +
              ' · ' +
              p.slug +
              ' · ' +
              p.binding_count +
              ' 个绑定 · 排序 ' +
              p.sort_order,
          ),
          p.description ? el('p', {}, p.description) : null,
          el('details', {}, el('summary', {}, '接入指南与回调地址'), guide(p, origin)),
          el(
            'div',
            { class: 'idp-line' },
            button('配置', () => editor(p, origin, load)),
            button(p.enabled ? '停用' : '启用', change),
            p.preset_key === 'custom' ? button('删除', remove, 'danger') : null,
          ),
        );
      }),
    );
  };
  node.append(
    el(
      'section',
      { class: 'card stack' },
      el('h2', {}, '第三方登录'),
      el(
        'div',
        { class: 'idp-grid' },
        toggle('oauth_login_enabled', '启用第三方登录', '允许已绑定账号登录，关闭后保留绑定和已有会话。'),
        toggle(
          'oauth_registration_enabled',
          '允许第三方注册',
          '独立于密码注册。关闭后新用户须先登录已有账号再绑定。',
        ),
      ),
      overview,
      el('small', { class: 'muted' }, '以上开关由「保存设置」生效。下方的平台配置单独保存。'),
    ),
    el(
      'div',
      { class: 'idp-line idp-platforms-head' },
      el('h2', {}, '身份平台'),
      count,
      button('新增身份平台', () => editor(null, origin, load), 'primary'),
    ),
    grid,
  );
  return {
    node,
    activate() {
      if (!started) {
        started = true;
        run(load);
      }
    },
  };
}
