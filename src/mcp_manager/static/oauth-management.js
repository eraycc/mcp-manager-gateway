import {api,button,check,date,dialog,el,field,formDialog,renderPagination,run,selectField,toast} from './core.js';

const path='/oauth-mcp-clients';
const pinnedPath='/oauth-mcp-cimd-pinned';
const kinds={preregistered:'预注册', dcr:'动态注册', cimd:'元数据文档'};
const reasons={owner_disabled:'账户停用',token_disabled:'令牌失效',token_rotated:'令牌已轮换',
 client_changed:'客户端变更',server_disabled:'服务已关闭',refresh_reuse:'检测到刷新令牌重用',unbound:'已解绑'};

export function copyValue(label,value){
 return el('div',{class:'oauth-value'},el('span',{class:'muted'},label),el('code',{},value),
  button('复制',async()=>{await navigator.clipboard.writeText(value);toast(label+'已复制')}));
}

export function revokeBinding(item,refresh){
 formDialog('确认解绑',[
  el('p',{},'将断开 ',el('bdi',{},item.client_name),' 的连接，现有访问和刷新令牌将立即失效。'),
  el('p',{class:'notice'},'仅解除此项授权，其他客户端和直接 Bearer 连接不受影响。')
 ],async()=>{
  await api('/tokens/'+item.api_token_id+'/oauth-grants/'+item.id,{method:'DELETE'});
  await refresh();toast('已解除授权');
 },{saveLabel:'确认解绑'});
}

export function grantCard(item,reload,selection){
 const revoked=item.status==='revoked';
 const detail=(name,value)=>el('div',{},el('small',{class:'muted'},name),el('div',{},value||'—'));
 const pick=check('选择',selection?.has(item.id));
 pick.input.setAttribute('aria-label','选择 '+item.client_name+' 的授权记录');
 pick.input.onchange=()=>selection?.toggle(item,pick.input.checked);
 const remove=()=>{
  formDialog('删除授权记录',[
   el('p',{},'删除「'+item.client_name+'」的这条授权记录？'),
   el('p',{class:'notice'},revoked?'仅删除记录，不影响已注册客户端。':
    '将先解绑（访问与刷新令牌立即失效）再删除记录，不影响已注册客户端。')],async()=>{
   await api('/oauth-mcp-grants/'+item.id,{method:'DELETE'});
   selection?.delete(item.id);
   await reload();toast('已删除授权记录');
  },{saveLabel:'确认删除'});
 };
 return el('article',{class:'oauth-record'},
  el('div',{class:'oauth-row'},selection?pick.node:null,el('strong',{},el('bdi',{},item.client_name)),
   el('span',{class:'badge blue'},kinds[item.kind]),
   revoked?el('span',{class:'badge bad'},reasons[item.reason]||'已撤销'):el('span',{class:'badge good'},'已授权'),
   revoked?null:button('解绑',()=>revokeBinding(item,reload),'danger'),
   selection?button('删除记录',remove,'danger'):null),
  item.username?el('p',{},el('bdi',{},item.username),' / ',el('bdi',{},item.token_name)):null,
  el('div',{class:'oauth-facts'},
   detail('客户端主机',item.client_host||'未声明'),detail('回调主机',item.redirect_host),detail('授权范围',item.scope),
   detail('授权时间',date(item.created_at)),detail('最近使用',date(item.last_used_at)),
   revoked?detail('撤销时间',date(item.revoked_at)):null),
  item.client_id?el('small',{class:'code muted'},item.client_id):null);
}

export async function bindings(row, refresh){
 const {items}=await api('/tokens/'+row.id+'/oauth-grants');
 const box=el('div',{class:'stack'});
 const modal=dialog('OAuth 客户端 · '+row.name,box);
 if(!items.length)box.append(el('p',{},'此令牌尚未绑定客户端。'));
 for(const item of items){
  box.append(grantCard({...item,api_token_id:row.id},async()=>{modal.close();await refresh()}));
 }
}

