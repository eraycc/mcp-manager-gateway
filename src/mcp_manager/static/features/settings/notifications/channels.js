import {button, el, icon, toast} from '../../../core/dom.js';
import {actions, check, chip, choice, dialog, feedback, grid, hint, input, invoke, label, pager, request, stack} from './controls.js';

function editor(ctx, row, copy=false) {
  const saved = row && !copy;
  const {body, foot, close, node} = dialog(saved?'编辑渠道':'新建渠道',ctx.signal);
  const type = choice([['','请选择渠道类型'],...ctx.providers.map(p=>[p.type_id,p.label])],row?.type_id);
  type.disabled=!!saved;
  const name = input(copy?row.name+' 副本':row?.name,{maxlength:80,placeholder:'例如 生产运维群'});
  const order = input(row?.sort_order??0,{type:'number',min:-9999,max:9999});
  const retries=input(row?.retries??3,{type:'number',min:0,max:10});
  let enabled=saved && row.enabled, privateAllowed=saved && row.config.allow_private;
  const extra=stack(), status=el('div',{role:'status'});
  const fields = new Map(), sensitive = new Set(), edited = new Set();
  let reset=false;
  function draw() {
    const p = ctx.providers.find(v=>v.type_id===type.value);
    extra.replaceChildren();status.replaceChildren();fields.clear();sensitive.clear();edited.clear();
    if(!p) return;
    let visible = false;
    const reveal = button('显示敏感字段', () => invoke(status, async () => {
      const raw = !visible && saved && !reset
        ? await request('/channels/'+row.id+'/reveal','POST',{revision:row.revision},ctx.signal) : {};
      if (!node.open || type.value !== p.type_id || !extra.contains(reveal)) return;
      visible = !visible;
      reveal.querySelector('.button-label').textContent = visible ? '隐藏敏感字段' : '显示敏感字段';
      reveal.setAttribute('aria-pressed', String(visible));
      for (const key of sensitive) {
        const control = fields.get(key);
        if (!edited.has(key)) control.value = visible ? raw[key] || '' : '';
        if (control.tagName === 'INPUT') control.type = visible ? 'text' : 'password';
        else control.classList.toggle('nt-masked', !visible);
      }
    }));
    const c = row?.type_id===p.type_id ? row.config : {};
    const help=el('div',{class:'nt-note'},p.help,' ',p.help_url?
      el('a',{href:p.help_url,target:'_blank',rel:'noopener noreferrer'},'查看官方说明'):null);
    const values=grid();
    const field = (k, title, secret=false, options=[], required=false) => {
      const text=['condition','body','headers'].includes(k);
      const control = options.length?choice(options,c[k]):text?
        el('textarea',{rows:3,spellcheck:'false',autocomplete:'off'}):
        input(secret?'':c[k],{type:secret?'password':'text',autocomplete:secret?'new-password':'off'});
      const has=secret&&saved&&row.has[k];
      if(has) control.placeholder='已配置，点击显示可查看原值';
      if(secret) {
        sensitive.add(k);
        if(text) control.classList.add('nt-masked');
        control.addEventListener('input', () => edited.add(k));
      }
      fields.set(k,control);
      const wrapper=label(title,control,has?'未编辑时保留原值，编辑后留空将移除该值':null);
      if(required) wrapper.classList.add('nt-required');
      return wrapper;
    };
    for(const f of p.fields)values.append(field(f.key,f.label,f.secret,f.options,f.required));
    const net=el('details',{class:'nt-section',open:p.type_id==='gotify'?'':null},el('summary',{},'网络与代理'));
    const options=stack();
    if(p.type_id!=='smtp'){
      if(!['webhook','custom'].includes(p.type_id)){
        const address=field('base_url','基础地址');
        fields.get('base_url').placeholder=p.base||'按平台选择或填写自建地址';
        options.append(address,button('恢复默认地址',()=>{fields.get('base_url').value='';}));
      }
      const proxy=choice([['follow_system','跟随系统'],['direct','强制直连'],['custom','专用代理']],c.proxy_mode||'follow_system');
      fields.set('proxy_mode',proxy);
      const proxyURL=field('proxy_url','专用代理地址',true);
      proxy.onchange=()=>{proxyURL.hidden=proxy.value!=='custom';};
      proxy.onchange();
      options.append(label('代理模式',proxy),proxyURL);
    }
    options.append(check('允许访问内网目标',!!privateAllowed,v=>privateAllowed=v),
      hint('仅用于可信自建服务。变更端点需重填凭据，已排队的旧目标消息将被拦截。'));
    net.append(options);
    extra.append(help,actions(reveal),values,net);
    if(saved) extra.append(check('无法解密时重置凭据并重新配置',reset,v=>reset=v));
  }
  type.onchange=draw;
  draw();
  body.append(grid(label('渠道类型',type),label('渠道名称',name),label('排序序号',order,'数值越小越先发送，同序号按名称排序'),
    label('自动重试次数',retries,'默认 3 次，填 0 关闭。仅重试可确认未受理的临时故障。'),
    check('启用渠道',!!enabled,v=>enabled=v)),extra,status);
  const payload=()=>{
    if(!type.value||!name.value.trim())throw new Error('请选择渠道类型并填写名称');
    const config = {}, clear = [];
    for (const [key, control] of fields) {
      if (sensitive.has(key) && !edited.has(key)) continue;
      if (sensitive.has(key) && saved && !control.value) clear.push(key);
      else config[key] = control.value;
    }
    config.allow_private=!!privateAllowed;
    return {id:saved?row.id:undefined,revision:saved?row.revision:undefined,name:name.value.trim(),type_id:type.value,
      config,clear,enabled:!!enabled,sort_order:Number(order.value),retries:Number(retries.value),reset};
  };
  foot.append(hint('测试会真实发送一条合成消息，不保存配置。'),
    button('测试发送',()=>invoke(status,async()=>{
      const result=await request('/test','POST',payload());
      status.replaceChildren(feedback(result));status.scrollIntoView({block:'nearest'});
    })),button('保存渠道',()=>invoke(status,async()=>{
      await request(saved?'/channels/'+row.id:'/channels',saved?'PATCH':'POST',payload());
      close();toast('渠道已保存','success');await ctx.reload();
    }),'primary'));
}

