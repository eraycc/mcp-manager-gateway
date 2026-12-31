import {button, el, toast, date} from '../../../core/dom.js';
import {actions, check, chip, choice, dialog, grid, hint, input, invoke, label, reasons, request, stack} from './controls.js';

export function documentOf(source){
  const {events,retention_days,max_batches,max_sends,failure_limit,expiry_minutes}=source;
  return structuredClone({events,retention_days,max_batches,max_sends,failure_limit,expiry_minutes});
}

function bound(object,key,item){
  item.oninput=()=>object[key]=item.type==='number'?Number(item.value):item.value;
  return item;
}
function template(source){
  return stack(label('标题模板',bound(source,'title',input(source.title,{placeholder:'留空使用事件默认标题',maxlength:160}))),
    label('正文模板',bound(source,'body',el('textarea',{rows:3,maxlength:3000,placeholder:'留空使用事件默认正文'},source.body))));
}
function targets(ctx,setting){
  const list=grid();
  for(const row of ctx.rows){
    list.append(check(row.name+' · '+row.id.slice(0,6),setting.targets.includes(row.id),v=>{
      setting.targets=setting.targets.filter(x=>x!==row.id);
      if(v)setting.targets.push(row.id);
    }));
  }
  if(!ctx.rows.length)list.append(hint('还没有渠道，请先创建。'));
  return list;
}
function subscriptions(ctx,event,title){
  const root=stack(), members=grid(), counter=hint(''), note=hint('');
  root.setAttribute('role','group');
  root.setAttribute('aria-label',title+'的通知渠道');
  const enabled=ctx.rows.filter(row=>row.enabled);
  const auto=check('自动包含以后启用的渠道',event.all_channels,value=>{
    choose(value ? [] : enabled.map(row=>row.id),value);
  });
  function choose(ids,all=false){
    event.all_channels=all;
    event.targets=ids;
    ctx.dirty=true;
    draw();
  }
  function draw(){
    auto.querySelector('input').checked=event.all_channels;
    const ids=event.all_channels?enabled.map(row=>row.id):event.targets;
    const count=enabled.filter(row=>ids.includes(row.id)).length;
    counter.textContent='已选 '+count+' / '+enabled.length+' 个已启用渠道';
    note.textContent=event.all_channels?'自动订阅所有已启用渠道，包括今后新增并启用的渠道。':
      count?'只发给勾选的渠道。已选渠道停用期间不发送，重新启用后恢复。':'未选择已启用渠道，本事件暂时不会发送。';
    members.replaceChildren();
    for(const row of ctx.rows){
      const selected=ids.includes(row.id);
      if(!row.enabled&&!selected)continue;
      const name=row.name+' · '+ctx.types[row.type_id]+' · '+row.id.slice(0,6);
      const option=check(name,selected,value=>{
        const next=ids.filter(id=>id!==row.id);
        if(value)next.push(row.id);
        choose(next);
        members.querySelectorAll('input').forEach(box=>{
          if(box.getAttribute('aria-label')===name)box.focus();
        });
      });
      if(!row.enabled)option.append(chip('suppressed','已停用'));
      else if(row.paused)option.append(chip('failed','已熔断'));
      members.append(option);
    }
    if(!ctx.rows.length)members.append(hint('还没有渠道，请先创建。'));
    else if(!enabled.length)members.append(hint('请在通知渠道中启用至少一个渠道。'));
  }
  draw();
  root.append(actions(el('strong',{},'接收渠道'),counter),
    actions(button('全选当前已启用',()=>choose(enabled.map(row=>row.id))),
      button('清空选择',()=>choose([])),auto),members,note);
  return root;
}

