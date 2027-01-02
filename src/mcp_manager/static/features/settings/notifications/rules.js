import {button, el, toast} from '../../../core/dom.js';
import {channelPicker} from './channel-picker.js';
import {tabPanels} from '../../../core/navigation.js';
import {api} from '../../../core/http.js';
import {actions, check, chip, choice, dialog, grid, hint, input, invoke, label, request, stack} from './controls.js';

export function documentOf(source){
  const {events,retention_days,max_batches,max_sends,failure_limit,expiry_minutes}=source;
  return structuredClone({events,retention_days,max_batches,max_sends,failure_limit,expiry_minutes});
}

function bound(object,key,item){
  item.oninput=()=>object[key]=item.type==='number'?Number(item.value):item.value;
  return item;
}
function refreshFields(editor, keys){
  const names={success:'成功',failed:'失败',recovered:'已恢复',disabled:'手动禁用',incomplete:'未完成'};
  const body=editor.querySelector('textarea');
  body.rows=10;
  let target=body;
  editor.addEventListener('focusin',e=>{
    if(e.target.matches('input,textarea'))target=e.target;
  });
  const list=el('div',{class:'nt-refresh-vars'});
  for(const key of keys){
    const [kind,type]=key.split('.');
    const name=names[kind]?names[kind]+(type==='number'?'数量':'列表'):({duration:'耗时',notes:'作业说明'})[kind];
    const token='{{'+key+'}}';
    const insert=button(token,()=>{
      target.setRangeText(token,target.selectionStart,target.selectionEnd,'end');
      target.dispatchEvent(new Event('input',{bubbles:true}));
      target.focus();
    });
    insert.setAttribute('aria-label','插入'+name);
    list.append(actions(hint(name),insert));
  }
  return stack(hint('点击变量可插入标题或正文。列表每行一个服务，空列表不占行。'),list);
}

function template(source,defaults){
  const fallback=defaults?'留空恢复默认内容':'留空沿用事件模板';
  const fields=stack(
    label(defaults?'标题模板':'规则标题',bound(source,'title',input(source.title,{placeholder:fallback,maxlength:160}))),
    label(defaults?'正文模板':'规则正文',bound(source,'body',el('textarea',{rows:3,maxlength:3000,placeholder:fallback},source.body))),
  );
  if(defaults)fields.prepend(actions(el('strong',{},'事件模板'),button('恢复默认模板',()=>{
    Object.assign(source,defaults);
    fields.querySelector('input').value=source.title;
    fields.querySelector('textarea').value=source.body;
    fields.dispatchEvent(new Event('input',{bubbles:true}));
  }),hint('标题或正文留空时，保存后恢复对应的默认内容。')));
  return fields;
}
function editTargets(ctx,rule,refresh){
  const pane=dialog('条件适用渠道',ctx.signal);
  const copy=structuredClone(rule);
  pane.body.append(channelPicker(ctx,copy,'条件适用渠道',true));
  pane.foot.append(button('取消',pane.close),button('确定',()=>{
    rule.targets=copy.targets;
    pane.close();
    refresh();
  },'primary'));
}

