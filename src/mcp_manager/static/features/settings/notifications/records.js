import {button,date,el,toast} from '../../../core/dom.js';
import {actions,check,chip,choice,dialog,feedback,grid,hint,input,invoke,label,pager,request,stack,statuses} from './controls.js';

async function detail(ctx,id,refresh) {
  const pane=dialog('投递详情',ctx.signal);
  let page=1;
  async function draw(){
    const row=await request('/events/'+id+'?page='+page);
    pane.body.replaceChildren(actions(chip(row.state),el('strong',{},row.title),hint(date(row.created))),
      hint('批次 '+row.id+' · 策略 '+row.version.slice(0,8)),
      el('pre',{},row.facts.details || [row.facts.method,row.facts.ip].filter(Boolean).join(' · ')));
    for(const d of row.deliveries){
      const result=feedback({...d.result,status:d.status});
      const info=stack(actions(el('strong',{},d.name),hint(ctx.types[d.provider]+' · 第 '+d.attempt+' 次'
        +(d.result.auto?' · 自动重试 '+d.result.auto:d.via?' · 手动重发':''))),result,
        hint('投递 '+d.id+' · '+date(d.started||d.created)));
      info.classList.add('nt-section');
      if(d.status==='pending'&&d.attempt>1)info.append(hint('下次尝试 '+date(d.available)));
      const target=ctx.rows.find(r=>r.id===d.target);
      if(target&&['failed','partial','unknown'].includes(d.status)){
        info.append(actions(button('测试当前渠道',async()=>{
          if(!confirm('向当前渠道发送一条合成测试消息？不会重发原通知。'))return;
          const test=await request('/channels/'+target.id+'/test','POST',{revision:target.revision});
          info.append(feedback(test));
        })));
      }
      if(!['pending','sending'].includes(d.status) && d.attempt===Math.max(...row.deliveries.filter(v=>v.target===d.target).map(v=>v.attempt))){
        const key=crypto.randomUUID?.()||Date.now()+'-'+Math.random();
        info.append(actions(button('手动重发',async()=>{
          if(!confirm('将向 '+d.name+' 再发送一次，可能造成重复。确定重发？'))return;
          await request('/deliveries/'+d.id+'/resend','POST',{key,confirm:true});
          toast('已加入队列','success');await draw();await refresh();
        })));
      }
      pane.body.append(info);
    }
    pane.foot.replaceChildren(button('刷新状态',draw),pager(page,row.total,20,p=>{page=p;return draw();}));
  }
  await draw();
}

export function records(ctx){
  const root=stack(),list=stack(),error=stack(),bulk=actions();
  const kind=choice([['','全部事件'],...Object.entries(ctx.policy.labels)]),
    status=choice([['','全部状态'],...Object.entries(statuses).filter(([k])=>k!=='expanding')]),
    channel=choice([['','全部渠道'],...ctx.rows.map(r=>[r.id,r.name+' · '+r.id.slice(0,6)])]),
    query=input('',{type:'search',placeholder:'按标题或名称搜索'}),from=input('',{type:'datetime-local'}),to=input('',{type:'datetime-local'}),
    size=choice(['10','20','50','100'],'20');
  let page=1, all=false, total=0, rows=[], sequence=0;
  const selected=new Set();
  const params=()=>({kind:kind.value,status:status.value,channel:channel.value,q:query.value,
    from:from.value?new Date(from.value).toISOString():'',to:to.value?new Date(to.value).toISOString():''});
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
    list.replaceChildren();
    if(!rows.length)list.append(el('div',{class:'nt-empty'},'暂无符合条件的消息记录'));
    for(const r of rows){
      const box=check('',picked(r.id),v=>{toggle(r.id,v);draw();});
      box.querySelector('input').setAttribute('aria-label','选择 '+r.title);
      list.append(el('article',{class:'nt-row'},actions(box,stack(el('strong',{},r.title),hint(date(r.created)))),
        stack(actions(chip(r.state),r.count>1?hint('合并 '+r.count+' 次'):null),
          hint(Object.entries(r.counts).map(([k,n])=>statuses[k]+' '+n).join(' · '))),
        actions(button('投递详情',()=>detail(ctx,r.id,load)),button('删除',()=>remove([r.id]),'danger'))));
    }
    list.append(actions(size,pager(page,total,Number(size.value),p=>{page=p;return load();})));
  }
  function load(){
    const current=++sequence;
    return invoke(error,async()=>{
      const data=await request('/events?'+new URLSearchParams({...params(),page,size:size.value}),'GET',undefined,ctx.signal);
      if(sequence!==current)return;
      rows=data.items;total=data.total;draw();
    });
  }
  const apply=()=>{reset();page=1;return load();};
  for(const item of [status,kind,channel,from,to,size])item.onchange=apply;
  query.oninput=()=>{reset();draw();};
  query.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();apply();}};
  size.setAttribute('aria-label','每页条数');
  root.append(grid(label('事件',kind),label('投递状态',status),label('渠道',channel),label('关键词',query),
    label('开始时间',from),label('结束时间',to)),actions(button('查询',apply,'primary'),button('刷新记录',load)),
    hint('按事件显示批次。数量包含重试，点击投递详情查看每个渠道的失败原因。'),bulk,error,list);
  load();
  return root;
}
