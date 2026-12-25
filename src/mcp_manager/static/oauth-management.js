import {api,button,date,dialog,el,field,formDialog,renderPagination,run,selectField,toast} from './core.js';

const path='/oauth-mcp-clients';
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

export function grantCard(item,reload){
 const revoked=item.status==='revoked';
 const detail=(name,value)=>el('div',{},el('small',{class:'muted'},name),el('div',{},value||'—'));
 return el('article',{class:'oauth-record'},
  el('div',{class:'oauth-row'},el('strong',{},el('bdi',{},item.client_name)),
   el('span',{class:'badge blue'},kinds[item.kind]),
   revoked?el('span',{class:'badge bad'},reasons[item.reason]||'已撤销'):el('span',{class:'badge good'},'已授权'),
   revoked?null:button('解绑',()=>revokeBinding(item,reload),'danger')),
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

function clientCard(row,reload){
 function change(remove){
  const action=remove?'删除':row.disabled?'启用':'禁用';
  formDialog(action+'客户端',[el('p',{},action+'「'+row.client_name+'」？'),
   el('p',{class:'notice'},remove||!row.disabled?'将立即撤销 '+row.active_grants+' 项授权，重新启用也不会恢复。':'客户端可以重新发起授权。')
  ],async()=>{
   await api(path+'/'+row.id,remove?{method:'DELETE'}:{method:'PATCH',body:{disabled:!row.disabled}});
   await reload();toast('已'+action);
  },{saveLabel:'确认'+action});
 }
 return el('article',{class:'oauth-record'},
  el('div',{class:'oauth-row'},el('strong',{},el('bdi',{},row.client_name)),
   el('span',{class:'badge blue'},kinds[row.kind]),
   el('span',{class:'badge '+(row.disabled?'bad':'good')},row.disabled?'已禁用':'已启用'),
   el('span',{class:'muted'},row.active_grants+' 项授权')),
  copyValue('Client ID',row.client_id),
  el('div',{class:'oauth-row'},el('span',{class:'muted'},'最近使用 '+date(row.last_used_at)),
   row.kind==='preregistered'?button('编辑',()=>editor(reload,row)):null,
   button(row.disabled?'启用':'禁用',()=>change(false)),button('删除',()=>change(true),'danger')),
  el('details',{},el('summary',{},'回调与认证配置'),
   el('p',{},'创建于 '+date(row.created_at)+' · '+row.token_endpoint_auth_method+' · '+row.scope),
   el('pre',{},row.redirect_uris.join('\n'))));
}

export function management(original,signal,updateOrigin){
 const root=el('section',{class:'card stack oauth-management'});
 const view=selectField('管理内容','clients',[['clients','已注册客户端'],['grants','授权记录']]);
 const query=field('搜索客户端','','search');
 const kind=selectField('接入方式','',[['','全部方式'],...Object.entries(kinds)]);
 const status=selectField('授权状态','active',[['active','已授权'],['revoked','已撤销'],['','全部状态']]);
 const list=el('div',{class:'stack','aria-live':'polite'}),foot=el('div',{class:'pagination'});
 let page=1,size=10,epoch=0,started=false;
 const create=button('预注册客户端',()=>editor(()=>load(1)),'primary');
 const tip=el('small',{class:'muted'});
 const load=async(next=page,limit=size)=>{
  const grants=view.input.value==='grants',id=++epoch;
  page=next;size=limit;
  status.node.hidden=!grants;
  create.hidden=grants||!original.mcp_oauth_enabled||!original.mcp_oauth_preregistered_enabled;
  kind.input.querySelector('[value="cimd"]').hidden=!grants;
  if(!grants&&kind.input.value==='cimd')kind.input.value='';
  query.node.firstChild.textContent=grants?'客户端、用户名或令牌名':'客户端名称或 ID';
  tip.textContent=grants?'授权记录包括 CIMD。解绑仅影响选中的令牌和客户端。':
   'CIMD 通过公开文档识别，请在授权记录中查看。预注册需要先启用并保存设置。';
  const params=new URLSearchParams({page,page_size:size,q:query.input.value.trim(),kind:kind.input.value});
  if(grants)params.set('status',status.input.value);
  const data=await api((grants?'/oauth-mcp-grants':path)+'?'+params,{signal});
  if(id!==epoch||signal.aborted)return;
  if(!grants)updateOrigin(data);
  if(page>1&&data.total_pages<page)return load(Math.max(1,data.total_pages));
  list.replaceChildren(...data.items.map(row=>(grants?grantCard:clientCard)(row,()=>load())));
  if(!data.items.length)list.append(el('p',{class:'oauth-empty'},grants?'没有匹配的授权记录':'没有匹配的客户端'));
  renderPagination(foot,data,(p,n)=>run(()=>load(p,n)));
 };
 const reset=()=>run(()=>load(1));
 for(const item of [view,kind,status])item.input.onchange=reset;
 query.input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();reset()}};
 root.append(el('div',{class:'oauth-row'},el('h2',{},'客户端与授权'),create),tip,
  el('div',{class:'oauth-filters'},view.node,kind.node,status.node,query.node,button('查询',reset)),list,foot);
 return {node:root,activate(){if(!started){started=true;reset()}}};
}
