import {el, toast} from '../../../core/dom.js';
import {hint} from './controls.js';

const variables = {
  login: {
    name: ['登录用户的用户名', 'alex'],
    method: ['登录方式，密码登录或第三方平台标识', 'github'],
    ip: ['登录来源网段，未开启「包含脱敏 IP」或无法获取时为空', '192.0.2.0/24'],
    role: ['登录角色，admin 为管理员，user 为普通用户', 'admin'],
    severity: ['登录成功的通知级别', 'info'],
  },
  proposal: {
    name: ['提交提议的用户名', 'alex'],
    count: ['本批次待审批的提议总数', '2'],
    details: ['前 10 条提议的公开名称', '文档检索、工单查询'],
    severity: ['提议待审批的通知级别', 'info'],
  },
  mcp_invalidated: {
    name: ['发生状态变化的 MCP 服务名称', '文档检索'],
    phase: ['opened 表示失效，recovered 表示已恢复', 'recovered'],
    count: ['连续失败次数，恢复时取恢复前的次数', '3'],
    details: ['失败次数、阈值和错误码，或恢复说明，末尾标明作用域', '可用性已恢复 · 服务作用域'],
    severity: ['失效为 error，恢复为 success', 'success'],
  },
  scheduled_refresh: {
    'success.number': ['刷新成功的服务数，不含本次恢复的服务', '18'],
    'success.details': ['成功列表，每行一个服务', '• 工单查询'],
    'failed.number': ['本次明确失败的服务数，包含首次失败', '1'],
    'failed.details': ['失败列表，含失败项数、总项数和错误码', '• 文档检索（1/1 · discovery_failed）'],
    'recovered.number': ['本次恢复可用的服务数', '1'],
    'recovered.details': ['已恢复列表，每行一个服务', '• 网页阅读'],
    'disabled.number': ['因手动禁用而跳过的服务数', '1'],
    'disabled.details': ['手动禁用列表，每行一个服务', '• 会议记录'],
    'incomplete.number': ['因中断、取消或结果未知而未完成的服务数', '1'],
    'incomplete.details': ['未完成列表，每行一个服务', '• 日历同步'],
    duration: ['本次作业耗时，缺少作业记录时为空', '耗时 4.2 秒'],
    notes: ['新增失效、缺少授权主体或作业异常等补充说明', '其中新失效 1 个'],
    count: ['实际安排刷新的服务数，按服务去重，不含手动禁用', '21'],
    details: ['本次刷新汇总，含统计、异常和恢复明细及耗时', '成功 18\n失败 1\n• 文档检索（1/1 · discovery_failed）\n…'],
    severity: ['正常为 info，恢复为 success，异常为 warning，调度未受理为 error', 'warning'],
  },
};

function fields(kind, source) {
  const page = {login:'profile', proposal:'proposals'}[kind] || 'mcps';
  const descriptions = {
    ...variables[kind],
    event: kind === 'mcp_invalidated'
      ? ['随状态显示「MCP 失效」或「MCP 已恢复」', 'MCP 已恢复']
      : ['触发通知的事件名称', source.labels[kind]],
    time: ['事件发生时间，使用「运行与日志」设置的时区', '2027-01-02 09:30:00 CST'],
    url: ['相关页面链接，未配置有效的 HTTPS 外部地址时为空', 'https://example.org/#/' + page],
  };
  const keys = kind === 'scheduled_refresh' ? [...source.refresh_fields, ...source.variables] : source.variables;
  return keys.filter(key => Object.hasOwn(descriptions, key)).map(key => [key, ...descriptions[key]]);
}

export function variableGuide(editor, kind, source) {
  const title = editor.querySelector('input');
  const body = editor.querySelector('textarea');
  const destinations = [title, body].map((field, i) => el('button', {
    type:'button', onclick:() => select(field),
  }, i ? '正文' : '标题'));
  let target;
  function select(field) {
    target = field;
    destinations[0].setAttribute('aria-pressed', field === title);
    destinations[1].setAttribute('aria-pressed', field === body);
  }
  for (const field of [title, body]) {
    field.setSelectionRange(field.value.length, field.value.length);
    field.addEventListener('focus', () => select(field));
  }
  select(body);

  function insert(token) {
    const {selectionStart:start, selectionEnd:end, value, maxLength} = target;
    if (value.length - (end - start) + token.length > maxLength) {
      return toast('插入后将超过' + target.getAttribute('aria-label') + '的 ' + maxLength + ' 字限制', 'warning');
    }
    target.setRangeText(token, start, end, 'end');
    target.dispatchEvent(new Event('input', {bubbles:true}));
    target.focus();
  }

  const chips = el('div', {class:'nt-variable-chips'});
  const rows = el('div', {class:'nt-variable-list'},
    el('div', {class:'nt-variable-head'}, ['变量', '说明', '示例值'].map(name => el('span', {}, name))));
  for (const [key, description, sample] of fields(kind, source)) {
    const token = '{{' + key + '}}';
    const attrs = {type:'button', onclick:() => insert(token)};
    chips.append(el('button', {...attrs, 'aria-label':'插入 ' + token, title:description}, token));
    rows.append(el('button', {...attrs, class:'nt-variable-row',
      'aria-label':'插入' + description + '，' + token + '，示例值 ' + sample},
      el('code', {}, token), el('span', {}, description), el('span', {class:'nt-variable-example'}, sample)));
  }

  return el('section', {class:'nt-stack nt-variables', role:'group', 'aria-label':'可用变量'},
    el('div', {class:'nt-toolbar'}, el('strong', {}, '可用变量'),
      el('div', {class:'nt-variable-target', role:'group', 'aria-label':'插入位置'}, hint('插入到'), destinations)),
    chips, hint('点击变量或下方说明行，在光标处插入变量或替换选中的文字。' +
      (kind === 'scheduled_refresh' ? '列表变量单独占一行时，空列表会自动省去该行。' : '')),
    rows);
}
