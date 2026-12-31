import { button, el, toast } from '../../../core/dom.js';
import { api } from '../../../core/http.js';

export const request = (path, method='GET', body, signal) =>
  api('/notifications' + path, {method, body, signal});
export const stack = (...kids) => el('div', {class:'nt-stack'}, ...kids);
export const grid = (...kids) => el('div', {class:'nt-grid'}, ...kids);
export const actions = (...kids) => el('div', {class:'actions nt-actions'}, ...kids);
export const hint = text => el('small', {class:'nt-hint'}, text);
export const input = (value='', attrs={}) => el('input', {value, autocomplete:'off', ...attrs});
export const label = (name, control, help) => {
  control.setAttribute('aria-label',name);
  return el('label', {class:'nt-field'}, el('span',{},name), control, help ? hint(help) : null);
};
export const choice = (options, value) => {
  const control = el('select',{},options.map(o => {
    const [key,title] = Array.isArray(o) ? o : [o,o];
    return el('option',{value:key},title);
  }));
  if(value != null) control.value = value;
  return control;
};
export function check(name, value, change) {
  const control = input('',{type:'checkbox',checked:value,'aria-label':name});
  control.onchange = () => change(control.checked);
  return el('label',{class:'nt-check'},control,name);
}
export function dialog(title, signal) {
  const body = el('div',{class:'dialog-body nt-stack'});
  const foot = actions();
  const node = el('dialog',{class:'nt-dialog','aria-label':title},
    el('div',{class:'dialog-head'},el('h2',{},title),button('关闭',()=>node.close())), body, foot);
  const close = () => node.close();
  signal.addEventListener('abort', close,{once:true});
  node.onclose = () => {signal.removeEventListener('abort',close);node.remove();};
  document.body.append(node);
  node.showModal();
  return {body,foot,close,node};
}
export const statuses = {
  pending:'排队中',expanding:'分配中',sending:'发送中',accepted:'已受理',failed:'失败',
  partial:'部分受理',unknown:'结果未知',suppressed:'已抑制',
};
export const reasons = {
  disabled:'事件已关闭',channel_disabled:'渠道未启用或已删除',circuit_open:'渠道熔断，请测试恢复',
  unsubscribed:'未订阅',rule:'规则已排除',paused:'全局暂停',recovery_off:'未开启恢复提醒',
  expired:'排队超时',cooldown:'冷却期内',global_limit:'超过全局上限',destination_changed:'渠道目标已变更',
};
export const chip = (key,title) => el('span',{class:'nt-chip nt-'+key},title || statuses[key] || key);
export function feedback(result) {
  return stack(actions(chip(result.status || 'suppressed'),
    result.http_status ? hint('HTTP '+result.http_status) : null,
    result.provider_code != null ? hint('业务码 '+result.provider_code) : null,
    result.elapsed_ms != null ? hint(result.elapsed_ms+' ms') : null,
    result.rule ? hint('规则 '+result.rule) : null,
    result.route_mode ? hint(({direct:'直连',follow_system:'系统代理策略',custom:'专用代理'})[result.route_mode]) : null),
    result.message || reasons[result.reason] || null,
    result.accepted_count != null ? hint('受理 '+result.accepted_count+' · 拒收 '+result.rejected_count) : null,
    result.retry_after ? hint('平台要求等待 '+result.retry_after+' 秒') : null);
}
export function pager(page, total, size, jump) {
  const pages = Math.max(1,Math.ceil(total/size));
  const prev = button('上一页',()=>jump(page-1)), next = button('下一页',()=>jump(page+1));
  prev.disabled = page<=1;
  next.disabled = page>=pages;
  return actions(hint('共 '+total+' 条'),prev,page+' / '+pages,next);
}
export async function invoke(output, fn) {
  output.replaceChildren();
  try { await fn(); }
  catch(error) {
    if(error.name==='AbortError') return;
    output.replaceChildren(el('div',{class:'error',role:'alert'},error.message));
    toast(error.message,'warning');
  }
}
