import { button, el, loading, title, toast } from '../../core/dom.js';
import { directDownload } from '../../core/files.js';
import { ask, dialog, field, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { batchJobs, jobDialog } from '../../core/jobs.js';
import { navigate, route } from '../../core/navigation.js';
import { tablePage } from '../../core/table.js';
import { callKinds, callTarget, callType } from './call-label.js';

const callSources = { gateway: '网关工具', native: '原生协议', test: '控制台测试' };
function callEntry(row, { showSource = false } = {}) {
  if (row.source !== 'gateway') return callSources[row.source] || row.source || '—';
  const name = (row.call_kind || 'tool') === 'tool' ? 'gateway_call' : 'gateway_read_resource';
  return el(
    'span',
    { class: 'call-entry' },
    showSource ? '网关工具 · ' : null,
    el('code', { class: 'code' }, name),
  );
}
function callMethod(row) {
  if (row.method === 'gateway_read_resource')
    return row.call_kind === 'prompt' ? 'prompts/get' : 'resources/read';
  return row.method || 'tools/call';
}
const callMethods = [
  'gateway_call',
  'tools/call',
  'gateway_read_resource',
  'resources/read',
  'prompts/get',
  'skills/get',
  'skill-preview',
];
function callText(tag, value, style = '') {
  return el(
    tag,
    {
      class: ('call-text ' + style).trim(),
      onmouseenter: (event) => {
        const node = event.currentTarget;
        if (node.scrollWidth > node.clientWidth) node.title = node.textContent;
        else node.removeAttribute('title');
      },
      onmouseleave: (event) => event.currentTarget.removeAttribute('title'),
    },
    value,
  );
}
const callResults = {
  success: '成功',
  running: '进行中',
  tool_error: '工具失败',
  gateway_error: '网关失败',
  outcome_unknown: '结果未知',
  cancelled: '已取消',
};
function resultChip(row) {
  const tone = ['success', 'running', 'cancelled'].includes(row.status) ? row.status : 'failure';
  return el('span', { class: 'call-status ' + tone }, callResults[row.status] || row.status);
}
function callScope(params) {
  const current = params.get('call_kind');
  const selected = !current ? '' : current === 'tool' ? 'tool' : 'resources';
  const group = el('div', { class: 'call-scope', role: 'group', 'aria-label': '日志范围' });
  for (const [key, label] of [
    ['', '全部'],
    ['tool', '工具'],
    ['resources', '资源'],
  ]) {
    const item = button(label, () => {
      const q = new URLSearchParams(params);
      for (const k of ['page', 'call_kind', 'method', 'resource_uri', 'tool_name', 'target_name'])
        q.delete(k);
      if (key) q.set('call_kind', key);
      navigate('logs', q);
    });
    item.setAttribute('aria-pressed', String(key === selected));
    group.append(item);
  }
  return group;
}
function localLogTime(value) {
  if (!value) return '';
  const stamp = new Date(value);
  if (!Number.isFinite(stamp.getTime())) return '';
  return new Date(stamp.getTime() - stamp.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
export async function logs(main, signal, { refresh, isAdmin }) {
  main.classList.add('call-logs');
  main.append(
    title(
      '调用日志',
      '按服务、调用目标、资源 URL、协议方法或错误码搜索。',
      isAdmin
        ? [
            button('重建日志索引', () =>
              ask('从日志原文重建索引？', async () =>
                jobDialog(await api('/logs/rebuild', { method: 'POST' })),
              ),
            ),
          ]
        : [],
    ),
  );
  const p = route().params;
  const advanced = el('form', { class: 'card form-grid' });
  const entries = [
    ...(isAdmin
      ? [
          ['username', '用户名'],
          ['user_id', '用户 ID'],
        ]
      : []),
    ['token_id', '令牌 ID'],
    ['mcp_id', '服务 ID'],
    ['target_name', '目标名称（精确）'],
    ['tool_name', '工具名称'],
    ['resource_uri', '资源 URL（精确）'],
    ['error_code', '错误码'],
    ['from_time', '开始时间'],
    ['to_time', '结束时间'],
  ].map(([key, label]) => {
    const time = key.endsWith('_time');
    const f = field(
      label,
      time ? localLogTime(p.get(key)) : p.get(key) || '',
      time ? 'datetime-local' : 'text',
    );
    advanced.append(f.node);
    return [key, f.input];
  });
  const method = selectField('协议方法', p.get('method') || '', [['', '全部方法'], ...callMethods]);
  advanced.append(method.node, el('button', { type: 'submit' }, '应用筛选'));
  entries.push(['method', method.input]);
  advanced.onsubmit = (e) => {
    e.preventDefault();
    const q = new URLSearchParams(p);
    for (const [key, input] of entries) {
      if (input.value) q.set(key, key.endsWith('_time') ? new Date(input.value).toISOString() : input.value);
      else q.delete(key);
    }
    q.set('page', '1');
    navigate('logs', q);
  };
  const active = entries.filter(([key]) => p.has(key)).length;
  const disclosure = el(
    'details',
    { class: 'call-filters' },
    el('summary', {}, active ? '高级筛选 · ' + active : '高级筛选'),
    advanced,
  );
  main.append(el('div', { class: 'call-switch' }, callScope(p), disclosure));
  await tablePage(main, {
    path: '/logs',
    signal,
    columns: [
      [
        '调用时间',
        (x) => {
          const d = new Date(x.timestamp);
          return el(
            'time',
            { datetime: x.timestamp },
            d.toLocaleTimeString('zh-CN', { hour12: false }),
            el('span', { class: 'subtext' }, d.toLocaleDateString('zh-CN')),
          );
        },
      ],
      [
        '用户 / 令牌',
        (x) =>
          el(
            'div',
            {},
            callText('span', x.username || '匿名'),
            callText('span', x.token_name || '—', 'subtext'),
          ),
      ],
      [
        'MCP 服务 / 调用目标',
        (x) =>
          el(
            'div',
            { class: 'call-target' },
            el(
              'div',
              {},
              el('span', { class: 'call-kind ' + (x.call_kind || 'tool') }, callType(x)),
              callText('strong', x.mcp_name || x.mcp_id || '—'),
            ),
            callText('code', callTarget(x)),
          ),
      ],
      ['入口 / 方法', (x) => el('div', {}, callEntry(x), callText('span', callMethod(x), 'subtext code'))],
      [
        '结果',
        (x) =>
          el(
            'div',
            {},
            resultChip(x),
            x.error_code
              ? callText(
                  'span',
                  x.error_type && x.error_type !== 'GatewayError' ? x.error_type : x.error_code,
                  'subtext code',
                )
              : null,
          ),
      ],
      ['耗时', (x) => callText('div', (x.duration_ms ?? '—') + ' ms')],
    ],
    filters: [
      ['call_kind', '调用类型', [['resources', '所有资源'], ...Object.entries(callKinds)]],
      ['source', '调用入口', Object.entries(callSources)],
      [
        'status',
        '结果',
        [
          ['success', '成功'],
          ['running', '进行中'],
          ['tool_error', '工具失败'],
          ['gateway_error', '网关失败'],
          ['outcome_unknown', '结果未知'],
          ['cancelled', '已取消'],
        ],
      ],
    ],
    actions: [
      button('重置筛选', () => navigate('logs')),
      button('导出筛选结果', () => directDownload('/logs/export?' + p, 'mcp-logs.json')),
      ...(isAdmin
        ? [
            button(
              '删除全部匹配',
              () =>
                ask('永久删除所有匹配日志？', async () => {
                  await jobDialog(
                    await api('/logs/delete', {
                      method: 'POST',
                      body: { ids: null, filters: Object.fromEntries(p) },
                    }),
                  );
                  refresh();
                }),
              'danger',
            ),
          ]
        : []),
    ],
    rowActions: (r) => [button('详情', () => logDetail(r))],
    bulk: isAdmin
      ? [
          [
            '删除选中',
            (ids) =>
              ask('永久删除 ' + ids.length + ' 条日志？', () =>
                batchJobs('/logs/delete', ids, { filters: {} }),
              ),
          ],
        ]
      : null,
  });
  const search = main.querySelector('.table-card input[type=search]');
  if (search) search.placeholder = '搜索服务、目标、URL、错误码';
  for (const select of main.querySelectorAll('.table-card .toolbar select')) {
    select.options[0].textContent = select.options[0].textContent.replace('全部调用', '全部');
  }
  const scroll = main.querySelector('.table-scroll');
  if (scroll) {
    scroll.tabIndex = 0;
    scroll.setAttribute('role', 'region');
    scroll.setAttribute('aria-label', '调用日志表格，可左右滑动或拖动查看全部列');
  }
}
function logOverview(row) {
  const card = el(
    'section',
    { class: 'call-overview stack' },
    el(
      'div',
      { class: 'call-target' },
      el(
        'div',
        {},
        el('span', { class: 'call-kind ' + (row.call_kind || 'tool') }, callType(row)),
        el('strong', {}, row.mcp_name || row.mcp_id || '—'),
      ),
      el('code', {}, callTarget(row)),
    ),
    el(
      'div',
      { class: 'actions' },
      resultChip(row),
      callEntry(row, { showSource: true }),
      el('code', {}, callMethod(row)),
      (row.duration_ms ?? '—') + ' ms',
    ),
  );
  const addresses = [
    ['资源 URL', row.resource_uri],
    ['上游 URL', row.upstream_uri],
    ['模板 URL', row.uri_template],
  ];
  const seen = new Set();
  for (const [label, value] of addresses) {
    if (!value || seen.has(value)) continue;
    seen.add(value);
    const url = el('code', { class: 'log-address' }, value);
    const copy = button('复制' + label, async () => {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
        toast('已复制');
        return;
      }
      const range = document.createRange();
      range.selectNodeContents(url);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      toast('地址已选中，请复制');
    });
    card.append(
      el('div', { class: 'call-url' }, el('div', { class: 'actions' }, el('strong', {}, label), copy), url),
    );
  }
  if (row.error_code)
    card.append(el('div', { class: 'error' }, [row.error_code, row.error_type].filter(Boolean).join(' · ')));
  const summary = row.response_summary;
  if (summary) {
    const fields = {
      contents: '内容项',
      messages: '消息数',
      binary_items: '二进制项',
      text_chars: '文本字符数',
      verified: '已校验',
      truncated: '已截断',
      manifest: '技能清单',
      dynamic: '动态清单',
    };
    card.append(
      el(
        'div',
        { class: 'muted' },
        Object.entries(summary)
          .map(([k, v]) => (fields[k] || k) + ' ' + (typeof v === 'boolean' ? (v ? '是' : '否') : v))
          .join(' · '),
      ),
    );
  }
  return card;
}
async function logDetail(row) {
  const panel = el('div', { class: 'stack' }, loading('正在加载有限预览…')),
    popup = dialog('调用详情', panel);
  try {
    const result = await api('/logs/' + row.id + '/preview');
    if (!popup.isConnected) return;
    let data = row;
    if (!result.truncated) {
      try {
        data = { ...row, ...JSON.parse(result.preview) };
      } catch {
        /* Keep the raw preview available. */
      }
    }
    const children = [
      logOverview(data),
      el('strong', {}, '日志原文'),
      el('pre', {}, result.preview),
      el(
        'div',
        { class: 'actions' },
        button('下载完整日志', () => directDownload('/logs/' + row.id + '/download', 'mcp-log.json')),
      ),
    ];
    if (result.truncated)
      children.unshift(
        el(
          'p',
          { class: 'notice' },
          '该日志较大，当前仅显示前 ' + result.preview.length + ' 个字符；完整内容请直接下载。',
        ),
      );
    panel.replaceChildren(...children);
  } catch (error) {
    if (popup.isConnected) panel.replaceChildren(el('div', { class: 'error', role: 'alert' }, error.message));
  }
}
