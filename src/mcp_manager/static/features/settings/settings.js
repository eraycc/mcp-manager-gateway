import { button, el, loading, run, title, toast } from '../../core/dom.js';
import { check, detail, field } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { tabPanels } from '../../core/navigation.js';
import { notificationDot, updateAboutPanel, updateCheckSetting } from '../../shell/update-ui.js';
import { grants } from '../access/grants.js';
import { identitySettings } from '../identity/identity-settings.js';
import { oauthSettings } from '../oauth/mcp-oauth-settings.js';
import { outboundSettings } from './outbound-settings.js';
import { embeddingSettings } from './search-settings.js';
import { storageSettings } from './storage-settings.js';
import { translationSettings } from './translation-settings.js';

function aboutPanel(about, autoCheckNode, { updateState, refreshUpdateState }) {
  return updateAboutPanel({
    about,
    state: updateState,
    autoCheckNode,
    onCheck: async () => {
      const next = await refreshUpdateState('/update-status/check', { method: 'POST' });
      if (next.check_error) toast('更新检测失败：' + next.check_error, 'warning');
      else
        toast(
          next.update_available ? '发现新版本 ' + next.latest_version : '当前已经是最新版本',
          next.update_available ? 'warning' : 'success',
        );
    },
    onIgnore: async () => {
      const next = await refreshUpdateState('/update-status/ignore', { method: 'POST' });
      toast('已忽略版本 ' + next.ignored_version, 'info');
    },
  });
}
export async function settings(main, signal, context) {
  const { updateState, refreshUpdateState, applySettings } = context;
  main.append(title('系统设置', '配置账户策略、匿名访问和运行维护。'));
  const original = await api('/settings', { signal });
  const fields = {},
    form = el('form', { class: 'stack settings-form' }),
    settingPanels = [],
    translation = translationSettings(original.translation_config),
    updateCheck = updateCheckSetting(original.update_auto_check, original.update_check_interval_seconds);
  const hints = {
    cors_origins:
      '每行填写一个来源，例如 https://app.example.com。默认 * 允许所有来源的外部网页使用访问令牌接入 MCP；填写具体来源可限制接入范围。仅适用于 MCP 调用和连接续期，管理控制台仍只允许同源访问。',
    allowed_hosts:
      '每行一个 Host、IP 或 Host:端口。* 和 0.0.0.0 均允许全部监听地址；默认 *。仅校验 MCP 与网关 API，控制面板继续使用现有同源规则。',
    idle_seconds:
      '管理 MCP 服务实例：实例无任何调用达到此时长后自动停止，仅对 lazy 生效，不看租期引用数；0 表示不因空闲超时回收。',
    connection_ttl_seconds:
      '管理连接/租期/会话：无心跳或 MCP 调用达到此时长后自动释放租期，包括 bridge；默认 43200 秒（12 小时），0 表示不自动释放到期租期；Bridge 失联检测由下方判定次数独立控制。两项独立计时，eager 实例继续常驻。',
    bridge_heartbeat_seconds:
      'Bridge 是将 MMG 以 stdio 模式接入客户端的桥接程序。心跳间隔必须为大于 0 的整数（1～86400 秒），默认 90 秒；用于续期并同步配置，禁用失联检测后仍按此间隔发送心跳。已有 Bridge 在下次心跳后采用新间隔。',
    bridge_missed_heartbeats:
      '默认 3 次：连续缺失 3 个心跳间隔后判定失联并断开 Bridge（90 秒间隔约 270 秒）。0 表示禁用 Bridge 失联检测，仍正常发送心跳，连接有效期独立生效。关闭检测立即生效；重新启用后，已有连接在下次心跳后采用新次数。',
    startup_failure_threshold:
      '调用或能力目录刷新共用连续失败计数；达到阈值才标记 failed 并置空目录。任一调用或完整目录刷新成功后清零，未达阈值保留上次成功目录并显示失败原因。',
    log_retention_days:
      '仅控制调用日志。默认 0 为无限保留；设为 7 时自动清理超过 7 天的调用记录，清空后的日文件自动删除。',
    audit_log_retention_days:
      '仅控制审计日志。默认 0 为无限保留；设为 7 时自动清理超过 7 天的审计记录，清理操作保留审计留痕。',
  };
  const defs = [
    [
      '基本设置',
      [
        ['title', '站点名称', 'text'],
        ['registration_enabled', '允许注册', 'check'],
        ['allowed_hosts', '允许的监听 Host / IP 列表', 'hosts'],
        ['jwt_days', '登录有效期（天，0 为永不过期）', 'number'],
        ['cors_origins', '允许跨域接入的来源', 'origins'],
      ],
    ],
    [
      '运行与日志',
      [
        ['idle_seconds', '默认空闲回收时间（秒）', 'number'],
        ['connection_ttl_seconds', '默认连接有效期（秒）', 'number'],
        ['bridge_heartbeat_seconds', 'Bridge 默认心跳间隔（秒）', 'number'],
        ['bridge_missed_heartbeats', 'Bridge 失联判定次数', 'number'],
        ['startup_failure_threshold', '连续失败阈值', 'number'],
        ['log_retention_days', '调用日志保留天数（0 为无限）', 'number'],
        ['audit_log_retention_days', '审计日志保留天数（0 为无限）', 'number'],
        ['refresh_enabled', '定时刷新工具缓存', 'check'],
        ['refresh_cron', '刷新 Cron 表达式', 'text'],
        ['timezone', '时区', 'text'],
      ],
    ],
  ];
  for (const [heading, list] of defs) {
    const card = el('section', { class: 'card' }, el('h2', {}, heading)),
      grid = el('div', { class: 'form-grid settings-grid' });
    for (const [k, label, type] of list) {
      const f =
        type === 'check'
          ? check(label, original[k])
          : field(
              label,
              ['origins', 'hosts'].includes(type) ? (original[k] ?? ['*']).join('\n') : original[k],
              ['origins', 'hosts'].includes(type) ? 'textarea' : type,
              hints[k] || '',
            );
      fields[k] = [f.input, type];
      if (
        [
          'idle_seconds',
          'connection_ttl_seconds',
          'bridge_heartbeat_seconds',
          'bridge_missed_heartbeats',
          'startup_failure_threshold',
        ].includes(k)
      )
        f.node.classList.add('span2');
      if (hints[k]) {
        f.input.setAttribute('aria-label', label);
        const hint = f.node.querySelector('small');
        hint.id = 'settings-hint-' + k;
        f.input.setAttribute('aria-describedby', hint.id);
      }
      if (k === 'title') f.node.classList.add('site-title-field');
      if (k === 'jwt_days') f.node.classList.add('settings-duration');
      if (type === 'number') {
        f.input.min = ['startup_failure_threshold', 'bridge_heartbeat_seconds'].includes(k) ? 1 : 0;
        f.input.required = true;
        if (['startup_failure_threshold', 'bridge_missed_heartbeats'].includes(k)) f.input.max = 100;
        if (k === 'bridge_heartbeat_seconds') f.input.max = 86400;
      }
      if (!['cors_origins', 'allowed_hosts'].includes(k)) grid.append(f.node);
    }
    if (heading === '基本设置') {
      card.classList.add('settings-basic');
      const titleGroup = el('div', { class: 'settings-row' }, grid.querySelector('.site-title-field'));
      const corsGroup = el('div', { class: 'settings-row' }, fields.cors_origins[0].parentElement),
        hostsGroup = el('div', { class: 'settings-row' }, fields.allowed_hosts[0].parentElement);
      card.append(titleGroup, grid, hostsGroup, corsGroup);
    } else card.append(grid);
    if (heading === '运行与日志')
      card.append(
        button('预览未来执行时间', async () =>
          detail(
            '定时计划',
            await api('/settings/cron-preview', {
              method: 'POST',
              body: { expression: fields.refresh_cron[0].value, timezone: fields.timezone[0].value },
            }),
          ),
        ),
      );
    settingPanels.push([heading === '基本设置' ? 'basic' : 'runtime', heading, card]);
  }
  const allowAnonymous = check('允许匿名访问', !original.token_auth_enabled),
    allowAnonymousHint = el(
      'small',
      { id: 'settings-hint-token_auth_enabled' },
      '开启后无令牌请求可访问范围内授权服务，已配置令牌的客户端不受影响，默认关闭',
    );
  allowAnonymous.input.setAttribute('aria-describedby', allowAnonymousHint.id);
  fields.token_auth_enabled = [allowAnonymous.input, 'inverse-check'];
  const scope = await grants({
      scope_mode: original.anonymous_scope_mode,
      mcp_ids: original.anonymous_mcp_ids,
    }),
    scopePrompt = el('p', { class: 'muted', 'aria-live': 'polite' }, '请先开启');
  const syncAnonymousScope = () => {
    const enabled = allowAnonymous.input.checked;
    scope.node.querySelectorAll('input,select,textarea,button').forEach((node) => (node.disabled = !enabled));
    scope.node.style.opacity = enabled ? '' : '0.55';
    scope.node.setAttribute('aria-disabled', String(!enabled));
    scopePrompt.hidden = enabled;
  };
  allowAnonymous.input.addEventListener('change', syncAnonymousScope);
  syncAnonymousScope();
  settingPanels.push([
    'anonymous',
    '匿名访问',
    el(
      'section',
      { class: 'card' },
      el('h2', {}, '匿名访问'),
      el('div', { class: 'stack' }, allowAnonymous.node, allowAnonymousHint),
      el('h3', {}, '匿名访问范围'),
      el('p', { class: 'notice' }, '此范围仅在允许匿名访问开启时生效'),
      scopePrompt,
      scope.node,
    ),
  ]);
  const oauth = oauthSettings(original, fields, signal);
  settingPanels.push(['mcp-oauth', 'MCP OAuth 认证', oauth.node]);
  const providers = identitySettings(original, fields, signal);
  settingPanels.push(['third-party', '第三方登录', providers.node]);
  settingPanels.push(['translation', '翻译设置', translation.node]);
  settingPanels.push(['network', '网络与代理', await outboundSettings(signal)]);
  const about = el('div', {}, el('h2', {}, '关于'), loading());
  const loadAbout = async () => {
    try {
      const content = aboutPanel(await api('/about', { signal }), updateCheck.node, context);
      about.replaceChildren(content);
      run(() => refreshUpdateState());
    } catch (e) {
      if (e.name === 'AbortError') return;
      about.replaceChildren(
        el('h2', {}, '关于'),
        el('p', { class: 'error', role: 'alert' }, e.message),
        button('重试', loadAbout),
      );
    }
  };
  settingPanels.push(['storage', '存储治理', storageSettings(signal)]);
  settingPanels.push(['embedding', '工具检索', await embeddingSettings(signal)]);
  const aboutLabel = el(
    'span',
    { class: 'tab-label' },
    '关于',
    updateState?.notification_count ? notificationDot(updateState.notification_count) : null,
  );
  settingPanels.push(['about', aboutLabel, about]);
  const err = el('div', { class: 'error', hidden: true }),
    submit = el('button', { type: 'submit', class: 'primary' }, '保存设置');
  const saveActions = el('div', { class: 'actions settings-save' }, submit);
  form.append(
    tabPanels(settingPanels, {
      key: 'settings_tab',
      label: '系统设置分类',
      onChange: (id) => {
        if (id === 'mcp-oauth') oauth.activate();
        if (id === 'third-party') providers.activate();
        saveActions.hidden = id === 'network';
        err.hidden = true;
        const oauthUrls = oauth.node.querySelector('.oauth-urls'),
          platformsHead = providers.node.querySelector('.idp-platforms-head');
        if (id === 'mcp-oauth' && oauthUrls) {
          oauth.node.insertBefore(err, oauthUrls);
          oauth.node.insertBefore(saveActions, oauthUrls);
        } else if (id === 'third-party' && platformsHead) {
          providers.node.insertBefore(err, platformsHead);
          providers.node.insertBefore(saveActions, platformsHead);
        } else form.append(err, saveActions);
      },
    }),
    err,
    saveActions,
  );
  form.onsubmit = async (e) => {
    e.preventDefault();
    submit.disabled = true;
    err.hidden = true;
    try {
      const payload = {};
      for (const [k, [input, type]] of Object.entries(fields))
        payload[k] =
          type === 'check'
            ? input.checked
            : type === 'inverse-check'
              ? !input.checked
              : type === 'number'
                ? Number(input.value)
                : ['origins', 'hosts'].includes(type)
                  ? input.value
                      .split(/[\n,]+/)
                      .map((x) => x.trim())
                      .filter(Boolean)
                  : input.value;
      const s = scope.value();
      payload.anonymous_scope_mode = s.scope_mode;
      payload.anonymous_mcp_ids = s.mcp_ids;
      payload.translation_config = translation.value();
      payload.update_auto_check = updateCheck.value();
      payload.update_check_interval_seconds = updateCheck.intervalValue();
      if (
        original.oauth_login_enabled &&
        !payload.oauth_login_enabled &&
        !confirm('关闭第三方登录后，无密码用户可能无法再次登录。已有会话与绑定将保留。继续吗？')
      )
        return;
      if (
        original.mcp_oauth_enabled &&
        !payload.mcp_oauth_enabled &&
        !confirm('已授权客户端将全部失效，重新开启需重新授权。确认关闭吗？')
      )
        return;
      if (
        original.mcp_oauth_enabled &&
        payload.mcp_oauth_enabled &&
        original.mcp_oauth_allow_local &&
        !payload.mcp_oauth_allow_local &&
        !confirm('关闭本机和局域网访问将撤销相关授权，仅保留远程 HTTPS 接入。确认关闭吗？')
      )
        return;
      await api('/settings', { method: 'PATCH', body: payload });
      await applySettings(payload);
      toast('设置已保存');
    } catch (x) {
      err.textContent = x.message;
      err.hidden = false;
    } finally {
      submit.disabled = false;
    }
  };
  main.append(form);
  await loadAbout();
}
