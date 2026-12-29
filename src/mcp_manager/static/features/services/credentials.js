import { button, el, toast } from '../../core/dom.js';
import { dialog, field, formDialog } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { oauthFields } from './oauth-fields.js';

export const credentialStateLabel = (state) =>
  ({
    not_required: '无需配置',
    missing: '未配置',
    pending_authorization: '待授权',
    expired: '授权已过期',
    needs_reauth: '需要重新授权',
    discovering: '发现中',
    ready: '可用',
    failed: '发现失败',
  })[state] || state;

function personalRefreshControls(service, initial, onChange) {
  if (!initial.refresh_supported) return null;
  const root = el('section', { class: 'stack personal-capability-refresh' });
  const draw = (status, message = '', failed = false) => {
    const changed = status.revision !== service.revision,
      control = button('刷新能力缓存', async () => {
        let next = status,
          text = '',
          error = false;
        try {
          const value = await api('/mcps/' + service.id + '/credentials/refresh', {
            method: 'POST',
            body: { revision: service.revision },
          });
          next = value;
          text =
            '已刷新：工具 ' +
            value.tool_count +
            ' · 资源 ' +
            value.resource_count +
            ' · 提示词 ' +
            value.prompt_count +
            ' · 资源模板 ' +
            value.template_count +
            ' · 技能 ' +
            (value.skill_count ?? '—');
        } catch (e) {
          text = e.message;
          error = true;
          try {
            next = await api('/mcps/' + service.id + '/credentials/status');
          } catch (failure) {
            next = { ...status, refresh_allowed: false, refresh_reason: failure.message };
          }
        }
        if (root.isConnected) draw(next, text, error);
        await onChange();
      });
    control.disabled = changed || !status.refresh_allowed;
    root.replaceChildren(
      ...[
        el('p', { class: 'muted' }, '仅刷新你自己的能力缓存，不会保存表单中尚未保存的修改。'),
        control,
        changed
          ? el('p', { class: 'muted' }, '服务配置已变化，请关闭后重新打开。')
          : status.refresh_reason
            ? el('p', { class: 'muted' }, status.refresh_reason)
            : null,
        message
          ? el('div', { class: failed ? 'error' : 'notice', role: failed ? 'alert' : 'status' }, message)
          : null,
      ].filter(Boolean),
    );
  };
  draw(initial);
  return root;
}

function sharedOauthConfigSummary(status) {
  const summary = status.oauth_config_summary || {},
    labels = {
      auth_mode: '客户端注册方式',
      authorization_url: '授权 URL',
      token_url: 'Token URL',
      client_id: 'Client ID',
      scopes: 'Scopes',
      client_name: '客户端名称',
      callback_path: '回调路径',
      cimd_metadata_source: '元数据托管方式',
      cimd_external_url: '元数据 URL',
      token_endpoint_auth_method: 'Token 端点认证方式',
    };
  return el(
    'section',
    { class: 'stack', style: 'min-width:0;overflow-wrap:anywhere' },
    el('p', { class: 'notice' }, '共享配置由管理员维护，授权时使用最新配置，无需填写个人 OAuth 配置。'),
    ...Object.entries(labels)
      .filter(([key]) => summary[key] != null && summary[key] !== '')
      .map(([key, label]) =>
        el(
          'div',
          {},
          el('strong', {}, label + '：'),
          Array.isArray(summary[key]) ? summary[key].join(' ') : String(summary[key]),
        ),
      ),
  );
}

export async function credentialDialog(service, onChange = () => {}) {
  const status = await api('/mcps/' + service.id + '/credentials/status'),
    authType = status.auth_type;
  service = { ...service, revision: status.revision ?? service.revision };
  const defs = {
    bearer: [['token', 'Bearer Token', 'password']],
    basic: [
      ['username', '用户名', 'text'],
      ['password', '密码', 'password'],
    ],
    api_key: [
      ['header', '请求头名称（例如 X-API-Key）', 'text'],
      ['value', 'API Key', 'password'],
    ],
    oauth: [
      ['authorization_url', '授权 URL', 'url'],
      ['token_url', 'Token URL', 'url'],
      ['client_id', 'Client ID', 'text'],
      ['client_secret', 'Client Secret', 'password'],
      ['scopes', 'Scopes（空格分隔）', 'text'],
    ],
  }[authType];
  if (!defs) throw new Error('此服务无需配置个人凭据');
  if (authType === 'oauth') {
    if (status.config_isolation === 'shared') {
      dialog('OAuth 配置', sharedOauthConfigSummary(status));
      return;
    }
    const oauth = oauthFields(status.oauth_config || {}, {
      allowAutomatic: ['streamable-http', 'sse'].includes(service.transport),
    });
    formDialog('OAuth 配置', [oauth.node, personalRefreshControls(service, status, onChange)], async () => {
      const auth = { ...oauth.value(), config_isolation: 'user' };
      const next = await api('/mcps/' + service.id + '/credentials', {
        method: 'PUT',
        body: { revision: service.revision, auth },
      });
      toast('个人凭据已保存，状态：' + credentialStateLabel(next.state), 'success');
      onChange();
    });
    return;
  }
  const fields = Object.fromEntries(
    defs.map(([key, label, type]) => [key, field(label, key === 'header' ? 'X-API-Key' : '', type)]),
  );
  for (const [key] of defs) fields[key].input.required = true;
  formDialog(
    '配置凭据',
    [...defs.map(([key]) => fields[key].node), personalRefreshControls(service, status, onChange)],
    async () => {
      const auth = { type: authType };
      for (const [key] of defs) auth[key] = fields[key].input.value;
      const next = await api('/mcps/' + service.id + '/credentials', {
        method: 'PUT',
        body: { revision: service.revision, auth },
      });
      toast('个人凭据已保存，状态：' + credentialStateLabel(next.state), 'success');
      onChange();
    },
  );
}

