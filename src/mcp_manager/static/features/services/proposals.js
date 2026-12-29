import { badge, button, date, el, title, toast } from '../../core/dom.js';
import { ask, detail, dialog, field, formAction, formDialog, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { batchJobs, batchResults } from '../../core/jobs.js';
import { tablePage } from '../../core/table.js';
import { capabilityBrowser } from './capability-browser.js';
import { proposalEditor } from './editor.js';

async function rejectProposal(row, refresh) {
  const reason = field('拒绝原因', '', 'textarea');
  reason.input.required = true;
  formDialog(
    '拒绝 MCP 提议',
    [reason.node],
    async () => {
      await api('/mcp-proposals/' + row.id + '/reject', {
        method: 'POST',
        body: { reason: reason.input.value },
      });
      refresh();
    },
    { saveLabel: '确认拒绝' },
  );
}
function proposalTestResult(row) {
  const result = row.test_result || {},
    tested = row.tested_at ? el('span', { class: 'subtext' }, '最近测试：' + date(row.tested_at)) : null;
  if (row.test_status === 'success') {
    const errors = new Map((result.capability_errors || []).map((x) => [x.capability, x.error])),
      part = (key, label, count) =>
        errors.has(key)
          ? label + '不可用（' + errors.get(key) + '）'
          : label + ' ' + (count ?? 0) + (key === 'tools' ? ' 个' : '');
    return el(
      'div',
      {},
      errors.size ? '部分可用' : '成功',
      el(
        'span',
        { class: 'subtext' },
        [
          ['tools', '工具', result.tool_count],
          ['resources', '资源', result.resource_count],
          ['prompts', '提示词', result.prompt_count],
          ['templates', '模板', result.template_count],
          ['skills', '技能', result.skill_count],
        ]
          .map((x) => part(...x))
          .join(' · '),
      ),
      tested,
    );
  }
  if (row.test_status === 'failed')
    return el(
      'div',
      {},
      el('span', { class: 'danger' }, '测试失败'),
      el('span', { class: 'subtext danger' }, row.test_error || '原因未知'),
      tested,
    );
  if (row.test_status === 'cancelled') return el('div', {}, '已取消', tested);
  return el('div', {}, '待测试（pending）', tested);
}
function proposalTestButton(row, refresh) {
  const resource = '/mcp-proposals/' + row.id + '/test-capabilities';
  const showCached = () => capabilityBrowser({ resource, title: row.name + ' · 测试能力' });
  const test = async () => {
    toast('正在测试 MCP 连接…', 'info');
    try {
      const result = await api('/mcp-proposals/' + row.id + '/test?summary=true', { method: 'POST' });
      toast('测试成功：发现 ' + (result.tool_count || 0) + ' 个工具', 'success');
      showCached();
    } catch (e) {
      toast('测试失败：' + e.message, 'fail');
    } finally {
      refresh();
    }
  };
  return button('能力测试', async () => {
    if (row.auth_type === 'oauth') {
      toast('OAuth 类型需要在审批通过并授权后验证', 'warning');
      return;
    }
    if (row.test_status === 'success') {
      const choice = dialog(
        '已有能力目录',
        el(
          'div',
          { class: 'stack' },
          el('p', { class: 'notice' }, '检测到已缓存的能力目录，可直接查看，或重新连接服务刷新能力目录。'),
          el(
            'div',
            { class: 'actions' },
            button('查看缓存能力目录', () => {
              choice.close();
              showCached();
            }),
            button(
              '刷新能力目录',
              async () => {
                choice.close();
                await test();
              },
              'primary',
            ),
          ),
        ),
      );
      return;
    }
    await test();
  });
}

export async function proposals(main, signal, { refresh }) {
  main.append(title('MCP 审批', '审核 Agent 提交的标准 MCP 配置，配置策略并测试后加入服务列表。'));
  await tablePage(main, {
    path: '/mcp-proposals',
    signal,
    columns: [
      [
        'MCP',
        (x) =>
          el(
            'div',
            {},
            el('strong', {}, x.name),
            el('span', { class: 'subtext' }, x.purpose || '未声明用途'),
          ),
      ],
      ['来源', (x) => el('div', {}, x.source || 'agent', el('span', { class: 'subtext code' }, x.token_id))],
      ['协议', (x) => badge(x.transport)],
      ['声明能力', (x) => (x.declared_capabilities || []).join('、') || '—'],
      ['请求权限', (x) => (x.requested_permissions || []).join('、') || '—'],
      ['状态', (x) => badge(x.status)],
      ['测试结果', proposalTestResult],
      ['策略 / 隔离', (x) => (x.mode || '待配置') + ' / ' + (x.isolation || '待配置')],
      ['提交时间', (x) => date(x.created_at)],
    ],
    filters: [
      [
        'status',
        '状态',
        [
          ['pending', '待审批'],
          ['incomplete', '待完善配置'],
          ['approved', '已审批'],
          ['rejected', '已拒绝'],
        ],
      ],
    ],
    rowActions: (r) => [
      button('详情', async () => detail('提议详情', await api('/mcp-proposals/' + r.id))),
      ...(!['approved', 'rejected'].includes(r.status) && r.test_status === 'success'
        ? [
            button('能力目录', () =>
              capabilityBrowser({
                resource: '/mcp-proposals/' + r.id + '/test-capabilities',
                title: r.name + ' · 测试能力',
              }),
            ),
          ]
        : []),
      ...(!['approved', 'rejected'].includes(r.status)
        ? [
            button('配置', () => proposalEditor(r, refresh)),
            proposalTestButton(r, refresh),
            button(
              '通过',
              () =>
                ask(
                  '确认通过并添加到 MCP 服务列表？' +
                    (r.mode && r.isolation
                      ? ''
                      : '（未配置启动策略/实例隔离，将使用默认值：按需/服务共享。也可稍后在 MCP 服务列表内配置）'),
                  async () => {
                    await api('/mcp-proposals/' + r.id + '/approve', { method: 'POST', body: {} });
                    refresh();
                  },
                ),
              'primary',
            ),
            button('拒绝', () => rejectProposal(r, refresh), 'danger'),
          ]
        : []),
      button(
        '删除',
        () =>
          ask('从审批列表删除“' + r.name + '”？', async () => {
            await api('/mcp-proposals/' + r.id, { method: 'DELETE' });
            refresh();
          }),
        'danger',
      ),
    ],
    bulk: [
      [
        '批量配置',
        (ids) => {
          const mode = selectField('启动策略', 'lazy', [
              ['lazy', '按需'],
              ['eager', '常驻'],
              ['disabled', '禁用'],
            ]),
            isolation = selectField('实例隔离', 'service', [
              ['service', '服务共享'],
              ['user', '用户隔离'],
              ['session', '会话隔离'],
            ]),
            ci = selectField('OAuth 配置隔离', '', [
              ['', '未设置'],
              ['shared', '共享配置'],
              ['user', '独享配置'],
            ]);
          return formAction('批量配置', [mode.node, isolation.node, ci.node], () =>
            batchResults('/mcp-proposals/batch', ids, {
              action: 'configure',
              configuration: {
                mode: mode.input.value,
                isolation: isolation.input.value,
                config_isolation: ci.input.value || null,
              },
            }),
          );
        },
      ],
      [
        '批量测试',
        (ids) =>
          batchJobs(
            '/mcp-proposals/batch-test',
            ids,
            {},
            { title: 'MCP 批量测试', stopLabel: '停止测试', completeLabel: '关闭' },
          ),
      ],
      [
        '批量通过',
        (ids) =>
          ask(
            '通过 ' +
              ids.length +
              ' 条提议并添加服务？（未配置启动策略/实例隔离的将使用默认值：按需/服务共享。也可稍后在 MCP 服务列表内配置）',
            () => batchResults('/mcp-proposals/batch', ids, { action: 'approve' }),
          ),
      ],
      [
        '批量拒绝',
        (ids) => {
          const reason = field('统一拒绝原因', '', 'textarea');
          reason.input.required = true;
          return formAction('批量拒绝', [reason.node], () =>
            batchResults('/mcp-proposals/batch', ids, { action: 'reject', reason: reason.input.value }),
          );
        },
      ],
      [
        '批量删除',
        (ids) =>
          ask('删除 ' + ids.length + ' 条审批记录？', () =>
            batchResults('/mcp-proposals/batch', ids, { action: 'delete' }),
          ),
      ],
    ],
  });
}