function editor(reload,row){
 const name=field('客户端名称',row?.client_name);
 name.input.required=true;
 const redirects=field('精确回调地址，每行一个',row?.redirect_uris.join('\n'),'textarea');
 redirects.input.required=true;
 const method=selectField('令牌端点认证方法',row?.token_endpoint_auth_method||'none',
  ['none','client_secret_basic','client_secret_post']);
 method.input.disabled=!!row;
 const scope=selectField('范围上限',row?.scope||'mcp offline_access',['mcp','mcp offline_access']);
 formDialog(row?'编辑预注册客户端':'预注册客户端',[name.node,redirects.node,method.node,scope.node],async()=>{
  const body={client_name:name.input.value,scope:scope.input.value,
   redirect_uris:redirects.input.value.split('\n').map(x=>x.trim()).filter(Boolean)};
  if(row){
   if(!confirm('更新客户端会撤销已有授权。继续吗？'))throw Error('未更新客户端');
   await api(path+'/'+row.id,{method:'PATCH',body});
  }else{
   body.token_endpoint_auth_method=method.input.value;
   const result=await api(path,{method:'POST',body});
   const box=el('div',{class:'stack'},copyValue('Client ID',result.client_id));
   if(result.client_secret)box.append(el('strong',{},'Client Secret 仅显示一次，请立即妥善保存'),
    copyValue('Client Secret',result.client_secret));
   dialog('客户端已创建',box);
  }
  await reload();
 });
}

function clientCard(row,reload,selection){
 function change(remove){
  const action=remove?'删除':row.disabled?'启用':'禁用';
  formDialog(action+'客户端',[el('p',{},action+'「'+row.client_name+'」？'),
   el('p',{class:'notice'},remove||!row.disabled?'将立即撤销 '+row.active_grants+' 项授权，重新启用也不会恢复。':'客户端可以重新发起授权。')
  ],async()=>{
   await api(path+'/'+row.id,remove?{method:'DELETE'}:{method:'PATCH',body:{disabled:!row.disabled}});
   selection?.delete(row.id);
   await reload();toast('已'+action);
  },{saveLabel:'确认'+action});
 }
 const pick=check('选择',selection?.has(row.id));
 pick.input.setAttribute('aria-label','选择 '+row.client_name);
 pick.input.onchange=()=>selection?.toggle(row,pick.input.checked);
 const bindings=row.bindings?.length?el('p',{class:'muted'},'绑定：'+row.bindings.map(b=>
  b.username+' / '+b.token_name+'（'+b.active_grants+' 项授权）').join('；')):el('p',{class:'muted'},'暂无绑定授权');
 return el('article',{class:'oauth-record'},
  el('div',{class:'oauth-row'},selection?pick.node:null,el('strong',{},el('bdi',{},row.client_name)),
   el('span',{class:'badge blue'},kinds[row.kind]),
   el('span',{class:'badge '+(row.disabled?'bad':'good')},row.disabled?'已禁用':'已启用'),
   el('span',{class:'muted'},row.active_grants+' 项授权')),
  copyValue('Client ID',row.client_id),
  bindings,
  el('p',{class:'muted'},'最近使用 '+date(row.last_used_at)),
  el('div',{class:'oauth-row oauth-actions'},
   row.kind==='preregistered'?button('编辑',()=>editor(reload,row)):null,
   button(row.disabled?'启用':'禁用',()=>change(false)),button('删除',()=>change(true),'danger')),
  el('details',{},el('summary',{},'回调与认证配置'),
   el('p',{},'创建于 '+date(row.created_at)+' · '+row.token_endpoint_auth_method+' · '+row.scope),
   el('pre',{},row.redirect_uris.join('\n'))));
}

function pinnedEditor(reload){
 const doc=field('CIMD 文档 JSON（粘贴客户端元数据文档全文）','','textarea',
  '按文档内的 client_id 精确预置。服务器无法访问客户端域名时使用，校验与在线拉取一致。');
 doc.input.required=true;doc.input.rows=10;
 formDialog('预置 CIMD 文档',[doc.node],async()=>{
  let document;
  try{document=JSON.parse(doc.input.value)}catch{throw Error('JSON 格式不正确')}
  await api(pinnedPath,{method:'POST',body:{document}});
  await reload();toast('已预置文档');
 },{saveLabel:'保存预置'});
}

