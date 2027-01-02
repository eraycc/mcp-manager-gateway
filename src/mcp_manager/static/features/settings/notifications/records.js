import {renderPagination} from '../../../core/pagination.js';
import {button,el,toast} from '../../../core/dom.js';
import {actions,check,chip,choice,dialog,feedback,grid,hint,input,invoke,label,request,stack,statuses} from './controls.js';

const deliveryLabels = {...statuses, accepted:'全部受理', failed:'全部失败', expanding:'排队中'};
function deliveryBadge(row){
  return chip(row.state,deliveryLabels[row.state]);
}
function eventBadge(row){
  const options={
    opened:['failed','已失效'], recovered:['accepted','已恢复'],
    success:['accepted',row.kind==='scheduled_refresh'?'全部成功':'成功'],
    failed:['failed','部分失败'], incomplete:['partial','未完成'], submitted:['pending','已提交'],
  };
  const value=options[row.event_status];
  return value ? chip(...value) : '—';
}

function messagePanel(row){
  const root=el('section',{class:'nt-message','aria-label':'通知内容'});
  const attempts=row.deliveries.filter(item=>item.notification);
  if(!attempts.length){
    const sent=row.deliveries.some(item=>item.started);
    root.append(hint(sent?'此页历史投递没有原文快照，原策略已不可用。':'此页暂无已发送的通知。'));
    return root;
  }
  const title=el('strong'), body=el('div',{class:'nt-message-body',tabindex:0}), caption=hint('');
  function show(item){
    caption.textContent=item.reconstructed?'按历史策略还原，可能与原文不同':'发送内容';
    title.textContent=item.notification.title;
    body.textContent=item.notification.content;
    body.scrollTop=0;
  }
  const distinct=new Set(attempts.map(item=>JSON.stringify(item.notification)));
  const header=actions(caption);
  if(distinct.size>1){
    const select=choice(attempts.map(d=>[d.id,d.name+' · 第 '+d.attempt+' 次']));
    select.setAttribute('aria-label','查看渠道原文');
    select.onchange=()=>show(attempts.find(d=>d.id===select.value));
    header.append(select);
  }
  root.append(header,title,body);
  show(attempts[0]);
  return root;
}

async function detail(ctx,id,refresh) {
  const pane=dialog('投递详情',ctx.signal);
  pane.node.classList.add('nt-delivery-dialog');
  let page=1, size=20;
  async function draw(){
    const row=await request('/events/'+id+'?page='+page+'&size='+size);
    const meta=actions(el('strong',{},ctx.policy.labels[row.kind]),row.object||null,
      eventBadge(row),deliveryBadge(row),hint(ctx.date(row.created)));
    const attempts=el('div',{class:'nt-attempts'});
    pane.body.replaceChildren(meta,hint('批次 '+row.id+' · 策略 '+row.version.slice(0,8)),
      messagePanel(row),el('strong',{},'渠道投递 · 共 '+row.total+' 次'),attempts);
    for(const d of row.deliveries){
      const result=feedback({...d.result,status:d.status});
      const options=actions();
      const info=el('article',{class:'nt-attempt'},
        el('div',{class:'nt-toolbar'},actions(el('strong',{},d.name),
          hint(ctx.types[d.provider]+' · 第 '+d.attempt+' 次'
            +(d.result.auto?' · 自动重试 '+d.result.auto:d.via?' · 手动重发':'')),
          hint(ctx.date(d.started||d.created))),options),result);
      info.title='投递 '+d.id;
      if(d.status==='pending'&&d.attempt>1)info.append(hint('下次尝试 '+ctx.date(d.available)));
      const target=ctx.rows.find(r=>r.id===d.target);
      if(target&&['failed','partial','unknown'].includes(d.status)){
        options.append(button('测试当前渠道',async()=>{
          if(!confirm('向当前渠道发送一条合成测试消息？不会重发原通知。'))return;
          const test=await request('/channels/'+target.id+'/test','POST',{revision:target.revision});
          info.append(feedback(test));
        }));
      }
      if(!['pending','sending'].includes(d.status) && d.attempt===Math.max(...row.deliveries.filter(v=>v.target===d.target).map(v=>v.attempt))){
        const key=crypto.randomUUID?.()||Date.now()+'-'+Math.random();
        options.append(button('手动重发',async()=>{
          if(!confirm('将向 '+d.name+' 再发送一次，可能造成重复。确定重发？'))return;
          await request('/deliveries/'+d.id+'/resend','POST',{key,confirm:true});
          toast('已加入队列','success');await draw();await refresh();
        }));
      }
      attempts.append(info);
    }
    const foot=el('div',{class:'pagination'});
    renderPagination(foot,{page,page_size:size,total:row.total},(p,n)=>{page=p;size=n;return draw();});
    pane.foot.replaceChildren(button('刷新状态',draw));
    if(row.total>10)pane.foot.append(foot);
  }
  await draw();
}

