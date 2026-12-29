import { badge, button, date, el, run, title, toast } from '../../core/dom.js';
import { ask, field } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { pagedList } from '../../core/pagination.js';
import { createTokenActions } from '../access/tokens.js';
import { accountLinks } from '../identity/identity-login.js';
import { connectionGuide } from './mcp-connection-guide.js';
import { credentialServices } from './services.js';

export async function profile(main, signal, context) {
  const { me, isAdmin, refresh, setUser } = context;
  const { tokenEditor } = createTokenActions(context);
  main.append(title('个人资料', '管理账户、登录会话与客户端连接。'));
  const display = field('显示名称', me.display_name),
    avatar = field('头像地址', me.avatar_url, 'url');
  const username = field('用户名', me.username),
    email = field('邮箱', me.email || '', 'email'),
    old = field('当前密码', '', 'password'),
    password = field(me.has_password ? '新密码（可选）' : '设置密码（可选）', '', 'password');
  username.input.required = true;
  password.input.minLength = 10;
  const form = el(
    'form',
    { class: 'card stack' },
    el('h2', {}, '账户信息'),
    el(
      'div',
      { class: 'form-grid' },
      username.node,
      email.node,
      display.node,
      avatar.node,
      me.has_password ? old.node : null,
      password.node,
    ),
    el('button', { type: 'submit', class: 'primary' }, '保存资料'),
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    run(async () => {
      setUser(
        await api('/me', {
          method: 'PATCH',
          body: {
            display_name: display.input.value,
            avatar_url: avatar.input.value,
            username: username.input.value,
            email: email.input.value || '',
            ...(password.input.value
              ? { current_password: old.input.value, password: password.input.value }
              : {}),
          },
        }),
      );
      toast('资料已保存');
      refresh();
    });
  };
  main.append(form);
  main.append(await accountLinks(null, signal));
  main.append(
    connectionGuide({ signal, isAdmin: isAdmin, create: () => tokenEditor(undefined, { forOAuth: true }) }),
  );
  const sessions = await api('/me/sessions', { signal }),
    sessionItems = Array.isArray(sessions) ? sessions : sessions.items || [],
    otherSessions = sessionItems.filter((s) => !s.current),
    activeOthers = otherSessions.filter((s) => s.active);
  const revokeAll = button('撤销全部', () =>
      ask('撤销当前会话之外的全部登录会话？其他设备需要重新登录。', async () => {
        const result = await api('/me/sessions/revoke-others', { method: 'POST' });
        toast('已撤销 ' + result.count + ' 个会话');
        refresh();
      }),
    ),
    deleteAll = button(
      '删除全部',
      () =>
        ask('永久删除当前会话之外的全部登录会话记录？其他设备会立即退出，此操作不可恢复。', async () => {
          const result = await api('/me/sessions/delete-others', { method: 'POST' });
          toast('已永久删除 ' + result.count + ' 个会话');
          refresh();
        }),
      'danger',
    );
  revokeAll.disabled = !activeOthers.length;
  deleteAll.disabled = !otherSessions.length;
  main.append(
    el(
      'section',
      { class: 'card' },
      el(
        'div',
        { class: 'toolbar' },
        el('h2', {}, '登录会话'),
        el('div', { class: 'actions' }, revokeAll, deleteAll),
      ),
      el(
        'p',
        { class: 'muted' },
        '撤销会话会立即使该登录失效；永久删除还会移除会话记录。批量操作不会影响当前会话。',
      ),
      pagedList({
        items: sessionItems,
        key: 'sessions',
        label: '会话',
        searchText: (s) => [s.user_agent, s.id, s.ip_address, date(s.created_at)].join(' '),
        filters: [
          ['current', '当前会话', (s) => s.current],
          ['active', '有效会话', (s) => s.active],
          ['revoked', '已撤销', (s) => s.revoked],
        ],
        renderItem: (s) =>
          el(
            'div',
            { class: 'toolbar session-row' },
            el(
              'div',
              { class: 'session-details' },
              el(
                'div',
                { class: 'actions' },
                s.current ? badge('当前会话') : null,
                badge(s.revoked ? '已撤销' : s.active ? '有效' : '已失效'),
              ),
              el('div', {}, '登录 IP：' + (s.ip_address || '未记录')),
              el('div', { class: 'session-agent' }, 'User-Agent：' + (s.user_agent || '未记录')),
              el('div', { class: 'muted' }, '登录时间：' + date(s.created_at)),
            ),
            s.current
              ? null
              : el(
                  'div',
                  { class: 'actions session-actions' },
                  s.active
                    ? button('撤销会话', () =>
                        ask('撤销此登录会话？该设备需要重新登录。', async () => {
                          await api('/me/sessions/' + s.id, { method: 'DELETE' });
                          toast('会话已撤销');
                          refresh();
                        }),
                      )
                    : null,
                  button(
                    '永久删除',
                    () =>
                      ask('永久删除此登录会话及其记录？该设备会立即退出，此操作不可恢复。', async () => {
                        await api('/me/sessions/' + s.id + '/permanent', { method: 'DELETE' });
                        toast('会话已永久删除');
                        refresh();
                      }),
                    'danger',
                  ),
                ),
          ),
      }),
    ),
  );
  main.append(await credentialServices(signal, refresh));
}
