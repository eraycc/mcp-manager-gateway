import { button, date, el, icon } from '../../core/dom.js';
import { api } from '../../core/http.js';
import { route } from '../../core/navigation.js';
import { ownTokens, usable } from './oauth-token.js';

export async function consent(main, create, signal, preferredToken) {
  const request_id = route().params.get('request_id');
  if (!request_id || window.top !== window.self) throw Error('请在独立窗口重新发起授权。');
  const [info, tokens] = await Promise.all([
    api('/oauth-consent?' + new URLSearchParams({ request_id }), { signal }),
    ownTokens(signal),
  ]);
  const select = el('select', { 'aria-label': '绑定访问令牌' });
  for (const t of tokens) {
    const expired = t.expires_at && Date.parse(t.expires_at) <= Date.now();
    const state = t.disabled ? '已禁用' : expired ? '已过期' : '启用';
    const scope = t.scope_mode === 'all' ? '全部授权服务' : t.mcp_ids.length + ' 个服务';
    select.append(
      el(
        'option',
        { value: t.id, disabled: !usable(t) },
        [t.name, scope, t.discovery_mode, t.expires_at ? date(t.expires_at) : '长期有效', state].join(' · '),
      ),
    );
  }
  const selected =
    tokens.find((t) => usable(t) && t.id === (preferredToken || info.selected)) || tokens.find(usable);
  if (selected) select.value = selected.id;
  const decide = async (decision) => {
    const result = await api('/oauth-consent', {
      method: 'POST',
      body: { request_id, decision, api_token_id: select.value },
    });
    location.replace(result.redirect);
  };
  const approve = button('同意授权', () => decide('approve'), 'primary');
  const summary = el('div', { class: 'oauth-record', 'aria-live': 'polite' });
  const describe = () => {
    const token = tokens.find((t) => t.id === select.value && usable(t));
    approve.disabled = !token;
    if (!token) {
      summary.replaceChildren(
        el('strong', {}, '没有可用的访问令牌'),
        el('p', {}, tokens.length ? '已有令牌已禁用或已过期，请创建新令牌。' : '请先创建自己的访问令牌。'),
        el('p', {}, '仅选择 Agent 需要的服务。创建后将自动选中新令牌，核对权限后再同意授权。'),
      );
      return;
    }
    const scope =
      token.scope_mode === 'all'
        ? '全部获授权服务（含未来新增）'
        : token.mcp_ids.length
          ? '已指定 ' + token.mcp_ids.length + ' 个服务'
          : '未选择服务，Agent 将无法调用下游服务。';
    summary.replaceChildren(
      el('strong', {}, '绑定后的权限'),
      el('p', {}, scope),
      el(
        'p',
        { class: 'muted' },
        [
          token.discovery_mode === 'native' ? '原生工具目录' : '按需发现工具',
          token.enable_resource_tools ? '资源工具已开启' : '资源工具已关闭',
          token.enable_mcp_proposal ? '可提交和查询提案' : null,
          token.expires_at ? date(token.expires_at) + ' 到期' : '长期有效',
        ]
          .filter(Boolean)
          .join(' · '),
      ),
    );
  };
  select.addEventListener('change', describe);
  describe();
  main.append(
    el('div', { class: 'oauth-symbol' }, icon('link')),
    el('h1', {}, '授权访问 MCP'),
    el('p', {}, '当前账户 ', el('strong', {}, info.username)),
    el('p', { class: 'oauth-who' }, '客户端自报名称 ', el('bdi', {}, info.client_name)),
    el('p', {}, '客户端主机或标识 ', el('code', {}, info.client_host)),
    el('p', {}, '回调主机 ', el('strong', {}, info.redirect_host)),
    info.loopback
      ? el('p', { class: 'notice' }, '回调将打开本机应用。请确认这是你刚刚启动的客户端。')
      : el('p', {}, '请核对主机名，陌生客户端请拒绝。'),
    el(
      'p',
      {},
      '允许客户端发现并调用令牌范围内的工具。',
      info.allow_refresh
        ? '允许离线刷新，客户端可在你离线时继续访问。'
        : '不发放刷新令牌，到期后需重新授权。',
    ),
    el('p', {}, '修改令牌权限将同步生效。可在访问令牌页随时解绑。'),
    selected ? el('label', {}, '绑定访问令牌', select) : null,
    summary,
    el(
      'div',
      { class: 'oauth-row' },
      button('创建访问令牌', create, selected ? '' : 'primary'),
      button('拒绝', () => decide('deny')),
      approve,
    ),
  );
}