export async function oauthDialog(service, canManage, onChange = () => {}, returnTo = 'mcps') {
  const state = await api('/mcps/' + service.id + '/oauth/status'),
    content = el('div', { class: 'stack' });
  const stateText = (value) =>
    value.authorized
      ? '当前登录用户已完成 OAuth 授权。'
      : value.state === 'needs_reauth'
        ? '授权已失效，请点击重新授权以继续使用。'
        : '当前登录用户尚未完成 OAuth 授权，或授权已过期。其他用户的个人授权不可复用。';
  const authorizationStatus = el('p', { class: 'notice' }, stateText(state));
  content.append(authorizationStatus);
  content.append(
    el(
      'p',
      { class: 'muted' },
      '授权不会自动启用已禁用的服务。授权返回后点击“重新检查授权状态”，可在个人资料中刷新本人的能力缓存；管理员也可验证并启动。读取工具成功后才恢复可用目录。列表中的失败时间表示上一次尝试。',
    ),
  );
  let authorizationEpoch = 0;
  const clearAuthorizationLinks = () =>
    content.querySelectorAll('a[target="_blank"]').forEach((link) => link.remove());
  const d = dialog('授权服务', content);
  if (returnTo === 'profile') {
    try {
      const personal = await api('/mcps/' + service.id + '/credentials/status');
      if (d.isConnected)
        content.append(
          ...[
            personal.config_isolation === 'shared' ? sharedOauthConfigSummary(personal) : null,
            personalRefreshControls(
              { ...service, revision: personal.revision ?? service.revision },
              personal,
              onChange,
            ),
          ].filter(Boolean),
        );
    } catch (error) {
      if (d.isConnected) content.append(el('p', { class: 'error', role: 'alert' }, error.message));
    }
  }
  if (state.refresh_available)
    content.append(
      button('刷新授权', async () => {
        try {
          await api('/mcps/' + service.id + '/oauth/refresh', { method: 'POST' });
          toast('OAuth 授权已刷新', 'success');
        } finally {
          d.close();
          await oauthDialog(service, canManage, onChange, returnTo);
          onChange();
        }
      }),
    );
  content.append(
    button('重新检查授权状态', async () => {
      d.close();
      await oauthDialog(service, canManage, onChange, returnTo);
    }),
  );
  if (state.isolation === 'user' || canManage) {
    const recovery = el('p', { class: 'notice', role: 'status', hidden: true });
    content.append(
      button('重置授权', () =>
        formDialog(
          '重置授权',
          [
            el(
              'p',
              {},
              '将清理此授权作用域内未完成的授权流程和动态客户端注册缓存，不会撤销已发放的 token。重置后请关闭所有旧授权标签页，再重新发起授权。',
            ),
          ],
          async () => {
            const result = await api('/mcps/' + service.id + '/oauth/reset', { method: 'POST' });
            authorizationEpoch++;
            clearAuthorizationLinks();
            if (d.isConnected) {
              recovery.textContent =
                result.message || '已清理未完成的授权流程，请关闭所有旧授权标签页，再重新发起授权。';
              recovery.hidden = false;
              try {
                authorizationStatus.textContent = stateText(
                  await api('/mcps/' + service.id + '/oauth/status'),
                );
              } catch (error) {
                content.append(
                  el(
                    'p',
                    { class: 'error', role: 'alert' },
                    '重置已完成，授权状态暂未更新：' + error.message,
                  ),
                );
              }
            }
            onChange();
          },
          { saveLabel: '确认重置' },
        ),
      ),
      recovery,
    );
  }
  if (state.authorized && canManage)
    content.append(
      button(
        '验证并启动',
        async () => {
          try {
            await api('/mcps/' + service.id + '/start', { method: 'POST' });
            toast('验证成功，服务已启动', 'success');
            d.close();
          } finally {
            onChange();
          }
        },
        'primary',
      ),
    );
  if (state.authorized)
    content.append(
      button(
        '断开 OAuth 授权',
        () =>
          formDialog(
            '确认操作',
            [el('p', {}, '断开后，你需要重新授权才能调用此服务。其他用户的授权不受影响。')],
            async () => {
              await api('/mcps/' + service.id + '/oauth/disconnect', { method: 'POST' });
              d.close();
              toast('已断开 OAuth 授权');
              onChange();
            },
            { saveLabel: '确认执行' },
          ),
        'danger',
      ),
    );
  const authorize = async () => {
    const request = ++authorizationEpoch;
    clearAuthorizationLinks();
    try {
      const result = await api('/mcps/' + service.id + '/oauth/start', {
        method: 'POST',
        body: { return_to: returnTo },
      });
      if (!d.isConnected || request !== authorizationEpoch) return;
      const url = new URL(result.authorization_url);
      if (!['http:', 'https:'].includes(url.protocol)) throw new Error('授权地址不受支持');
      content.append(
        el('a', { href: url.href, target: '_blank', rel: 'noopener noreferrer' }, '打开授权页面'),
      );
    } catch (e) {
      if (d.isConnected && request === authorizationEpoch)
        content.append(el('p', { class: 'error', role: 'alert' }, e.message));
    }
  };
  content.append(
    button(
      state.authorized || state.state === 'needs_reauth' ? '重新授权' : '开始授权',
      authorize,
      'primary',
    ),
  );
}