export function records(ctx){
  const root=el('div',{class:'card table-card nt-records'}),
    list=el('div',{class:'table-scroll'}),error=stack(),bulk=el('div',{class:'toolbar bulk-actions'}),
    foot=el('div',{class:'pagination'});
  const kind=choice([['','全部事件'],...Object.entries(ctx.policy.labels)]),
    status=choice([['','全部状态'],...Object.entries(deliveryLabels).filter(([k])=>k!=='expanding')]),
    channel=choice([['','全部渠道'],...ctx.rows.map(r=>[r.id,r.name+' · '+r.id.slice(0,6)])]),
    query=input('',{type:'search',placeholder:'按标题或名称搜索'}),from=input('',{type:'datetime-local'}),to=input('',{type:'datetime-local'});
  let page=1, size=20, all=false, total=0, rows=[], sequence=0;
  const selected=new Set();
  const params=()=>({kind:kind.value,status:status.value,channel:channel.value,q:query.value,
    from:from.value,to:to.value});
  const toggle=(id,v)=>{if(v===all)selected.delete(id);else selected.add(id);};
  const picked=id=>all!==selected.has(id);
  function reset(){all=false;selected.clear();}
  async function remove(ids){
    const spec=ids?{ids}:all?{all,exclude:[...selected],filters:params()}:{ids:[...selected]};
    const preview=await request('/events/delete-preview','POST',spec);
    if(!preview.count)return toast('没有符合条件的记录');
    if(!confirm('删除 '+preview.count+' 条通知记录？排队项将取消，发送中的批次会跳过。'+(preview.more?'本次最多处理 1000 条。':'')))return;
    const result=await request('/events/delete','POST',{confirm:true,token:preview.token});
    toast('已删除 '+result.deleted+' 条，跳过 '+result.skipped+' 条','success');
    reset();page=1;await load();
  }
  function draw(){
    bulk.replaceChildren(check('选择本页',rows.length&&rows.every(r=>picked(r.id)),v=>{rows.forEach(r=>toggle(r.id,v));draw();}),
      button(all?'取消全选':'全选筛选结果',()=>{all=!all;selected.clear();draw();}),
      hint('已选 '+(all?total-selected.size:selected.size)+' 项'),
      button('删除所选',()=>remove(),'danger'));
    const body=el('tbody');
    const headers=['选择','时间','事件','对象','事件状态','投递状态','操作'];
    const table=el('table',{'aria-label':'通知消息记录'},
      el('thead',{},el('tr',{},headers.map(text=>el('th',{scope:'col'},text)))),body);
    list.replaceChildren(table);
    if(!rows.length) body.append(el('tr',{},el('td',{colspan:7,class:'muted'},'暂无符合条件的消息记录')));
    for(const r of rows){
      const box=check('',picked(r.id),v=>{toggle(r.id,v);draw();});
      box.querySelector('input').setAttribute('aria-label','选择 '+r.title);
      body.append(el('tr',{},
        el('td',{},box),el('td',{},ctx.date(r.created)),
        el('td',{},el('strong',{},ctx.policy.labels[r.kind]),r.count>1?hint('合并 '+r.count+' 次'):null),
        el('td',{class:'nt-record-title'},r.object||'—'),
        el('td',{},eventBadge(r)),el('td',{},deliveryBadge(r)),
        el('td',{},actions(button('投递详情',()=>detail(ctx,r.id,load)),button('删除',()=>remove([r.id]),'danger')))));
    }
    renderPagination(foot,{page,page_size:size,total},(p,n)=>{page=p;size=n;return load();});
  }
  function load(){
    const current=++sequence;
    return invoke(error,async()=>{
      const data=await request('/events?'+new URLSearchParams({...params(),page,size}),'GET',undefined,ctx.signal);
      if(sequence!==current)return;
      rows=data.items;total=data.total;draw();
    });
  }
  const apply=()=>{reset();page=1;return load();};
  for(const item of [status,kind,channel,from,to])item.onchange=apply;
  query.oninput=()=>{reset();draw();};
  query.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();apply();}};
  root.append(el('div',{class:'toolbar nt-filters'},
    label('事件',kind),label('投递状态',status),label('渠道',channel),label('关键词',query),
    label('开始时间',from),label('结束时间',to),actions(button('查询',apply,'primary'),button('刷新记录',load))),
    el('div',{class:'toolbar'},hint('时间按 '+ctx.health.timezone+' 显示和筛选。投递状态按每个渠道最近一次尝试汇总，详情可查看原文、重试和失败原因。')),
    bulk,error,list,foot);
  load();
  return root;
}
