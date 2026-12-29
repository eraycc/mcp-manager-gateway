import { badge, button, date, el, title, toast } from '../../core/dom.js';
import { ask, check, detail, dialog, field, formDialog, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { navigate, route } from '../../core/navigation.js';
import { tablePage } from '../../core/table.js';
import { bindings } from '../oauth/oauth-management.js';
import { grants } from './grants.js';

export function createTokenActions({ refresh, isAdmin, render }) {
  async function copyToken(row) {
    let data;
    try {
      data = await api('/tokens/' + row.id + '/secret');
    } catch (e) {
      if (e.code === 'token_secret_unavailable') {
        await tokenEditor({ ...row, secret_available: false });
        return;
      }
      throw e;
    }
    try {
      await navigator.clipboard.writeText(data.token);
      toast('令牌已复制');
    } catch {
      secret(data.token);
    }
  }
  async function tokenEditor(row, { forOAuth = false } = {}) {
    const name = field('令牌名称', row?.name || '');
    name.input.required = true;
    const scope = await grants(row),
      discovery = selectField('工具发现模式', row?.discovery_mode || 'discovery', [
        ['discovery', '按需发现工具'],
        ['native', '原生工具目录'],
      ]);
    const help = el('p', { class: 'notice' });
    const describe = () =>
      (help.textContent =
        discovery.input.value === 'discovery'
          ? '先发现 MCP 服务，再获取工具完整参数定义，最后按精确名称调用。系统设置中的混合检索配置对按需发现生效。'
          : '客户端直接获取当前令牌授权范围内的全部工具定义。');
    discovery.input.onchange = describe;
    describe();
    const expiry = field(
      '到期时间（可选）',
      row?.expires_at
        ? new Date(new Date(row.expires_at).getTime() - new Date().getTimezoneOffset() * 60000)
            .toISOString()
            .slice(0, 16)
        : '',
      'datetime-local',
    );
    const resourceTools = check('启用资源工具', row?.enable_resource_tools),
      proposalTools = check('允许 Agent 提交/查询 MCP 提案', row?.enable_mcp_proposal),
      resourceHelp = el(
        'div',
        { class: 'stack' },
        resourceTools.node,
        el(
          'p',
          { class: 'muted' },
          '启用后可通过 gateway_search_resources / gateway_read_resource 按需发现与读取资源、提示词、模板和技能。默认搜索全部类别，指定 kind=skill 可只查技能入口。此选项独立于系统的原生资源列表开关。',
        ),
      ),
      proposalHelp = el(
        'div',
        { class: 'stack' },
        proposalTools.node,
        el(
          'p',
          { class: 'muted' },
          '仅管理员 Token 可启用；新增 gateway_mcp_proposals，Agent 可单条或批量提交 MCP 配置进入审批队列，也可查询提案审核状态，不会直接创建服务。',
        ),
      ),
      disabled = check('禁用令牌', row?.disabled),
      parts = [
        name.node,
        scope.node,
        discovery.node,
        help,
        resourceHelp,
        ...(isAdmin ? [proposalHelp] : []),
        expiry.node,
      ];
    if (row) {
      if (row.oauth_count)
        parts.push(el('p', { class: 'notice' }, '权限修改将同步到已绑定客户端，禁用或轮换会撤销授权。'));
      parts.push(disabled.node);
      let data;
      if (row.secret_available) {
        try {
          data = await api('/tokens/' + row.id + '/secret');
        } catch (e) {
          if (e.code !== 'token_secret_unavailable') throw e;
        }
      }
      if (data) {
        const value = field('访问令牌值', data.token);
        value.input.readOnly = true;
        value.input.setAttribute('aria-label', '访问令牌值');
        value.input.autocomplete = 'off';
        parts.push(
          el('small', {}, '持有令牌明文者可直接通过 Bearer 访问，无需 OAuth 授权。'),
          value.node,
          button('复制令牌', () => copyToken(row)),
        );
      } else
        parts.push(
          el(
            'p',
            { class: 'notice' },
            '此令牌的原值未保存或暂时无法解密，仍可编辑其设置。轮换一次后即可回显和复制新值。',
          ),
        );
    }
    formDialog(row ? '编辑访问令牌' : '创建访问令牌', parts, async () => {
      const result = await api('/tokens' + (row ? '/' + row.id : ''), {
        method: row ? 'PATCH' : 'POST',
        body: {
          name: name.input.value,
          ...scope.value(),
          discovery_mode: discovery.input.value,
          enable_resource_tools: resourceTools.input.checked,
          ...(isAdmin ? { enable_mcp_proposal: proposalTools.input.checked } : {}),
          expires_at: expiry.input.value ? new Date(expiry.input.value).toISOString() : null,
          ...(row ? { disabled: disabled.input.checked } : {}),
        },
      });
      if (route().name === 'oauth-consent') {
        await render(result.id);
      } else {
        await refresh();
        if (result.token && !forOAuth) secret(result.token);
      }
    });
  }
  return { tokenEditor, copyToken };
}
function secret(value) {
  const box = el('code', { class: 'secret' }, value);
  dialog(
    '访问令牌',
    el(
      'div',
      { class: 'stack' },
      el('p', { class: 'notice' }, '可在访问令牌列表中再次复制，或打开编辑查看完整值。'),
      box,
      button('复制令牌', async () => {
        await navigator.clipboard.writeText(value);
        toast('已复制');
      }),
    ),
  );
}
export async function tokens(main, signal, context) {
  const { refresh, isAdmin } = context;
  const { tokenEditor, copyToken } = createTokenActions(context);
  main.append(
    title('访问令牌', '为不同客户端创建独立凭据和服务范围。', [
      button('创建令牌', () => tokenEditor(), 'primary'),
    ]),
  );
  if (isAdmin) {
    const params = route().params,
      view = selectField('令牌视图', params.get('view') || 'mine', [
        ['mine', '我的令牌'],
        ['all', '全部用户令牌'],
      ]);
    const username = field('按用户名筛选', params.get('username') || '');
    username.input.setAttribute('aria-label', '按用户名筛选');
    username.input.disabled = view.input.value !== 'all';
    const filters = el(
      'form',
      { class: 'toolbar' },
      view.node,
      username.node,
      el(
        'label',
        { class: 'filter-submit-field' },
        el('span', { class: 'field-label' }, ' '),
        el('button', { type: 'submit' }, '筛选用户'),
      ),
    );
    const apply = () => {
      const p = new URLSearchParams(params);
      p.set('view', view.input.value);
      p.set('page', '1');
      if (view.input.value === 'all' && username.input.value.trim())
        p.set('username', username.input.value.trim());
      else p.delete('username');
      if (view.input.value === 'mine') p.delete('user_id');
      navigate('tokens', p);
    };
    view.input.onchange = apply;
    filters.onsubmit = (e) => {
      e.preventDefault();
      apply();
    };
    main.append(filters);
  }
  const oauthEnabled = (await api('/bootstrap', { signal })).mcp_oauth_enabled;
  await tablePage(main, {
    path: '/tokens',
    signal,
    columns: [
      ...(oauthEnabled
        ? [['OAuth 客户端', (x) => button((x.oauth_count || 0) + ' 个客户端', () => bindings(x, refresh))]]
        : []),
      ['名称', (x) => el('div', {}, x.name, el('span', { class: 'subtext code' }, x.prefix + '…'))],
      ...(isAdmin ? [['所属用户', (x) => x.username || x.user_id]] : []),
      [
        '工具目录',
        (x) =>
          el(
            'div',
            {},
            badge(x.discovery_mode),
            el(
              'span',
              { class: 'subtext' },
              '网关工具 ' + (3 + (x.enable_resource_tools ? 2 : 0) + (x.enable_mcp_proposal ? 1 : 0)) + ' 个',
            ),
          ),
      ],
      ['范围', (x) => (x.scope_mode === 'all' ? '全部授权服务' : (x.mcp_ids?.length || 0) + ' 个服务')],
      ['状态', (x) => badge(x.disabled ? 'disabled' : 'active')],
      [
        '调用次数',
        (x) =>
          el(
            'div',
            {},
            x.call_count ?? '—',
            el(
              'span',
              { class: 'subtext' },
              '成功 ' + (x.success_count ?? '—') + ' / 失败 ' + (x.failed_count ?? '—'),
            ),
          ),
      ],
      ['到期', (x) => date(x.expires_at)],
    ],
    filters: [
      [
        'disabled',
        '状态',
        [
          ['false', '启用'],
          ['true', '禁用'],
        ],
      ],
    ],
    rowActions: (r) => [
      ...(r.secret_available ? [button('复制', () => copyToken(r))] : []),
      button('统计', async () => detail('令牌调用统计', await api('/tokens/' + r.id + '/stats'))),
      button('编辑', () => tokenEditor(r)),
      button('轮换', () =>
        ask(
          r.oauth_count ? '轮换后旧令牌失效，已授权客户端需要重新授权。' : '轮换后旧令牌立即失效。',
          async () => {
            const d = await api('/tokens/' + r.id + '/rotate', { method: 'POST' });
            secret(d.token);
            refresh();
          },
        ),
      ),
      button(
        '删除',
        () =>
          ask('删除令牌“' + r.name + '”？', async () => {
            await api('/tokens/' + r.id, { method: 'DELETE' });
            refresh();
          }),
        'danger',
      ),
    ],
    bulk: [
      ...['enable', 'disable', 'delete'].map((a, i) => [
        ['批量启用', '批量禁用', '批量删除'][i],
        (ids) =>
          ask('对 ' + ids.length + ' 个令牌执行此操作？', async () => {
            const results = [];
            for (const id of ids) {
              try {
                await api('/tokens/' + id, {
                  method: a === 'delete' ? 'DELETE' : 'PATCH',
                  ...(a === 'delete' ? {} : { body: { disabled: a === 'disable' } }),
                });
                results.push({ id, ok: true });
              } catch (e) {
                results.push({ id, ok: false, error: e.message });
              }
            }
            detail('批量操作结果', results);
            return results.every((item) => item.ok);
          }),
      ]),
    ],
  });
}
