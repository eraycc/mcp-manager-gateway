import { date, el, toast } from '../../core/dom.js';
import { dialog } from '../../core/forms.js';
import { errorText, oauthHint } from '../../core/http.js';

export function cacheInfo(data) {
  const status = data.cache_status || (data.cache_error ? 'error' : data.cache_at ? 'ready' : 'empty'),
    labels = {
      empty: '从未刷新',
      refreshing: '正在刷新',
      ready: '已刷新',
      auth_required: '待授权',
      error: '刷新失败',
      disabled: '已禁用',
    };
  return el(
    'div',
    {},
    el('span', {}, data.cache_stale ? '已保留上次成功目录' : labels[status] || status),
    data.cache_at ? el('span', { class: 'subtext' }, '缓存时间：' + date(data.cache_at)) : null,
    status === 'auth_required'
      ? el('span', { class: 'subtext' }, oauthHint)
      : data.cache_error
        ? el(
            'span',
            { class: 'subtext danger' },
            errorText({ detail: data.cache_error, code: data.cache_error_code }),
          )
        : null,
    data.last_refresh_error
      ? el(
          'span',
          { class: 'subtext danger' },
          '最近刷新警告：' +
            errorText({ detail: data.last_refresh_error, code: data.last_refresh_error_code }),
        )
      : null,
    data.last_refresh_failure_at
      ? el('span', { class: 'subtext' }, '刷新失败时间：' + date(data.last_refresh_failure_at))
      : !data.cache_at && data.cache_attempt_at
        ? el('span', { class: 'subtext' }, '最近尝试：' + date(data.cache_attempt_at))
        : null,
  );
}
export function capabilitySummary(data, { includeUnavailable = false } = {}) {
  if (data.cache_status !== 'ready' && !includeUnavailable) return null;
  return el(
    'span',
    { class: 'capability-summary' },
    ...[
      ['工具', data.tool_count],
      ['资源', data.resource_count],
      ['提示词', data.prompt_count],
      ['资源模板', data.template_count],
    ].map(([label, count]) =>
      el(
        'span',
        label === '资源' ? { title: '资源总数包含技能，同一主文件只计一次。' } : {},
        label + ' ' + (count ?? '—'),
      ),
    ),
  );
}
export function serviceDescription(service) {
  const text = service.description;
  if (!text) return el('p', { class: 'service-description' }, service.slug);
  const preview = el('span', { class: 'service-description' }, text);
  const trigger = el(
    'button',
    {
      type: 'button',
      class: 'service-description-trigger',
      'aria-haspopup': 'dialog',
      'aria-label': '查看 ' + service.name + ' 的完整描述',
      'data-table-drag-start': '',
    },
    preview,
  );
  trigger.addEventListener('pointerenter', () => {
    if (preview.scrollHeight > preview.clientHeight) trigger.title = text;
    else trigger.removeAttribute('title');
  });
  trigger.addEventListener('click', () =>
    dialog(service.name + ' · 服务描述', el('p', { class: 'service-description-full' }, text)),
  );
  return trigger;
}
export function serviceName(service) {
  const name = service.name;
  const trigger = el(
    'button',
    {
      type: 'button',
      class: 'service-name-copy',
      title: '点击复制服务名称：' + name,
      'aria-label': '复制服务名称 ' + name,
      'data-table-drag-start': '',
    },
    el('strong', {}, name),
  );
  trigger.addEventListener('click', async () => {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(name);
      else {
        // Older browsers and HTTP deployments may not expose the Clipboard API.
        const field = el('textarea', { readonly: '', class: 'copy-buffer' }, name);
        document.body.append(field);
        try {
          field.select();
          if (!document.execCommand('copy')) throw new Error('copy failed');
        } finally {
          field.remove();
          trigger.focus({ preventScroll: true });
        }
      }
      toast('已复制服务名称：' + name, 'success', 3000);
    } catch {
      toast('无法复制服务名称，请检查浏览器剪贴板权限。', 'fail');
    }
  });
  return trigger;
}
export function serviceIdentity(row) {
  const failure =
    row.startup_failure_count > 0
      ? '连续失败 ' + row.startup_failure_count + ' 次 · ' + (row.last_startup_error || '原因未知')
      : '';
  const failureClass = row.status === 'failed' ? 'subtext danger' : 'subtext';
  return el(
    'div',
    { class: failure ? 'service-identity has-failure' : 'service-identity' },
    serviceName(row),
    serviceDescription(row),
    failure ? el('span', { class: failureClass, title: failure }, failure) : null,
  );
}
