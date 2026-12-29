import { button, date, el, toast } from '../../core/dom.js';
import { field, formDialog } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { route } from '../../core/navigation.js';

const marks = { github: 'GH', linuxdo: 'LD', discord: 'D', telegram: 'TG', wechat: '微', oidc: 'ID' };
export function mark(provider) {
  const type = provider.preset_key;
  const badge = el(
    'span',
    { class: 'idp-mark idp-' + type, 'aria-hidden': 'true' },
    marks[type] || provider.name.slice(0, 1).toUpperCase(),
  );
  if (provider.icon_url) {
    const img = el('img', {
      src: provider.icon_url,
      alt: '',
      referrerpolicy: 'no-referrer',
      loading: 'lazy',
    });
    img.onload = () => badge.replaceChildren(img);
  }
  return badge;
}

function start(provider) {
  const url = new URL('/api/auth/oauth/' + provider.slug + '/start', location.origin);
  const current = route();
  if (current.name === 'oauth-consent') url.searchParams.set('request_id', current.params.get('request_id'));
  location.assign(url);
}

export function signInButtons(bootstrap, register) {
  const providers = [...(bootstrap.oauth_providers || [])].sort(
    (a, b) => a.sort_order - b.sort_order || a.slug.localeCompare(b.slug),
  );
  if (!providers.length || (register && !bootstrap.oauth_registration_enabled)) return null;
  const action = register ? '注册' : '登录';
  const grid = el('div', { class: 'idp-buttons' });
  for (const item of providers) {
    const label = '使用 ' + item.name + ' ' + action;
    const control = button(item.name, () => start(item), 'idp-login');
    control.prepend(mark(item));
    control.setAttribute('aria-label', label);
    control.title = label;
    grid.append(control);
  }
  return el('div', { class: 'idp-choices' }, el('div', { class: 'idp-separator' }, '第三方' + action), grid);
}

async function pending(body) {
  const res = await fetch(
    '/api/auth/oauth/pending',
    body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }
      : { cache: 'no-store' },
  );
  const result = await res.json();
  if (!res.ok) throw Error(result.detail || '请重新发起登录');
  return result;
}

export async function onboarding(root) {
  const card = el('section', { class: 'card stack notranslate', translate: 'no' });
  root.replaceChildren(el('div', { class: 'auth idp-onboarding' }, card));
  const back = button('返回登录', () => location.replace('/'));
  if (route().name === 'oauth-error') {
    card.append(
      el('h1', {}, '第三方登录未完成'),
      el('p', {}, route().params.get('reason') || '请重试'),
      back,
    );
    return;
  }
  try {
    const info = await pending();
    const name = field('用户名', info.username),
      email = field('邮箱', info.email, 'email'),
      display = field('显示名称', info.display_name),
      avatar = field('头像地址', info.avatar_url, 'url'),
      password = field('设置密码（可选）', '', 'password');
    name.input.required = true;
    name.input.minLength = 3;
    name.input.maxLength = 64;
    password.input.minLength = 10;
    password.input.autocomplete = 'new-password';
    const preview = el('img', {
      class: 'idp-photo',
      referrerpolicy: 'no-referrer',
      alt: '头像预览',
      hidden: true,
    });
    preview.onerror = () => (preview.hidden = true);
    avatar.input.oninput = () => {
      const url = avatar.input.value;
      preview.hidden = !url.startsWith('https://');
      if (!preview.hidden) preview.src = url;
    };
    avatar.input.oninput();
    const error = el('div', { class: 'error', role: 'alert', hidden: true });
    const submit = el('button', { type: 'submit', class: 'primary' }, '确认创建账户');
    const form = el(
      'form',
      { class: 'stack' },
      name.node,
      email.node,
      display.node,
      avatar.node,
      password.node,
      el(
        'small',
        { class: 'muted' },
        '留空后只能通过已绑定平台登录，可在个人资料补设密码。已有账号请返回登录，再到个人资料绑定。',
      ),
      error,
      submit,
    );
    form.onsubmit = async (e) => {
      e.preventDefault();
      submit.disabled = true;
      try {
        const result = await pending({
          csrf: info.csrf,
          username: name.input.value,
          email: email.input.value,
          display_name: display.input.value,
          avatar_url: avatar.input.value,
          password: password.input.value,
        });
        location.replace(result.redirect);
        location.reload();
      } catch (exc) {
        error.hidden = false;
        error.textContent = exc.message;
        submit.disabled = false;
      }
    };
    card.append(
      preview,
      el('h1', {}, '完善账户资料'),
      el('span', { class: 'muted' }, '通过 ' + info.provider + ' 注册 · 15 分钟内有效'),
      form,
      back,
    );
  } catch (exc) {
    card.append(el('p', { class: 'error' }, exc.message), back);
  }
}