function conditions(ctx,kind,setting){
  const list=stack(), note=hint('');
  const fields={
    login:[['role','登录角色'],['method','登录方式'],['name','用户名']],
    proposal:[['name','提议人用户名']],
    mcp_invalidated:[['phase','故障阶段'],['name','服务名称'],['severity','级别']],
    scheduled_refresh:[['severity','级别']],
  }[kind];
  const options={
    role:[['admin','管理员'],['user','普通用户']],
    method:[['密码','密码登录']],
    phase:[['opened','失效'],['recovered','已恢复']],
    severity:[['warning','警告'],['error','错误'],['success','恢复'],['info','正常']],
  };
  function matchValue(rule){
    if(!options[rule.field])return bound(rule,'value',input(rule.value,{placeholder:'填写完整名称，精确匹配',maxlength:128}));
    const select=choice(options[rule.field]);
    if(!options[rule.field].some(([key])=>key===rule.value))select.add(new Option(rule.value,rule.value));
    select.value=rule.value;
    if(rule.field==='method'){
      ctx.methods??=api('/oauth-identity-providers',{signal:ctx.signal}).then(data=>data.items)
        .catch(()=>{ctx.methods=null;return [];});
      ctx.methods.then(items=>{
        for(const item of items){
          const known=[...select.options].find(option=>option.value===item.slug);
          if(known)known.textContent=item.name;
          else select.add(new Option(item.name,item.slug));
        }
      });
    }
    return bound(rule,'value',select);
  }
  function draw(){
    note.textContent=!setting.rules.length?'不设条件时，事件触发后发送给所有已订阅且启用的渠道。':
      '按顺序为每个渠道匹配，首条命中生效。'+(setting.rules.some(r=>r.action==='send')
        ? '有「仅发送」条件时，未匹配的消息不发送。':'只有「排除」条件时，其余消息照常发送。');
    list.replaceChildren();
    for(const [i,r] of setting.rules.entries()){
      const available=fields.some(([key])=>key===r.field)?fields:[...fields,[r.field,r.field]];
      const field=choice(available,r.field);
      const op=choice([['send','仅发送'],['suppress','排除']],r.action);
      field.onchange=()=>{
        r.field=field.value;
        r.value=options[r.field]?.[0][0]??'';
        draw();
      };
      op.onchange=()=>{r.action=op.value;draw();};
      const up=button('上移',()=>{setting.rules.splice(i,1);setting.rules.splice(i-1,0,r);draw();});
      up.disabled=!i;
      list.append(el('div',{class:'nt-section nt-stack'},
        actions(el('strong',{},'条件 '+(i+1)),up,button('移除',()=>{setting.rules.splice(i,1);draw();})),
        grid(label('匹配字段',field),label('等于',matchValue(r)),label('动作',op)),
        actions(button('选择适用渠道',()=>editTargets(ctx,r,draw)),
          hint(r.targets.length?'已限定 '+r.targets.length+' 个渠道':'适用全部订阅渠道')),
        r.action==='send'?stack(hint('规则标题和正文分别覆盖事件模板，留空的部分沿用事件模板。'),template(r)):null));
    }
  }
  draw();
  return stack(actions(el('strong',{},'发送条件'),button('添加条件',()=>{
    const field=fields[0][0];
    setting.rules.push({field,value:options[field]?.[0][0]??'',action:'send',targets:[],title:'',body:''});
    draw();
  })),note,list);
}

