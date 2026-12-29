import { badge, button, date, el, empty, icon, pretty, title } from '../core/dom.js';
import { api } from '../core/http.js';
import { callLabel } from './logs/call-label.js';

const metrics = [
  ['总调用次数', 'pulse', 'calls'],
  ['运行中服务', 'server', 'running_count', '全站运行中的服务数 / MCP 服务总数', 'mcp_count'],
  ['访问令牌', 'key', 'token_count', '当前账号的访问令牌数'],
  ['活跃租约', 'link', 'lease_count', '当前账号的活跃租约数'],
  ['OAuth 客户端', 'approval', 'oauth_client_count', '当前用户的令牌绑定的授权客户端，按客户端 ID 去重'],
  ['绑定平台', 'globe', 'bound_platform_count', '当前账号已绑定的第三方登录平台，含已停用的平台'],
];
const outcomes = [
  ['success', '成功'],
  ['failed', '失败'],
  ['unknown', '结果未知'],
  ['cancelled', '已取消'],
];

function metricStrip() {
  const entries = metrics.map(([label, symbol, key, hint, totalKey]) => {
    const count = el('strong');
    const total = totalKey ? el('small') : null;
    const value = total ? el('div', { class: 'metric-ratio' }, count, total) : count;
    const node = el(
      'div',
      { class: 'stat', title: hint, 'data-metric': key },
      el('div', { class: 'metric-icon' }, icon(symbol)),
      el('div', {}, value, el('span', { class: 'metric-label' }, label)),
    );
    return {
      node,
      update(data) {
        count.textContent = data[key] ?? '—';
        if (total) total.textContent = '/ ' + (data[totalKey] ?? '—');
      },
    };
  });
  return {
    node: el(
      'div',
      { class: 'stats' },
      entries.map((x) => x.node),
    ),
    update: (data) => entries.forEach((x) => x.update(data)),
  };
}

function resultPanel() {
  const runtime = el('div', { class: 'runtime-summary' });
  const rows = outcomes.map(([key, label]) => {
    const count = el('strong'),
      bar = el('i');
    const node = el(
      'div',
      { class: 'result-row ' + key },
      el('span', {}, label),
      el('div', { class: 'result-meter', 'aria-hidden': 'true' }, bar),
      count,
    );
    return {
      node,
      update(value, total) {
        count.textContent = value;
        bar.style.width = (total ? (100 * value) / total : 0) + '%';
      },
    };
  });
  const node = el(
    'section',
    { class: 'card results' },
    el('h2', {}, '调用结果'),
    rows.map((x) => x.node),
    runtime,
  );
  return {
    node,
    update(data) {
      const values = outcomes.map(([key]) => data[key] ?? data.by_status?.[key] ?? 0);
      const total = values.reduce((sum, value) => sum + value, 0);
      rows.forEach((row, i) => row.update(values[i], total));
      const capacity = data.runtime_capacity;
      runtime.replaceChildren(
        ...[
          '共 ' + (data.mcp_count ?? 0) + ' 个服务',
          '停止服务 ' + (data.stopped_count ?? 0) + ' 个',
          '连接数 ' + (data.connection_count ?? 0),
          '并发调用 ' + (capacity?.active_business_calls ?? 0),
          '排队 ' + (capacity?.queued_business_calls ?? 0),
        ].map((text) => el('span', {}, text)),
      );
    },
  };
}

