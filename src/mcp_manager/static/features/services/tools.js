import { button, el, loading, pretty, toast } from '../../core/dom.js';
import { renderFullJson } from '../../core/files.js';
import { check, dialog, field, jsonField, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { jobDialog } from '../../core/jobs.js';
import { capabilityBrowser } from './capability-browser.js';

export function mcpTools(service, canManage) {
  return capabilityBrowser({
    resource: '/mcps/' + service.id + '/capabilities',
    title: service.name + ' · 能力目录',
    onTool: canManage ? (tool) => testTool(service, tool) : null,
    refreshAction: canManage
      ? async () => {
          await api('/mcps/' + service.id + '/refresh', { method: 'POST' });
          toast('缓存已刷新', 'success');
        }
      : null,
    actions: canManage ? [button('测试用例', () => testCases(service))] : [],
  });
}
async function testCases(service) {
  const panel = el('div', { class: 'stack' }, loading('正在加载测试用例…')),
    popup = dialog(service.name + ' · 测试用例', panel);
  try {
    const data = await api('/mcps/' + service.id + '/test-cases');
    if (!popup.isConnected) return;
    const fieldset = jsonField(
      '显式测试用例',
      data.cases || [],
      '仅运行你配置并启用的用例。格式：[{"id":"case-1","name":"查询测试","tool":"工具名","arguments":{},"enabled":true}]',
    );
    panel.replaceChildren(
      el('p', { class: 'notice' }, '批量测试只运行保存的显式用例，不会自动调用未知工具。'),
      fieldset.node,
      el(
        'div',
        { class: 'actions' },
        button('保存用例', async () => {
          const cases = fieldset.value();
          if (!Array.isArray(cases)) throw new Error('用例必须为数组');
          await api('/mcps/' + service.id + '/test-cases', { method: 'PUT', body: { cases } });
          toast('用例已保存');
        }),
        button(
          '运行已保存用例',
          async () => jobDialog(await api('/mcps/' + service.id + '/test-all', { method: 'POST' })),
          'primary',
        ),
      ),
    );
  } catch (error) {
    if (popup.isConnected) panel.replaceChildren(el('div', { class: 'error', role: 'alert' }, error.message));
  }
}
function testTool(service, tool) {
  const abort = new AbortController();
  const schema = tool.inputSchema || {},
    props = schema.properties || {},
    fields = {},
    generated = el('div', { class: 'form-grid' }),
    args = jsonField('工具参数 JSON', {}, '复杂对象与数组可直接使用 JSON 编辑。');
  let jsonMode = false;
  for (const [k, p] of Object.entries(props)) {
    let f;
    if (p.enum)
      f = selectField(
        k,
        p.default ?? p.enum[0],
        p.enum.map((x) => [String(x), String(x)]),
      );
    else if (p.type === 'boolean') f = check(k, p.default ?? false);
    else if (['object', 'array'].includes(p.type))
      f = jsonField(k, p.default ?? (p.type === 'array' ? [] : {}));
    else
      f = field(
        k,
        p.default ?? '',
        p.type === 'number' || p.type === 'integer' ? 'number' : 'text',
        p.description || '',
      );
    if (schema.required?.includes(k) && p.type !== 'boolean') f.input.required = true;
    fields[k] = [p, f];
    generated.append(f.node);
  }
  const read = () => {
    const out = {};
    for (const [k, [p, f]] of Object.entries(fields)) {
      if (p.type === 'boolean') out[k] = f.input.checked;
      else if (f.input.value !== '' || schema.required?.includes(k)) {
        out[k] = p.enum
          ? p.enum.find((v) => String(v) === f.input.value)
          : ['object', 'array'].includes(p.type)
            ? f.value()
            : ['number', 'integer'].includes(p.type)
              ? Number(f.input.value)
              : f.input.value;
      }
    }
    return out;
  };
  args.node.hidden = true;
  const toggle = button('切换 JSON 参数', () => {
    if (!jsonMode) {
      args.input.value = pretty(read());
      jsonMode = true;
      generated.hidden = true;
      args.node.hidden = false;
      toggle.textContent = '使用表单参数';
    } else {
      const parsed = args.value();
      for (const [k, [p, f]] of Object.entries(fields)) {
        if (p.type === 'boolean') f.input.checked = !!parsed[k];
        else
          f.input.value = ['object', 'array'].includes(p.type)
            ? pretty(parsed[k] ?? (p.type === 'array' ? [] : {}))
            : (parsed[k] ?? '');
      }
      const extra = Object.keys(parsed).filter((k) => !fields[k]);
      if (extra.length)
        throw new Error('JSON 含扩展参数 ' + extra.join(', ') + '，请保持 JSON 模式以保留它们');
      jsonMode = false;
      generated.hidden = false;
      args.node.hidden = true;
      toggle.textContent = '切换 JSON 参数';
    }
  });
  if (!Object.keys(props).length) {
    jsonMode = true;
    generated.hidden = true;
    args.node.hidden = false;
  }
  const result = el('pre', {}, '执行结果将在这里显示。'),
    err = el('div', { class: 'error', hidden: true }),
    submit = el('button', { type: 'submit', class: 'primary' }, '执行工具');
  const form = el(
    'form',
    { class: 'stack' },
    el('p', { class: 'notice' }, '此操作将真实调用下游工具，可能产生数据变更。请检查参数后执行。'),
    toggle,
    generated,
    args.node,
    err,
    submit,
    result,
  );
  form.noValidate = true;
  form.onsubmit = async (e) => {
    e.preventDefault();
    submit.disabled = true;
    err.hidden = true;
    result.textContent = '正在执行…';
    try {
      const value = await api('/mcps/' + service.id + '/test', {
        method: 'POST',
        body: { tool: tool.name, arguments: jsonMode ? args.value() : read() },
        signal: abort.signal,
      });
      await renderFullJson(result, value, { signal: abort.signal });
    } catch (x) {
      err.textContent = x.message;
      err.hidden = false;
      result.textContent = '执行失败';
    } finally {
      submit.disabled = false;
    }
  };
  const popup = dialog('测试 · ' + tool.name, form);
  popup.addEventListener('close', () => abort.abort(), { once: true });
}
