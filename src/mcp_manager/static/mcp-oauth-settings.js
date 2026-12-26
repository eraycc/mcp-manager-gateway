import {check,el,field,icon} from './core.js';
import {copyValue,management} from './oauth-management.js';

const methods=[
 ['cimd','CIMD 元数据文档','自动识别 HTTPS 客户端文档，适合 ChatGPT。'],
 ['dcr','DCR 开放注册','允许客户端自行注册，可限制回调主机。'],
 ['preregistered','预注册客户端','由管理员登记回调地址和认证方式。']
];

export function oauthSettings(original,fields,_anonymous,signal){
 const panel=el('div',{class:'stack oauth-panel'});
 const toggle=(key,label)=>{
  const control=check(label,original[key]);fields[key]=[control.input,'check'];return control;
 };
 const enabled=toggle('mcp_oauth_enabled','启用 MCP OAuth 认证');
 const message=el('p',{class:'notice'},
  'OAuth 客户端连接独立的 /oauth/mcp 地址，与 /mcp 的令牌/匿名访问互不影响，可同时开启。关闭总开关会撤销全部授权。关闭单个接入方式只限制新授权，现有授权可在下方单独解绑。');
 const header=el('section',{class:'card stack'},
  el('div',{class:'oauth-row'},el('h2',{},icon('key'),' MCP OAuth 认证'),
   el('span',{class:'badge '+(original.mcp_oauth_enabled?'good':'')},original.mcp_oauth_enabled?'运行中':'未启用'),enabled.node),
  message,el('div',{class:'oauth-methods'},methods.map(([key,label,help])=>
   el('div',{class:'oauth-method'},toggle('mcp_oauth_'+key+'_enabled',label).node,el('small',{class:'muted'},help)))));
 const policies=el('section',{class:'card stack'},el('h2',{},'有效期与注册限制'));
 for(const [kind,title,minimum] of [['access','访问令牌',60],['refresh','刷新令牌',3600]]){
  const key='mcp_oauth_'+kind+'_token_ttl_seconds',control=field(title+'有效期（秒，0 为永不过期）',original[key],'number');
  const hint=el('small',{class:'muted'});
  Object.assign(control.input,{min:0,required:true});
  control.input.oninput=()=>{
   const seconds=Number(control.input.value);
   hint.textContent=seconds===0?'永不过期，直到手动解绑或禁用':
    (seconds%86400===0?seconds/86400+' 天':seconds%3600===0?seconds/3600+' 小时':Math.round(seconds/60)+' 分钟')+
    ' · 无上限，非 0 时至少 '+minimum+' 秒';
  };
  control.input.oninput();control.node.append(hint);
  fields[key]=[control.input,'number'];policies.append(control.node);
 }
 const strict=toggle('mcp_oauth_require_offline_access','严格离线访问（offline_access）');
 policies.append(el('div',{class:'oauth-method'},strict.node,
  el('small',{class:'muted'},'开启后仅当客户端申请 offline_access 时才发刷新令牌；关闭时兼容模式，始终发。ChatGPT 只申请 mcp，开启后其连接会在访问令牌过期后中断。')));
 const hosts='mcp_oauth_dcr_allowed_redirect_hosts';
 const allowed=field('DCR 回调主机白名单',original[hosts].join('\n'),'textarea','每行一个小写主机名，不填协议或路径。留空允许所有合法回调。');
 allowed.input.placeholder='client.example.com';fields[hosts]=[allowed.input,'hosts'];policies.append(allowed.node);
 const urls=el('section',{class:'card stack'},el('h2',{},'连接与发现'));
 const admin=management(original,signal,({origin,ready})=>{
  urls.replaceChildren(el('h2',{},'连接与发现'));
  if(!ready){
   urls.append(el('p',{class:'notice'},'请在部署环境配置公网 HTTPS 的 PUBLIC_URL 后重新启动服务。'));
   return;
  }
  if(!origin.startsWith('https://'))urls.append(el('p',{class:'notice'},'本机开发模式仅供测试，请勿用于生产环境。'));
  urls.append(copyValue('OAuth MCP 地址',origin+'/oauth/mcp'),copyValue('Issuer',origin),
   copyValue('资源元数据',origin+'/.well-known/oauth-protected-resource/oauth/mcp'),
   copyValue('授权服务器',origin+'/.well-known/oauth-authorization-server'),
   el('small',{class:'muted'},'在 ChatGPT 中选择 OAuth 自动发现，基础范围填 mcp，关闭 OIDC。'));
 });
 urls.classList.add('oauth-urls');panel.append(header,policies,urls,admin.node);
 return {node:panel,activate:admin.activate};
}
