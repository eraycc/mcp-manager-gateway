import { badge, button, date, el, title } from '../../core/dom.js';
import { ask, check, field, formDialog, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { batchResults } from '../../core/jobs.js';
import { tablePage } from '../../core/table.js';
import { accountLinks } from '../identity/identity-login.js';
import { grants } from './grants.js';
import { cleanupSessions, sessionDialog } from './sessions.js';

export async function users(main, signal, { refresh }) {
  main.append(
    title('用户管理', '管理账户、角色和 MCP 服务授权。', [
      button('创建用户', () => userEditor(refresh), 'primary'),
    ]),
  );
  await tablePage(main, {
    path: '/users',
    signal,
    columns: [
      ['用户', (x) => el('div', {}, x.username, el('span', { class: 'subtext' }, x.email || '未设置邮箱'))],
      ['角色', (x) => badge(x.role)],
      ['服务范围', (x) => (x.scope_mode === 'all' ? '全部服务' : (x.mcp_ids?.length || 0) + ' 个服务')],
      ['状态', (x) => badge(x.disabled ? 'disabled' : 'active')],
      ['创建时间', (x) => date(x.created_at)],
    ],
    filters: [
      [
        'role',
        '角色',
        [
          ['admin', '管理员'],
          ['user', '普通用户'],
        ],
      ],
      [
        'disabled',
        '状态',
        [
          ['false', '正常'],
          ['true', '禁用'],
        ],
      ],
    ],
    rowActions: (r) => [
      sessionButton(r, signal),
      button('编辑', () => userEditor(refresh, r)),
      button(
        '删除',
        () =>
          ask('删除用户“' + r.username + '”及其访问权限？', async () => {
            await api('/users/' + r.id, { method: 'DELETE' });
            refresh();
          }),
        'danger',
      ),
    ],
    bulk: [
      ...['enable', 'disable', 'delete'].map((a, i) => [
        ['批量启用', '批量禁用', '批量删除'][i],
        (ids) =>
          ask('对 ' + ids.length + ' 个用户执行' + ['启用', '禁用', '删除'][i] + '？', () =>
            batchResults('/users/batch', ids, { action: a }),
          ),
      ]),
      ['批量会话清理', (ids) => cleanupSessions(ids, signal)],
    ],
  });
}
function sessionButton(user, signal) {
  const opener = button('会话', () => sessionDialog(user, signal, opener));
  opener.setAttribute('aria-haspopup', 'dialog');
  return opener;
}

async function userEditor(refresh, row) {
  const username = field('用户名', row?.username || ''),
    email = field('邮箱', row?.email || '', 'email'),
    password = field(row ? '新密码（留空不修改）' : '密码', '', 'password'),
    role = selectField('角色', row?.role || 'user', [
      ['user', '普通用户'],
      ['admin', '管理员'],
    ]),
    disabled = check('禁用账户', row?.disabled),
    scope = await grants(row);
  username.input.required = true;
  password.input.required = !row;
  password.input.minLength = 10;
  formDialog(
    row ? '编辑用户' : '创建用户',
    [
      el('div', { class: 'form-grid' }, username.node, email.node, password.node, role.node),
      scope.node,
      disabled.node,
      ...(row ? [await accountLinks(row.id)] : []),
    ],
    async () => {
      await api('/users' + (row ? '/' + row.id : ''), {
        method: row ? 'PATCH' : 'POST',
        body: {
          username: username.input.value,
          email: email.input.value || '',
          role: role.input.value,
          disabled: disabled.input.checked,
          ...scope.value(),
          ...(password.input.value ? { password: password.input.value } : {}),
        },
      });
      refresh();
    },
  );
}