export async function accountLinks(userId, signal) {
  const admin = !!userId;
  const path = admin ? '/users/' + userId + '/oauth-bindings' : '/me/oauth-bindings';
  const root = el('section', { class: 'stack idp-links' + (admin ? '' : ' card') });
  async function load() {
    const data = await api(path, { signal });
    root.replaceChildren(el('h2', {}, '第三方账号'));
    if (!data.items.length && !data.available.length) {
      if (!admin && data.has_password) {
        root.hidden = true;
        return;
      }
      root.append(el('small', { class: 'muted' }, '暂无绑定'));
    }
    if (!data.has_password)
      root.append(
        el(
          'p',
          { class: 'notice' },
          admin
            ? '此用户未设置密码。移除最后一种登录方式前请先协助用户设置密码。'
            : '当前账户使用第三方登录。可在账户信息设置密码，避免平台停用后无法登录。',
        ),
      );
    function confirm(action, provider, link) {
      const pass = field('当前密码', '', 'password');
      pass.input.autocomplete = 'current-password';
      const unlink = action === '解绑' || action === '移除';
      const warning = unlink
        ? '将移除此平台的绑定，已有会话仍有效。'
        : action === '换绑'
          ? '完成第三方授权后将替换当前绑定。'
          : '将前往平台确认账号。';
      const parts = [el('p', {}, warning)];
      if (!admin) parts.push(data.has_password ? pass.node : el('small', {}, '需要在最近 10 分钟内登录。'));
      formDialog(
        action + ' ' + provider.name,
        parts,
        async () => {
          const body = admin ? {} : { current_password: pass.input.value };
          if (unlink) {
            const remove = () => api(path + '/' + link.id, { method: 'DELETE', body });
            try {
              await remove();
            } catch (e) {
              if (
                !admin ||
                e.status !== 409 ||
                !window.confirm('此操作将使用户无法登录，之后需要管理员重置密码。仍然移除吗？')
              )
                throw e;
              body.confirm_lockout = true;
              await remove();
            }
            await load();
            toast('已解除绑定');
          } else {
            const next = await api(path + '/' + provider.id + '/start', { method: 'POST', body });
            location.assign(next.url);
          }
        },
        { saveLabel: '确认' + action },
      );
    }
    for (const item of data.items) {
      const p = item.provider;
      root.append(
        el(
          'article',
          { class: 'idp-link' },
          el(
            'div',
            { class: 'idp-line' },
            mark(p),
            el('strong', {}, p.name),
            el(
              'span',
              { class: 'badge ' + (item.active ? 'good' : '') },
              item.active ? '已绑定' : '登录已停用',
            ),
            !admin && item.active ? button('换绑', () => confirm('换绑', p, item)) : null,
            button(admin ? '移除' : '解绑', () => confirm(admin ? '移除' : '解绑', p, item), 'danger'),
          ),
          el(
            'div',
            { class: 'idp-line' },
            item.provider_avatar_url
              ? el('img', {
                  class: 'idp-photo',
                  src: item.provider_avatar_url,
                  referrerpolicy: 'no-referrer',
                  alt: '',
                })
              : null,
            el('bdi', {}, item.provider_username || item.provider_display_name || '未提供用户名'),
            el('span', { class: 'code' }, 'ID ' + item.provider_user_id),
            el('span', {}, item.provider_email || '未提供邮箱'),
          ),
          el(
            'small',
            { class: 'muted' },
            '绑定于 ' + date(item.created_at) + ' · 最近登录 ' + date(item.last_login_at),
          ),
        ),
      );
    }
    if (data.available.length)
      root.append(
        el(
          'div',
          { class: 'idp-line' },
          data.available.map((p) => {
            const btn = button('绑定 ' + p.name, () => confirm('绑定', p));
            btn.prepend(mark(p));
            return btn;
          }),
        ),
      );
  }
  await load();
  return root;
}
