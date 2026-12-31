import {button, el, loading, toast} from '../../../core/dom.js';
import {lazyTabPanels} from '../../../core/lazy-tabs.js';
import {actions,chip,hint,invoke,request,stack} from './controls.js';

export function notificationSettings(signal){
  const node=el('div',{class:'nt-root'});
  const error=stack(),panel=stack(),ctx={signal,reload};
  let initialized=false,version=0;
  node.append(error,panel);
  node.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&e.target.tagName==='INPUT')e.preventDefault();
  });
  async function loadChannels(){
    const rows=[];
    for(let page=1;;page++){
      const data=await request('/channels?size=100&page='+page,'GET',undefined,signal);
      rows.push(...data.items);
      if(rows.length>=data.total||!data.items.length)return rows;
    }
  }
  async function reload(){
    const v=++version;
    return invoke(error,async()=>{
      const [providers,policy,rows,health]=await Promise.all([
        request('/providers','GET',undefined,signal),request('/policy','GET',undefined,signal),
        loadChannels(),request('/health','GET',undefined,signal)]);
      if(v!==version||signal.aborted)return;
      if(ctx.dirty&&ctx.policy.version!==policy.version){
        throw new Error('其他管理员已修改策略，请保存本地内容后刷新页面。');
      }
      if(!ctx.dirty)ctx.editing=null;
      const clock = new Intl.DateTimeFormat('zh-CN', {
        timeZone: health.timezone, dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23',
      });
      ctx.date = value => value ? clock.format(new Date(value)) : '—';
      Object.assign(ctx,{providers,policy,rows,health,types:Object.fromEntries(providers.map(p=>[p.type_id,p.label]))});
      draw();
    });
  }
  function draw(){
    const {policy,health,rows}=ctx;
    const paused=policy.paused;
    const pause=async()=>{
      if(!confirm(paused?'恢复后仅发送新的事件。确定恢复？':'暂停会取消尚未开始的投递。在途请求可能已发出。确定暂停？'))return;
      await request(paused?'/resume':'/pause','POST',{revision:policy.revision});
      await reload();toast(paused?'已恢复推送':'已暂停推送','success');
    };
    const stats=el('div',{class:'nt-stats'});
    for(const [title,value,key] of [
      ['启用渠道',rows.filter(r=>r.enabled).length+' / '+rows.length,''],
      ['等待与发送中',health.pending,''],
      ['24 小时已受理',health.counts.accepted||0,'accepted'],
      ['24 小时异常',['failed','partial','unknown'].reduce((a,k)=>a+(health.counts[k]||0),0),'failed']]){
      stats.append(el('div',{},hint(title),el('strong',{class:'nt-'+key},value)));
    }
    const tabs=lazyTabPanels([
      ['channels','通知渠道',async () => (await import('./channels.js')).channels(ctx)],
      ['rules','事件与路由',async () => (await import('./rules.js')).rules(ctx)],
      ['records','消息记录',async () => (await import('./records.js')).records(ctx), {refresh:true}],
    ], {key:'notify_tab',label:'通知管理分类',signal});
    const issues=[];
    if(health.circuits)issues.push(health.circuits+' 个渠道已熔断，测试成功后恢复');
    if(health.errors)issues.push('后台异常 '+health.errors+' 次，请检查服务日志');
    if(health.oldest)issues.push('最早积压 '+ctx.date(health.oldest));
    if(health.heartbeat&&Date.now()-Date.parse(health.heartbeat)>90000)issues.push('队列心跳已过期');
    panel.replaceChildren(el('div',{class:'nt-toolbar'},
      stack(actions(el('h2',{},'通知管理'),chip(paused?'partial':'accepted',paused?'已暂停':'运行中')),
        hint('队列心跳 '+ctx.date(health.heartbeat)+' · '+health.timezone)),
      actions(button('刷新',reload),
        button(paused?'恢复推送':'暂停推送',pause,paused?'primary':''))),
      stats,...(issues.length?[el('div',{class:'nt-note',role:'status'},issues.join(' · '))]:[]),tabs);
  }
  return {node,activate(){
    if(initialized)return;
    initialized=true;
    panel.replaceChildren(loading('正在加载通知管理…'));
    reload().then(()=>{if(error.childElementCount){initialized=false;panel.replaceChildren(button('重新加载',reload));}});
  }};
}