export function channels(ctx) {
  const selected=new Set();
  const root=stack(),list=stack(),bulk=actions();
  const search=input('',{type:'search',placeholder:'搜索渠道名称或类型','aria-label':'搜索渠道'});
  let page=1;
  const size=10;
  const rows=()=>ctx.rows.filter(r=>(r.name+ctx.types[r.type_id]).toLowerCase().includes(search.value.trim().toLowerCase()));
  const chosen=()=>ctx.rows.filter(r=>selected.has(r.id));
  const operation=async(action,targets)=>{
    const testing=action==='测试';
    if(!targets.length)return;
    if((testing&&targets.length>1||action==='删除'||!testing&&targets.length>1) &&
      !confirm(action+' '+targets.length+' 个渠道？'+(testing?'每个渠道将真实发送一条测试消息。':action==='删除'?'保留历史记录，未发送的投递将被抑制。':'')))return;
    const panel=testing||targets.length>1?dialog(action+'结果',ctx.signal):null;
    const progress=el('strong',{role:'status'});
    panel?.body.append(progress);
    let done=0;
    for(const row of targets){
      if(ctx.signal.aborted)break;
      progress.textContent='正在处理 '+(done+1)+' / '+targets.length;
      const result=stack(el('strong',{},row.name));
      result.classList.add('nt-section');
      panel?.body.append(result);
      try {
        const path='/channels/'+row.id;
        if(testing) result.append(feedback(await request(path+'/test','POST',{revision:row.revision})));
        else {
          await request(path,action==='删除'?'DELETE':'PATCH',{revision:row.revision,enabled:action==='启用'});
          result.append(chip('accepted','已'+action));
        }
      } catch(error) {
        if(!panel)throw error;
        result.append(el('span',{class:'error'},error.message));
      }
      done++;
    }
    progress.textContent='已处理 '+done+' / '+targets.length;
    selected.clear();
    await ctx.reload();
  };
  function drawBulk(){
    bulk.replaceChildren(hint('已选 '+chosen().length+' 项'),
      ...['测试','启用','停用','删除'].map(a=>button('批量'+a,()=>operation(a,chosen()),a==='删除'?'danger':'')),
      button('取消选择',()=>{selected.clear();draw();}));
    bulk.hidden=!chosen().length;
  }
  function draw(){
    const filtered=rows();
    page=Math.max(1,Math.min(page,Math.ceil(filtered.length/size)));
    const slice=filtered.slice((page-1)*size,page*size);
    list.replaceChildren();
    drawBulk();
    if(!slice.length){
      list.append(el('div',{class:'nt-empty'},icon('globe'),el('strong',{},ctx.rows.length?'没有匹配渠道':'尚未配置通知渠道'),
        hint(ctx.rows.length?'尝试其他关键词。':'从 14 种模板中选择一个。创建后，在事件与路由中开启需要的提醒。')));
      return;
    }
    list.append(actions(check('选择本页',slice.every(r=>selected.has(r.id)),v=>{
      slice.forEach(r=>v?selected.add(r.id):selected.delete(r.id));draw();
    }),hint('按发送优先级排列 · 数值小的优先')));
    for(const row of slice){
      const selector=check('',selected.has(row.id),v=>{v?selected.add(row.id):selected.delete(row.id);draw();});
      selector.querySelector('input').setAttribute('aria-label','选择 '+row.name);
      const tested=row.last_test;
      list.append(el('article',{class:'nt-row'},
        actions(selector,el('span',{class:'nt-order'},row.sort_order),
          stack(el('strong',{},row.name),hint(ctx.types[row.type_id]+' · '+row.id.slice(0,6)+' · 重试 '+row.retries+' 次'))),
        stack(actions(chip(row.enabled?'accepted':'suppressed',row.enabled?'已启用':'已停用'),
          row.paused?chip('failed','已熔断'):null,row.failures?hint('连续失败 '+row.failures+' 次'):null),
          hint(tested.at?'最近测试 '+statusesLabel(tested)+' · '+ctx.date(tested.at):'尚未测试')),
        actions(button('测试',()=>operation('测试',[row])),button('编辑',()=>editor(ctx,row)),
          button(row.enabled?'停用':'启用',()=>operation(row.enabled?'停用':'启用',[row])),
          button('复制',()=>editor(ctx,row,true)),button('删除',()=>operation('删除',[row]),'danger'))));
    }
    list.append(pager(page,filtered.length,size,n=>{page=n;draw();}));
  }
  function statusesLabel(result){return result.status==='accepted'?'已受理':result.message||'失败';}
  search.oninput=()=>{page=1;selected.clear();draw();};
  root.append(el('div',{class:'nt-toolbar'},search,button('新建渠道',()=>editor(ctx),'primary')),bulk,list);
  draw();
  return root;
}