function trend(points) {
  if (!points.length) return empty('暂无调用记录');
  const peak = Math.max(1, ...points.map((x) => x.calls));
  const magnitude = 10 ** Math.floor(Math.log10(peak));
  const unit = Math.max(1, magnitude / 10);
  const max = 4 * unit * Math.ceil(peak / (4 * unit));
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 600 150');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('class', 'chart');
  svg.setAttribute('role', 'img');
  svg.setAttribute(
    'aria-label',
    '每日调用量：' + points.map((x) => x.day + ' ' + x.calls + ' 次').join('；'),
  );
  const step = 600 / points.length,
    width = Math.min(38, step * 0.68);
  points.forEach(({ calls, day }, index) => {
    const rect = document.createElementNS(svg.namespaceURI, 'rect'),
      height = (calls / max) * 150;
    for (const [key, value] of Object.entries({
      x: (index + 0.5) * step - width / 2,
      y: 150 - height,
      width,
      height,
      rx: 2,
    }))
      rect.setAttribute(key, value);
    const hint = document.createElementNS(svg.namespaceURI, 'title');
    hint.textContent = day + ': ' + calls + ' 次';
    rect.append(hint);
    svg.append(rect);
  });
  return el(
    'div',
    { class: 'trend-plot' },
    el(
      'div',
      { class: 'trend-scale', 'aria-hidden': 'true' },
      [4, 3, 2, 1, 0].map((i) => el('span', {}, (max * i) / 4)),
    ),
    svg,
    el(
      'div',
      { class: 'trend-dates' },
      points.length <= 7
        ? points.map(({ day }) => el('span', { class: 'trend-day', title: day }, day.replace(/^\d{4}-/, '')))
        : [el('span', {}, points[0].day), el('span', {}, points.at(-1).day)],
    ),
  );
}

function recentCalls() {
  const body = el('tbody');
  const table = el(
    'div',
    { class: 'table-scroll' },
    el(
      'table',
      {},
      el(
        'thead',
        {},
        el(
          'tr',
          {},
          ['时间', '服务 / 调用目标', '结果', '耗时'].map((label) => el('th', {}, label)),
        ),
      ),
      body,
    ),
  );
  const placeholder = empty('首次调用完成后，将在这里显示。');
  const node = el(
    'section',
    { class: 'card recent-calls', 'data-dashboard-recent': '' },
    el('h2', {}, '最近调用'),
    table,
    placeholder,
  );
  return {
    node,
    update(items) {
      table.hidden = !items.length;
      placeholder.hidden = !!items.length;
      items.forEach((item, index) => {
        const values = [
          date(item.timestamp),
          callLabel(item),
          badge(item.status),
          (item.duration_ms ?? '—') + ' ms',
        ];
        const row = body.children[index];
        if (!row) {
          body.append(
            el(
              'tr',
              {},
              values.map((value) => el('td', {}, value)),
            ),
          );
          return;
        }
        values.forEach((value, column) => {
          const cell = el('td', {}, value);
          if (!row.children[column].isEqualNode(cell))
            row.children[column].replaceChildren(...cell.childNodes);
        });
      });
      while (body.children.length > items.length) body.lastChild.remove();
    },
  };
}

export async function dashboard(main, signal, { refresh }) {
  main.classList.add('dashboard');
  const reload = button('刷新', refresh);
  reload.prepend(icon('refresh'));
  main.append(title('仪表盘', '', [reload]));
  const initial = await api('/dashboard', { signal });
  const stats = metricStrip(),
    results = resultPanel(),
    recent = recentCalls(),
    plot = el('div', { class: 'trend-content' });
  const chart = el('section', { class: 'card trend' }, el('h2', {}, '调用趋势'), plot);
  main.append(stats.node, el('div', { class: 'dashboard-panels' }, chart, results.node), recent.node);
  let previous;
  function update(data) {
    stats.update(data);
    results.update(data);
    if (!previous || pretty(data.daily) !== pretty(previous.daily))
      plot.replaceChildren(trend(data.daily || []));
    if (!previous || pretty(data.recent) !== pretty(previous.recent)) recent.update(data.recent || []);
    previous = data;
  }
  update(initial);
  let busy = false;
  const tick = async () => {
    if (busy || signal.aborted || document.hidden || !main.isConnected) return;
    busy = true;
    try {
      update(await api('/dashboard', { signal }));
    } catch (e) {
      if (e.name !== 'AbortError') main.dataset.refreshError = e.message;
    } finally {
      busy = false;
    }
  };
  const timer = setInterval(tick, 10000);
  signal.addEventListener('abort', () => clearInterval(timer), { once: true });
}