function conditions(ctx,setting){
  const list=stack();
  const draw=()=>{
    list.replaceChildren();
    for(const [i,r] of setting.rules.entries()){
      const field=choice([['name','对象名称'],['role','登录角色'],['phase','故障阶段'],['method','登录方式'],['severity','级别']],r.field);
      const op=choice([['send','发送'],['suppress','抑制']],r.action);
      list.append(el('div',{class:'nt-section nt-stack'},
        actions(el('strong',{},'规则 '+(i+1)),button('上移',()=>{if(i){setting.rules.splice(i,1);setting.rules.splice(i-1,0,r);draw();}}),
          button('移除',()=>{setting.rules.splice(i,1);draw();})),
        grid(label('匹配字段',bound(r,'field',field)),label('等于',bound(r,'value',input(r.value))),
          label('动作',bound(r,'action',op))),hint('目标留空表示适用所有已订阅渠道'),targets(ctx,r),template(r)));
    }
  };
  draw();
  return stack(hint('按顺序匹配，首条命中生效。角色可填 admin 或 user，故障阶段为 opened 或 recovered。'),
    list,actions(button('添加条件',()=>{setting.rules.push({field:'role',value:'admin',action:'send',targets:[],title:'',body:''});draw();}),
      label('未命中时',bound(setting,'unmatched',choice([['send','发送'],['suppress','抑制']],setting.unmatched)))));
}
export function rules(ctx) {
  const source=ctx.policy;
  const root=stack(),status=el('div',{role:'status'}),content=stack();
  let doc=ctx.editing || documentOf(source);
  function render(){
    ctx.editing=doc;
    content.replaceChildren();
    for(const [key,title] of Object.entries(source.labels)){
      const event=doc.events[key];
      const members=subscriptions(ctx,event,title);
      const switches=actions();
      if(key==='scheduled_refresh')switches.append(check('每次刷新都发送',event.every,v=>event.every=v));
      if(key==='mcp_invalidated')switches.append(check('同时通知恢复',event.recovery,v=>event.recovery=v));
      if(key==='login')switches.append(check('包含脱敏 IP',event.include_ip,v=>event.include_ip=v));
      const desc={login:'密码与已绑定的第三方登录',mcp_invalidated:'只在连续故障达阈值时提醒，手动停用除外',
        proposal:'同一批次合并为一条',scheduled_refresh:'默认仅异常或恢复时提醒'};
      content.append(el('article',{class:'nt-section nt-stack'},
        el('div',{class:'nt-toolbar'},stack(el('strong',{},title),hint(desc[key])),
          check('开启'+title,event.enabled,v=>event.enabled=v)),
        el('details',{},el('summary',{},'订阅范围、模板与路由 · '+event.rules.length+' 条条件'),
          stack(members,switches,
            label('冷却时间（秒）',bound(event,'cooldown',input(event.cooldown,{type:'number',min:0,max:86400}))),
            hint('可用变量 '+source.variables.map(k=>'{{'+k+'}}').join(' ')),template(event),conditions(ctx,event)))));
    }
    const limits={max_batches:'全局批次上限 / 分钟',max_sends:'全局投递上限 / 分钟',failure_limit:'连续失败熔断次数',
      retention_days:'记录保留天数',expiry_minutes:'排队有效期（分钟）'};
    content.append(el('details',{class:'nt-section'},el('summary',{},'防轰炸与记录保留'),
      grid(...Object.entries(limits).map(([k,title])=>label(title,bound(doc,k,input(doc[k],{type:'number',min:1})))))));
  }
  render();
  const save=action=>invoke(status,async()=>{
    if(action==='publish'&&!confirm('发布当前事件策略？保存后对新事件生效。'))return;
    const result=await request('/policy/'+action,action==='draft'?'PUT':'POST',{...doc,revision:source.revision});
    source.revision=result.revision;
    if(action==='draft'){source.draft=structuredClone(doc);toast('草稿已保存','success');return;}
    ctx.editing=null;ctx.dirty=false;toast('策略已发布','success');await ctx.reload();
  });
  content.oninput=()=>ctx.dirty=true;
  const history=async()=>{
    const pane=dialog('策略版本',ctx.signal);
    for(const item of await request('/policy/history')){
      pane.body.append(el('div',{class:'nt-section'},actions(hint(date(item.created)),chip('pending',item.version.slice(0,8)),
        button('载入编辑',()=>{doc=item.document;ctx.dirty=true;render();pane.close();})),
        el('details',{},el('summary',{},'查看配置'),el('pre',{},JSON.stringify(item.document,null,2)))));
    }
  };
  root.append(actions(hint('当前版本 '+source.version.slice(0,8)),button('版本历史',history),
    button('载入草稿',()=>{if(!source.draft.events)return toast('还没有保存的草稿');doc=structuredClone(source.draft);render();ctx.dirty=true;})),
    content,status,actions(button('模拟策略',()=>simulate(ctx,doc)),button('保存草稿',()=>save('draft')),
      button('发布策略',()=>save('publish'),'primary')));
  return root;
}

export function simulate(ctx,doc){
  const pane=dialog('模拟策略',ctx.signal),result=stack(),kind=choice(Object.entries(ctx.policy.labels));
  const role=choice(['admin','user']),name=input(),method=input(),phase=choice(['opened','recovered']);
  const severity=choice(['info','warning','error','success']);
  pane.body.append(hint('使用合成数据预览。不会发送消息，也不消耗额度。实时冷却和限流由投递时决定。'),
    grid(label('事件',kind),label('对象名称',name),label('登录角色',role),label('登录方式',method),
      label('故障阶段',phase),label('级别',severity)),result);
  pane.foot.append(button('运行模拟',()=>invoke(result,async()=>{
    const facts={severity:severity.value};
    if(name.value)facts.name=name.value;
    if(kind.value==='login'){facts.role=role.value;facts.method=method.value||'密码';}
    if(kind.value==='mcp_invalidated')facts.phase=phase.value;
    const rows=await request('/simulate','POST',{kind:kind.value,facts,policy:doc});
    if(!rows.length)result.append(hint('尚无可模拟的渠道。'));
    for(const row of rows)result.append(el('div',{class:'nt-section'},
      actions(el('strong',{},row.name),chip(row.reason?'suppressed':'accepted',row.reason?reasons[row.reason]:'拟发送'),
        hint((row.rule?'规则 '+row.rule:'默认路由')+' · '+row.bytes+' B')),
      el('pre',{},row.message.title+'\n'+row.message.content)));
  }),'primary'));
}
