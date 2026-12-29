import { pretty, toast } from './dom.js';

export const oauthHint = '请在 MCP 服务的“更多”或个人资料内点击“OAuth 授权”，完成 MCP 认证。';
export function errorText(data) {
  const code = data?.code ?? data?.error?.code,
    d = data?.detail ?? data?.error?.message ?? data?.error ?? data;
  const message =
    code === 'auth_required'
      ? (typeof d === 'string' && d ? d + '。' : '') + oauthHint
      : typeof d === 'string'
        ? d
        : Array.isArray(d)
          ? d.map((x) => (x.loc?.join('.') || '') + ' ' + (x.msg || pretty(x))).join('\n')
          : pretty(d) || '请求失败';
  return code ? '[' + code + '] ' + message : message;
}
export async function api(path, { method = 'GET', body, signal } = {}) {
  const csrf = document.cookie
    .split('; ')
    .find((x) => x.startsWith('mcp_csrf='))
    ?.split('=')
    .slice(1)
    .join('=');
  const res = await fetch('/api/v1' + path, {
    method,
    credentials: 'include',
    signal,
    headers: {
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(method !== 'GET' && csrf ? { 'X-CSRF-Token': decodeURIComponent(csrf) } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text.slice(0, 1000) };
  }
  if (!res.ok) {
    const e = new Error(errorText(data));
    e.status = res.status;
    e.code = data?.code ?? data?.error?.code;
    e.details = data;
    if (res.status === 401) {
      e.handled = true;
      document.dispatchEvent(new CustomEvent('session-expired'));
    } else if (res.status === 403) {
      e.handled = true;
      toast('权限不足：' + e.message, 'warning');
    }
    throw e;
  }
  return data;
}
export async function allPages(path, filters = {}, progress = () => {}, signal) {
  let page = 1,
    items = [];
  while (true) {
    const q = new URLSearchParams({ ...filters, page, page_size: 100 });
    const d = await api(path + '?' + q, { signal });
    items.push(...(d.items || []));
    progress(items.length, d.total);
    if (!d.items?.length || page >= (d.total_pages || Math.ceil(d.total / 100) || 1)) return items;
    page++;
    if (page > 10000) throw new Error('结果超过安全加载上限，请缩小筛选范围');
  }
}
export function abortableDelay(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const done = () => {
        signal?.removeEventListener('abort', cancel);
        resolve();
      },
      cancel = () => {
        clearTimeout(id);
        signal?.removeEventListener('abort', cancel);
        reject(new DOMException('Aborted', 'AbortError'));
      },
      id = setTimeout(done, milliseconds);
    signal?.addEventListener('abort', cancel, { once: true });
  });
}