export function rules(ctx) {
  const source=ctx.policy;
  const root=stack(),status=el('div',{role:'status'}),content=stack();
  content.classList.add('nt-event-cards');
  let doc=ctx.editing || documentOf(source);
  function render(){
    ctx.editing=doc;
    content.replaceChildren();
    for(const [key,title] of Object.entries(source.labels)){
      const event=doc.events[key];
      const desc={login:'密码与已绑定的第三方登录',mcp_invalidated:'连续故障达到阈值时提醒，手动停用除外',
        proposal:'同一批次合并为一条',scheduled_refresh:'默认仅异常或恢复时提醒'};
      const count=ctx.rows.filter(row=>row.enabled&&(event.all_channels||event.targets.includes(row.id))).length;
      const open=()=>{
        const value=structuredClone(event);
        const pane=dialog('配置'+title,ctx.signal);
        pane.node.classList.add('nt-event-editor');
        const switches=actions();
        if(key==='scheduled_refresh')switches.append(check('每次刷新都发送',value.every,v=>value.every=v));
        if(key==='mcp_invalidated')switches.append(check('同时通知恢复',value.recovery,v=>value.recovery=v));
        if(key==='login')switches.append(check('包含脱敏 IP',value.include_ip,v=>value.include_ip=v));
        const cooldown=bound(value,'cooldown',input(value.cooldown,{type:'number',min:0,max:86400,required:''}));
        const editor=template(value,source.templates[key]);
        const scheduled=key==='scheduled_refresh';
        const tabs=tabPanels([
          ['channels','接收渠道',stack(channelPicker(ctx,value,title+'的通知渠道'))],
          ['format','消息模板',stack(editor,
            grid(label('冷却时间（秒）',cooldown),switches),
            scheduled?hint('关闭每次通知时，仅本次刷新失败、已恢复、未完成或调度异常时发送。未完成表示任务中断、取消或没有明确结果。'):null,
            scheduled?refreshFields(editor,source.refresh_fields):null,
            hint('可用变量 '+(scheduled?['details','count','event','severity','time','url']:source.variables)
              .map(k=>'{{'+k+'}}').join(' ')))],
          ['rules','发送条件',conditions(ctx,key,value)],
        ],{key:'event_options',label:title+'的配置分类',persist:false});
        pane.body.append(tabs);
        pane.foot.append(hint('应用后请在事件列表保存策略。'),button('取消',pane.close),
          button('应用配置',()=>{
            if(!cooldown.checkValidity())return toast('冷却时间须为 0 到 86400 的整数','warning');
            if(value.rules.some(rule=>!rule.value.trim()))return toast('请填写发送条件的匹配值','warning');
            doc.events[key]=value;
            ctx.dirty=true;
            pane.close();
            render();
            status.textContent='已应用「'+title+'」配置，保存策略后生效。';
          },'primary'));
      };
      content.append(el('article',{class:'nt-section nt-stack'},
        el('div',{class:'nt-toolbar'},stack(el('strong',{},title),hint(desc[key])),
          check('开启'+title,event.enabled,v=>event.enabled=v)),
        el('div',{class:'nt-toolbar'},actions(
          chip(count?'pending':'suppressed',(event.all_channels?'自动订阅 ':'已选 ')+count+' 个渠道'),
          hint(event.rules.length?event.rules.length+' 条条件':'触发即发送'),
          hint(event.cooldown?'冷却 '+event.cooldown+' 秒':'无冷却')),
          button('配置',open))));
    }
    const limits={max_batches:'全局批次上限 / 分钟',max_sends:'全局投递上限 / 分钟',failure_limit:'连续失败熔断次数',
      retention_days:'记录保留天数',expiry_minutes:'排队有效期（分钟）'};
    content.append(el('details',{class:'nt-section'},el('summary',{},'防轰炸与记录保留'),
      grid(...Object.entries(limits).map(([k,title])=>label(title,bound(doc,k,input(doc[k],{type:'number',min:1})))))));
  }
  render();
  content.oninput=()=>ctx.dirty=true;
  const save=()=>invoke(status,async()=>{
    const result=await request('/policy/publish','POST',{...doc,revision:source.revision});
    source.revision=result.revision;
    ctx.editing=null;
    ctx.dirty=false;
    toast('策略已保存并生效','success');
    await ctx.reload();
  });
  const history=async()=>{
    const pane=dialog('历史策略',ctx.signal);
    const error=stack(),list=stack();
    const limit=input(source.history_limit,{type:'number',min:1,max:100});
    limit.classList.add('nt-history-limit');
    let rows=[];
    async function refresh(){
      rows=await request('/policy/history','GET',undefined,ctx.signal);
      list.replaceChildren();
      for(const item of rows){
        const use=button('载入编辑',()=>{
          if(ctx.dirty&&!confirm('载入后将替换当前未保存的修改，继续吗？'))return;
          doc=documentOf(item.document);
          ctx.dirty=true;
          render();
          pane.close();
          status.textContent='已载入 '+item.version.slice(0,8)+'，点击「保存策略」后才会生成新版本并生效。';
        });
        const remove=button('删除',()=>invoke(error,async()=>{
          if(!confirm('确定删除这条历史策略？'))return;
          const result=await request('/policy/history/'+item.version,'DELETE',{revision:source.revision});
          source.revision=result.revision;
          await refresh();
        }),'danger');
        const enabled=Object.keys(item.document.events).filter(key=>item.document.events[key].enabled);
        list.append(el('div',{class:'nt-section nt-stack'},
          el('div',{class:'nt-toolbar'},actions(el('strong',{},ctx.date(item.created)),
            item.active?chip('accepted','当前生效策略'):null,hint(item.version.slice(0,8))),
            actions(use,item.active?null:remove)),
          hint(enabled.length?'已开启 '+enabled.map(key=>source.labels[key]).join('、'):'所有事件均已关闭'),
          el('details',{},el('summary',{},'查看配置'),el('pre',{},JSON.stringify(item.document,null,2)))));
      }
    }
    const update=button('保存',()=>invoke(error,async()=>{
      const value=limit.valueAsNumber;
      if(!Number.isInteger(value)||value<1||value>100)throw new Error('请填写 1 至 100 的整数');
      if(value<rows.length&&!confirm('这会删除最早的 '+(rows.length-value)+' 条历史策略，继续吗？'))return;
      const result=await request('/policy/history','PUT',{revision:source.revision,history_limit:value});
      Object.assign(source,result);
      await refresh();
      toast('保留数量已更新','success');
    }),'primary');
    limit.addEventListener('keydown',event=>{
      if(event.key==='Enter'){
        event.preventDefault();
        update.click();
      }
    });
    pane.body.append(el('div',{class:'nt-history-setting'},label('最多保留策略数',limit),update),
      hint('包含当前生效策略。超出数量时自动删除最早的历史策略，载入编辑不会立即生效。'),error,list);
    await invoke(error,refresh);
  };
  root.append(actions(hint('当前版本 '+source.version.slice(0,8)),button('历史策略',history)),
    content,status,actions(button('保存策略',save,'primary')));
  return root;
}
