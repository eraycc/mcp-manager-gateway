import {allPages, api, button, date, el, icon, route} from './core.js';

export async function consent(main, create, signal, preferredToken) {
 const request_id=route().params.get('request_id');
 if(!request_id||window.top!==window.self)throw Error('请在独立窗口重新发起授权。');
 const [info,tokens]=await Promise.all([
  api('/oauth-consent?'+new URLSearchParams({request_id}),{signal}),
  allPages('/tokens',{view:'mine'},undefined,signal)
 ]);
 const select=el('select',{'aria-label':'绑定访问令牌'});
 for(const t of tokens){
  const expired=t.expires_at&&Date.parse(t.expires_at)<=Date.now();
  const state=t.disabled?'已禁用':expired?'已过期':'启用';
  const scope=t.scope_mode==='all'?'全部授权服务':t.mcp_ids.length+' 个服务';
  select.append(el('option',{value:t.id,disabled:expired||t.disabled},
   [t.name,scope,t.discovery_mode,t.expires_at?date(t.expires_at):'长期有效',state].join(' · ')));
 }
 const usable=t=>!t.disabled&&(!t.expires_at||Date.parse(t.expires_at)>Date.now());
 const selected=tokens.find(t=>usable(t)&&t.id===(preferredToken||info.selected))||tokens.find(usable);
 if(selected)select.value=selected.id;
 const decide=async decision=>{
  const result=await api('/oauth-consent',{method:'POST',body:{request_id,decision,api_token_id:select.value}});
  location.replace(result.redirect);
 };
 const approve=button('同意授权',()=>decide('approve'),'primary');
 approve.disabled=!selected;
 main.append(el('div',{class:'oauth-symbol'},icon('link')),el('h1',{},'授权访问 MCP'),el('p',{},'当前账户 ',el('strong',{},info.username)),
  el('p',{class:'oauth-who'},'客户端自报名称 ',el('bdi',{},info.client_name)),
  el('p',{},'客户端主机或标识 ',el('code',{},info.client_host)),
  el('p',{},'回调主机 ',el('strong',{},info.redirect_host)),
  info.loopback?el('p',{class:'notice'},'回调将打开本机应用。请确认这是你刚刚启动的客户端。'):el('p',{},'请核对主机名，陌生客户端请拒绝。'),
  el('p',{},'允许客户端发现并调用令牌范围内的工具。',info.scope.includes('offline_access')?'允许离线刷新。':''),
  el('p',{},'修改令牌权限将同步生效。可在访问令牌页随时解绑。'),
  selected?select:el('p',{class:'notice'},'暂无可用令牌，请先创建。'),
  el('div',{class:'oauth-row'},button('创建访问令牌',create),button('拒绝',()=>decide('deny')),approve));
}
