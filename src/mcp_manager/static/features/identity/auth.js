import { $, button, el, siteBrand, toast } from '../../core/dom.js';
import { field } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { route } from '../../core/navigation.js';
import { toggleTheme } from '../../shell/shell-controls.js';
import { signInButtons } from './identity-login.js';

export function showAuth(bootstrap, register, auth, onLogin) {
  const username = field('用户名'),
    password = field('密码', '', 'password');
  username.input.required = true;
  username.input.autocomplete = 'username';
  password.input.required = true;
  password.input.autocomplete = register ? 'new-password' : 'current-password';
  if (register) password.input.minLength = 10;
  const email = field('邮箱（可选）', '', 'email');
  const err = el('div', { class: 'error', hidden: true, role: 'alert' }),
    submit = el('button', { type: 'submit', class: 'primary' }, register ? '创建账户' : '登录');
  const form = el(
    'form',
    { class: 'stack' },
    username.node,
    password.node,
    register ? email.node : null,
    err,
    submit,
  );
  form.onsubmit = async (e) => {
    e.preventDefault();
    submit.disabled = true;
    err.hidden = true;
    try {
      await api('/auth/' + (register ? 'register' : 'login'), {
        method: 'POST',
        body: {
          username: username.input.value,
          password: password.input.value,
          ...(register ? { email: email.input.value || '' } : {}),
        },
      });
      if (register) {
        toast('账户已创建，请登录');
        auth(false);
      } else {
        const user = await api('/me');
        if (route().name !== 'oauth-consent') history.replaceState(null, '', '#/dashboard');
        await onLogin(user);
      }
    } catch (x) {
      err.textContent = x.message;
      err.hidden = false;
    } finally {
      submit.disabled = false;
    }
  };
  $('#app').replaceChildren(
    el(
      'div',
      { class: 'auth' },
      el(
        'section',
        { class: 'card' },
        siteBrand(bootstrap.title),
        el('h1', {}, register ? (!bootstrap.initialized ? '初始化管理员' : '创建账户') : '欢迎回来'),
        el(
          'p',
          { class: 'muted' },
          register
            ? !bootstrap.initialized
              ? '第一个注册账户将成为系统管理员。'
              : '创建账户后由管理员分配服务访问权限。'
            : '登录以管理服务、访问令牌和调用记录。',
        ),
        register && bootstrap.initialized && !bootstrap.registration_enabled ? null : form,
        signInButtons(bootstrap, register),
        el(
          'div',
          { class: 'actions', style: 'margin-top:20px;justify-content:space-between' },
          bootstrap.registration_enabled ||
            !bootstrap.initialized ||
            (bootstrap.oauth_registration_enabled && bootstrap.oauth_providers?.length)
            ? button(register ? '已有账户，登录' : '创建账户', () => auth(!register))
            : null,
          button('切换主题', toggleTheme),
        ),
      ),
    ),
  );
}
