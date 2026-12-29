export const $ = (s, root = document) => root.querySelector(s);
export function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = v;
    else if (k === 'checked' || k === 'disabled' || k === 'hidden') n[k] = !!v;
    else if (v != null) n.setAttribute(k, v);
  }
  for (const c of children.flat(Infinity)) {
    if (c != null) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return n;
}
export function siteBrand(siteTitle) {
  const title = siteTitle || 'MCP Manager';
  return el(
    'div',
    { class: 'brand' },
    el('img', { class: 'brand-icon', src: '/assets/logo.svg', width: 32, height: 32, alt: '' }),
    el('span', { class: 'brand-text', title }, title),
  );
}

export function icon(name = 'grid') {
  const paths = {
    pulse: 'M2 12h5l3-8 4 16 3-8h5',
    refresh: 'M20 7v5h-5 M4 17v-5h5 M5 8a8 8 0 0 1 14-1l1 5 M4 12l1 5a8 8 0 0 0 14-1',
    grid: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    server: 'M4 3h16v7H4z M4 14h16v7H4z M7 6h.01 M7 17h.01',
    key: 'M14 5a5 5 0 1 1-3 9l-7 7H1v-4l7-7a5 5 0 0 1 6-5z',
    logs: 'M5 3h14v18H5z M8 7h8 M8 11h8 M8 15h5',
    audit: 'M10 21H5V3h9l5 5v2 M14 3v5h5 M8 8h3 M8 12h2 M22 17a5 5 0 1 1-10 0 5 5 0 0 1 10 0 M17 14v3l2 1',
    approval: 'M12 3l8 4v5c0 5-3.4 8-8 10-4.6-2-8-5-8-10V7z M9 12l2 2 4-5',
    users:
      'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M20 21v-2a4 4 0 0 0-3-4 M16 3a4 4 0 0 1 0 8',
    settings: 'M4 21v-7 M4 10V3 M12 21v-9 M12 8V3 M20 21v-5 M20 12V3 M1 14h6 M9 8h6 M17 16h6',
    sun: 'M12 4V2 M12 22v-2 M4 12H2 M22 12h-2 M6.3 6.3 4.9 4.9 M19.1 19.1l-1.4-1.4 M6.3 17.7l-1.4 1.4 M19.1 4.9l-1.4 1.4 M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8',
    monitor: 'M3 4h18v13H3z M8 21h8 M12 17v4',
    globe: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20 M2 12h20 M12 2c3 3 3 17 0 20 M12 2c-3 3-3 17 0 20',
    logout: 'M10 17l5-5-5-5 M15 12H3 M21 19V5a2 2 0 0 0-2-2h-6',
    user: 'M20 21v-2a7 7 0 0 0-14 0v2 M13 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8',
    doubleLeft: 'M11 6l-6 6 6 6 M19 6l-6 6 6 6',
    doubleRight: 'M5 6l6 6-6 6 M13 6l6 6-6 6',
    menu: 'M3 6h18 M3 12h18 M3 18h18',
    moon: 'M20 14a8 8 0 0 1-10-10 9 9 0 1 0 10 10',
    link: 'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',
  };
  const n = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  n.setAttribute('viewBox', '0 0 24 24');
  n.setAttribute('class', 'icon');
  n.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(n.namespaceURI, 'path');
  p.setAttribute('d', paths[name] || paths.grid);
  n.append(p);
  return n;
}
export const pretty = (x) => JSON.stringify(x, null, 2);
export const button = (text, action, kind = '') => {
  const control = el('button', { type: 'button', class: kind }, el('span', { class: 'button-label' }, text));
  control.addEventListener('click', async () => {
    if (control.dataset.pending === 'true') return;
    control.dataset.pending = 'true';
    control.disabled = true;
    control.classList.add('is-busy');
    control.setAttribute('aria-busy', 'true');
    try {
      return await run(action);
    } finally {
      control.dataset.pending = 'false';
      control.disabled = false;
      control.classList.remove('is-busy');
      control.removeAttribute('aria-busy');
    }
  });
  return control;
};
export function toast(text, status = 'info', duration = 4500) {
  const n = $('#toast');
  if (!n) return;
  const kind =
    status === false || ['false', 'fail', 'error'].includes(status)
      ? 'fail'
      : status === true
        ? 'success'
        : ['info', 'success', 'warning'].includes(status)
          ? status
          : 'info';
  n.textContent = text;
  n.dataset.status = kind;
  n.setAttribute('role', kind === 'fail' ? 'alert' : 'status');
  n.setAttribute('popover', 'manual');
  n.classList.add('show');
  if (n.showPopover) {
    if (n.matches(':popover-open')) n.hidePopover();
    n.showPopover();
  }
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    n.classList.remove('show');
    if (n.matches(':popover-open')) n.hidePopover();
  }, duration);
}
export async function run(fn) {
  try {
    return await fn();
  } catch (e) {
    if (e.name !== 'AbortError' && !e.handled) toast(e.message || String(e), 'fail');
  }
}
export const badge = (text) =>
  el(
    'span',
    {
      class:
        'badge ' +
        (['success', 'running', 'ready', 'active', 'eager', 'enabled'].includes(text)
          ? 'good'
          : ['failed', 'error', 'disabled', 'stopped'].includes(text)
            ? 'bad'
            : 'blue'),
    },
    text ?? '—',
  );
export const date = (x) => (x ? new Date(x).toLocaleString('zh-CN') : '—');
export function title(name, description, actions = []) {
  return el(
    'div',
    { class: 'page-heading' },
    el('div', {}, el('h1', {}, name), el('p', {}, description)),
    el('div', { class: 'actions' }, actions),
  );
}
export function loading(label = '正在加载…') {
  return el(
    'div',
    { class: 'loading-state', role: 'status', 'aria-live': 'polite', 'aria-busy': 'true' },
    el('div', { class: 'spinner', 'aria-hidden': 'true' }),
    el('span', {}, label),
    el('div', { class: 'skeleton-lines', 'aria-hidden': 'true' }, el('i'), el('i'), el('i')),
  );
}
export function empty(text = '暂无数据') {
  return el('div', { class: 'empty' }, text);
}