function pinnedCard(row,reload){
 return el('article',{class:'oauth-record'},
  el('div',{class:'oauth-row'},el('strong',{},el('bdi',{},row.client_name||'（文档无效）')),
   el('span',{class:'badge blue'},'管理预置'),
   button('删除',()=>{
    formDialog('删除预置文档',[el('p',{},'删除「'+row.client_name+'」的预置文档？'),
     el('p',{class:'notice'},'之后将恢复在线拉取；服务器仍访问不了该域名时，此客户端将无法授权。')],async()=>{
     await api(pinnedPath+'?client_id='+encodeURIComponent(row.client_id),{method:'DELETE'});
     await reload();toast('已删除预置');
    },{saveLabel:'确认删除'});
   },'danger')),
  copyValue('Client ID',row.client_id),
  el('details',{},el('summary',{},'回调地址'),el('pre',{},row.redirect_uris.join('\n'))));
}

export function management(original,signal,updateOrigin){
 const root=el('section',{class:'card stack oauth-management'});
 const view=selectField('管理内容','clients',[['clients','已注册客户端'],['grants','授权记录'],['pinned','预置 CIMD 文档']]);
 const query=field('搜索客户端','','search');
 const kind=selectField('接入方式','',[['','全部方式'],...Object.entries(kinds)]);
 const status=selectField('授权状态','active',[['active','已授权'],['revoked','已撤销'],['','全部状态']]);
 const user=selectField('用户','',[['','全部用户']]);
 const list=el('div',{class:'stack','aria-live':'polite'}),foot=el('div',{class:'pagination'});
 const batch=el('div',{class:'oauth-row oauth-batch',hidden:true});
 const grantBatch=el('div',{class:'oauth-row oauth-batch',hidden:true});
 const grantSelected=new Map();
 const grantSelection={has:id=>grantSelected.has(id),delete:id=>{grantSelected.delete(id);syncGrantBatch()},
  toggle:(row,on)=>{on?grantSelected.set(row.id,row.client_name):grantSelected.delete(row.id);syncGrantBatch()}};
 function syncGrantBatch(){
  grantBatch.hidden=!grantSelected.size||view.input.value!=='grants';
  grantBatch.replaceChildren(el('span',{},'已选 '+grantSelected.size+' 条授权记录'),
   button('批量删除记录',()=>{
    const names=[...grantSelected.values()];
    formDialog('批量删除授权记录',[
     el('p',{},'将删除 '+names.length+' 条授权记录：'+names.slice(0,5).join('、')+(names.length>5?' 等':'')+'。'),
     el('p',{class:'notice'},'已授权的会先解绑再删除记录，不影响已注册客户端。')],async()=>{
     let failed=0;
     for(const id of [...grantSelected.keys()]){
      try{await api('/oauth-mcp-grants/'+id,{method:'DELETE'});grantSelected.delete(id)}
      catch{failed++}
     }
     syncGrantBatch();await load();
     toast(failed?'已删除，'+failed+' 条失败':'已批量删除授权记录',failed?'warning':'success');
    },{saveLabel:'确认删除'});
   },'danger'),
   button('清空选择',()=>{grantSelected.clear();syncGrantBatch();run(()=>load())}));
  const onPage=pageRows.filter(row=>grantSelected.has(row.id)).length;
  if(view.input.value==='grants'){
   selectAll.input.checked=pageRows.length>0&&onPage===pageRows.length;
   selectAll.input.indeterminate=onPage>0&&onPage<pageRows.length;
  }
 }
 const selectAll=check('全选本页');
 let page=1,size=10,epoch=0,started=false,pageRows=[];
 // Selection survives paging and filtering until the batch action runs.
 const selected=new Map();
 const selection={has:id=>selected.has(id),delete:id=>{selected.delete(id);syncBatch()},
  toggle:(row,on)=>{on?selected.set(row.id,row.client_name):selected.delete(row.id);syncBatch()}};
 function syncBatch(){
  batch.hidden=!selected.size||view.input.value!=='clients';
  batch.replaceChildren(el('span',{},'已选 '+selected.size+' 个客户端'),
   button('批量禁用',()=>batchChange(false)),button('批量删除',()=>batchChange(true),'danger'),
   button('清空选择',()=>{selected.clear();syncBatch();run(()=>load())}));
  const onPage=pageRows.filter(row=>selected.has(row.id)).length;
  selectAll.input.checked=pageRows.length>0&&onPage===pageRows.length;
  selectAll.input.indeterminate=onPage>0&&onPage<pageRows.length;
 }
 function batchChange(remove){
  const action=remove?'删除':'禁用',names=[...selected.values()];
  formDialog('批量'+action+'客户端',[
   el('p',{},'将'+action+' '+names.length+' 个客户端：'+names.slice(0,5).join('、')+(names.length>5?' 等':'')+'。'),
   el('p',{class:'notice'},'其现有授权将立即撤销，重新启用也不会恢复。')],async()=>{
   let failed=0;
   for(const id of [...selected.keys()]){
    try{await api(path+'/'+id,remove?{method:'DELETE'}:{method:'PATCH',body:{disabled:true}});selected.delete(id)}
    catch{failed++}
   }
   syncBatch();await load();
   toast(failed?'已'+action+'，'+failed+' 个失败':'已批量'+action,failed?'warning':'success');
  },{saveLabel:'确认'+action});
 }
 selectAll.input.onchange=()=>{
  const target=view.input.value==='grants'?grantSelected:selected;
  for(const row of pageRows)selectAll.input.checked?target.set(row.id,row.client_name):target.delete(row.id);
  syncBatch();syncGrantBatch();run(()=>load());
 };
 const create=button('预注册客户端',()=>view.input.value==='pinned'?pinnedEditor(()=>load(1)):editor(()=>load(1)),'primary');
 const tip=el('small',{class:'muted'});
 const load=async(next=page,limit=size)=>{
  const grants=view.input.value==='grants',pinned=view.input.value==='pinned',id=++epoch;
  page=next;size=limit;
  status.node.hidden=!grants;
  kind.node.hidden=pinned;query.node.hidden=pinned;user.node.hidden=grants||pinned;
  selectAll.node.hidden=pinned;
  if(grants||pinned)batch.hidden=true;else syncBatch();
  if(!grants)grantBatch.hidden=true;else syncGrantBatch();
  create.hidden=grants||!original.mcp_oauth_enabled||(!pinned&&!original.mcp_oauth_preregistered_enabled);
  create.textContent=pinned?'预置文档':'预注册客户端';
  kind.input.querySelector('[value="cimd"]').hidden=!grants;
  if(!grants&&kind.input.value==='cimd')kind.input.value='';
  query.node.firstChild.textContent='客户端名、ID、用户名或令牌名';
  tip.textContent=grants?'授权记录包括 CIMD。解绑仅影响选中的令牌和客户端。':pinned?
   '按 client_id 精确预置客户端元数据文档，服务器无法访问客户端域名（如 ChatGPT）时使用。':
   'CIMD 通过公开文档识别，请在授权记录中查看。预注册需要先启用并保存设置。';
  if(pinned){
   const data=await api(pinnedPath,{signal});
   if(id!==epoch||signal.aborted)return;
   list.replaceChildren(...data.items.map(row=>pinnedCard(row,()=>load())));
   if(!data.items.length)list.append(el('p',{class:'oauth-empty'},'暂无预置文档'));
   foot.replaceChildren();
   return;
  }
  const params=new URLSearchParams({page,page_size:size,q:query.input.value.trim(),kind:kind.input.value});
  if(grants)params.set('status',status.input.value);else params.set('user',user.input.value);
  const data=await api((grants?'/oauth-mcp-grants':path)+'?'+params,{signal});
  if(id!==epoch||signal.aborted)return;
  if(!grants){
   updateOrigin(data);
   const current=user.input.value;
   user.input.replaceChildren(el('option',{value:''},'全部用户'),
    ...(data.users||[]).map(name=>el('option',{value:name},name)));
   user.input.value=(data.users||[]).includes(current)?current:'';
  }
  if(page>1&&data.total_pages<page)return load(Math.max(1,data.total_pages));
  pageRows=data.items;
  list.replaceChildren(...data.items.map(row=>grants?grantCard(row,()=>load(),grantSelection):clientCard(row,()=>load(),selection)));
  if(grants)syncGrantBatch();else syncBatch();
  if(!data.items.length)list.append(el('p',{class:'oauth-empty'},grants?'没有匹配的授权记录':'没有匹配的客户端'));
  renderPagination(foot,data,(p,n)=>run(()=>load(p,n)));
 };
 const reset=()=>run(()=>load(1));
 for(const item of [view,kind,status,user])item.input.onchange=reset;
 query.input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();reset()}};
 root.append(el('div',{class:'oauth-row'},el('h2',{},'客户端与授权'),create),tip,
  el('div',{class:'oauth-filters'},view.node,kind.node,status.node,user.node,query.node,button('查询',reset)),
  selectAll.node,batch,grantBatch,list,foot);
 return {node:root,activate(){if(!started){started=true;reset()}}};
}
