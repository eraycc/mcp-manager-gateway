import { badge, button, el, title, toast } from '../../core/dom.js';
import { download } from '../../core/files.js';
import { ask, detail, dialog } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { batchJobs } from '../../core/jobs.js';
import { tablePage } from '../../core/table.js';
import { oauthDialog } from './credentials.js';
import { mcpEditor } from './editor.js';
import { mcpImport } from './importer.js';
import { cacheInfo, capabilitySummary, serviceIdentity } from './presentation.js';
import { createServiceOrder } from './service-order.js';
import { mcpTools } from './tools.js';

function serviceCapabilities(row) {
  const summary = row.personal_credentials;
  if (!summary) return capabilitySummary(row) || el('span', { class: 'muted' }, '暂无能力缓存');
  return el(
    'div',
    { class: 'service-capabilities' },
    el('span', { class: 'subtext' }, summary.current_user_configured ? '当前用户能力列表' : '当前用户未认证'),
    summary.current_user_configured || row.cache_stale
      ? capabilitySummary(row, { includeUnavailable: summary.current_user_configured })
      : null,
    el(
      'span',
      {
        class: 'subtext',
        title: '统计有权访问此服务的启用用户（包含管理员）；凭据须完整保存，OAuth 还需有效授权。',
      },
      '已认证 ' + summary.configured_users + ' / ' + summary.total_users,
    ),
  );
}
export async function mcps(main, signal, { refresh, isAdmin }) {
  const rowOrder = createServiceOrder('/mcps/order', signal);
  let orderTotal = 0;
  main.append(
    title('MCP 服务', '集中配置服务，按需启动，共享 MCP 完整能力。', [
      button('导入配置', () => mcpImport(refresh)),
      button('导出配置', () =>
        ask('是否导出全部 MCP 服务配置为 JSON 文件？敏感字段将脱敏，重新导入后需补齐。', async () =>
          download(
            'mcp-services.json',
            await api('/mcps/export', { method: 'POST', body: { include_secrets: false } }),
          ),
        ),
      ),
      button('新增服务', () => mcpEditor(null, refresh), 'primary'),
    ]),
  );
  await tablePage(main, {
    path: '/mcps',
    signal,
    rowOrder,
    onData: (data) => (orderTotal = data.order_total),
    columns: [
      ['排序', (x) => rowOrder.controls(x, orderTotal)],
      ['服务名称', serviceIdentity],
      ['传输', (x) => badge(x.transport)],
      ['运行策略', (x) => badge(x.mode)],
      ['运行状态', (x) => badge(x.status || 'stopped')],
      ['能力列表', serviceCapabilities],
      ['缓存状态 / 时间', (x) => cacheInfo(x)],
    ],
    filters: [
      [
        'transport',
        '传输',
        [
          ['stdio', 'stdio'],
          ['streamable-http', 'Streamable HTTP'],
          ['sse', 'SSE'],
          ['rest', 'REST'],
        ],
      ],
      [
        'mode',
        '策略',
        [
          ['lazy', '按需'],
          ['eager', '常驻'],
          ['disabled', '禁用'],
        ],
      ],
      [
        'status',
        '状态',
        [
          ['running', '运行中'],
          ['ready', '就绪'],
          ['stopped', '已停止'],
          ['refresh_failed', '最近刷新失败'],
          ['failed', '连续失败'],
        ],
      ],
    ],
    rowActions: (r) => [
      button('能力/测试', () => mcpTools(r, isAdmin)),
      button('编辑', () => mcpEditor(r, refresh)),
      button('更多', () => mcpMore(r, refresh, isAdmin)),
    ],
    bulk: [
      ...['start', 'stop', 'refresh', 'lazy', 'enable', 'disable', 'delete'].map((a, i) => [
        ['启动', '停止', '刷新缓存', '设为按需', '设为常驻', '设为禁用', '删除'][i],
        (ids) =>
          ask('对 ' + ids.length + ' 个服务执行此操作？', async () => {
            const success = await batchJobs(
              '/mcps/batch',
              ids,
              { action: a },
              { autoCloseOnSuccess: a === 'delete', title: a === 'delete' ? '正在删除服务' : '后台任务' },
            );
            if (success && a === 'delete') toast('删除完成', 'success');
            return success;
          }),
      ]),
      [
        '导出',
        async (ids) =>
          download(
            'mcp-services.json',
            await api('/mcps/export', { method: 'POST', body: { ids, include_secrets: false } }),
          ),
        { reload: false },
      ],
    ],
  });
}
function mcpMore(r, refresh, isAdmin) {
  const d = dialog(
    r.name + ' · 服务操作',
    el(
      'div',
      { class: 'stack' },
      ...['start', 'stop', 'refresh', 'copy'].map((a, i) =>
        button(['启动服务', '停止服务', '刷新能力缓存', '复制服务'][i], async () => {
          try {
            const data = await api('/mcps/' + r.id + '/' + a, { method: 'POST' });
            detail('操作结果', data);
          } finally {
            refresh();
          }
        }),
      ),
      r.auth_type === 'oauth' ? button('OAuth 授权', () => oauthDialog(r, isAdmin, refresh)) : null,
      button(
        '删除服务',
        () =>
          ask('删除服务“' + r.name + '”？', async () => {
            await api('/mcps/' + r.id, { method: 'DELETE' });
            d.close();
            refresh();
          }),
        'danger',
      ),
    ),
  );
}
