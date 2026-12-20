import{api,button,dialog,el,empty,loading,renderFullJson}from './core.js';

export const CAPABILITY_PAGE_SIZE=50;
export const capabilityKinds=[
 ['tools','工具'],['resources','资源'],['prompts','提示词'],['templates','资源模板'],['skills','技能']
];

export function capabilityListUrl(resource,{kind='tools',q='',cursor=null,limit=CAPABILITY_PAGE_SIZE}={}){
 const params=new URLSearchParams({kind,q,limit:String(Math.min(CAPABILITY_PAGE_SIZE,Math.max(1,limit)))});
 if(cursor)params.set('cursor',cursor);
 return resource+'?'+params;
}

export function capabilityDetailUrl(resource,kind,item){
 const name=typeof item==='string'?item:['resources','skills'].includes(kind)?item.uri:kind==='templates'?item.uriTemplate:item.name;
 return resource+'/'+encodeURIComponent(kind)+'/'+encodeURIComponent(name);
}

function toolAnnotationHeading(item){
 const value=item.annotations;
 const annotations=value&&typeof value==='object'&&!Array.isArray(value)?value:{};
 const title=typeof annotations.title==='string'?annotations.title.trim():'';
 const badges=[
  ['readOnlyHint','只读','good'],['destructiveHint','破坏性','bad'],
  ['idempotentHint','幂等','blue'],['openWorldHint','开放世界','orange']
 ].filter(([key])=>annotations[key]===true).map(([,label,color])=>
  el('span',{class:'badge '+color,title:'上游声明，非网关保证'},label));
 return{subtitle:title?el('span',{class:'muted capability-subtitle'},title):null,
  badges:badges.length?el('div',{class:'capability-annotations'},...badges):null};
}

export function capabilityBrowser({resource,signal,title='能力目录',initialKind='tools',onTool,actions=[],refreshAction}){
 const owned=new AbortController();
 if(signal){
  if(signal.aborted)owned.abort();
  else signal.addEventListener('abort',()=>owned.abort(),{once:true});
 }
 let kind=initialKind,q='',epoch=0,current=null,cursors=[null],page=0,data={items:[],total:0,next_cursor:null};
 const tabs=el('div',{class:'tabs capability-tabs',role:'tablist','aria-label':'能力类型'});
 const search=el('input',{type:'search',placeholder:'搜索当前能力…','aria-label':'搜索当前能力'});
 const form=el('form',{class:'toolbar capability-toolbar'},search,el('button',{type:'submit'},'搜索'));
 const body=el('div',{class:'capability-list','aria-live':'polite'});
 const foot=el('div',{class:'pagination capability-pagination'});
 if(refreshAction)actions=[button('刷新发现缓存',async()=>{try{await refreshAction()}catch(error){body.replaceChildren(el('div',{class:'error',role:'alert'},error.message));foot.replaceChildren();throw error}page=0;cursors=[null];await load()}),...actions];
 const shell=el('div',{class:'stack capability-browser',role:'region'},actions.length?el('div',{class:'actions capability-actions'},...actions):null,tabs,form,body,foot);
 const popup=dialog(title,shell);
 popup.addEventListener('close',()=>owned.abort(),{once:true});

 function nameOf(item){return item.name||item.uri||item.uriTemplate||'未命名能力'}
 function tabState(){
  const label=capabilityKinds.find(([value])=>value===kind)?.[1]||'能力';
  shell.setAttribute('aria-label',label+'列表');
  search.setAttribute('aria-label','搜索'+label);
  form.setAttribute('aria-label',label+'筛选');
  [...tabs.children].forEach(node=>{
   const selected=node.dataset.kind===kind;
   node.classList.toggle('active',selected);
   node.setAttribute('aria-selected',String(selected));
   node.tabIndex=selected?0:-1;
  });
 }
 async function showDefinition(item,card,control){
  const shown=card.querySelector('.capability-definition[data-loaded="true"]');
  if(shown){shown.remove();control.querySelector('.button-label').textContent='查看完整定义';control.setAttribute('aria-expanded','false');return}
  const request=++epoch;
  current?.abort();current=new AbortController();
  const relay=()=>current.abort();
  owned.signal.addEventListener('abort',relay,{once:true});
  control.disabled=true;control.setAttribute('aria-busy','true');
  let area=card.querySelector('.capability-definition');
  if(!area){area=el('div',{class:'capability-definition'});card.append(area)}
  area.replaceChildren(loading('正在获取完整定义…'));
  try{
   const value=await api(capabilityDetailUrl(resource,kind,item),{signal:current.signal});
   if(request!==epoch||owned.signal.aborted||!card.isConnected)return;
   const output=el('pre');area.replaceChildren(output);await renderFullJson(output,value,{signal:current.signal});
   if(request!==epoch||owned.signal.aborted)return;
   area.dataset.loaded='true';
   control.querySelector('.button-label').textContent='收起定义';control.setAttribute('aria-expanded','true');
   if(kind==='tools'&&onTool)card.querySelector('[data-test-tool]')?.removeAttribute('disabled');
  }catch(error){
   if(error.name!=='AbortError'&&request===epoch)area.replaceChildren(el('div',{class:'error',role:'alert'},error.message));
  }finally{
   owned.signal.removeEventListener('abort',relay);
   if(request===epoch){control.disabled=false;control.removeAttribute('aria-busy')}
  }
 }
 async function preview(item,card){
  const target=card.querySelector('.skill-preview');
  if(target.hasChildNodes()){target.replaceChildren();return}
  target.replaceChildren(loading('正在从服务读取并校验…'));
  const marker=target.firstChild;
  try{
   const result=await api(resource.replace(/\/capabilities$/,'/skill-preview'),{
    method:'POST',body:{uri:item.uri},signal:owned.signal
   });
   if(!target.isConnected||target.firstChild!==marker||owned.signal.aborted)return;
   target.replaceChildren(el('div',{class:'muted'},result.truncated?'已校验，预览已截断':'已校验，仅供阅读'),
    el('pre',{},result.text));
  }catch(error){
   if(error.name!=='AbortError'&&target.firstChild===marker)target.replaceChildren(el('div',{class:'error',role:'alert'},error.message));
  }
 }
 function render(){
  const skillTab=tabs.querySelector('[data-kind="skills"]');
  const off=data.publish_skills===false;
  skillTab.querySelector('.button-label').textContent=off?'技能 · 已停用':'技能';
  skillTab.title=off?'已停用向 Agent 发布技能，仍可查看目录和预览。':'';
  body.replaceChildren();
  if(kind==='skills'){
   if(off)body.append(el('p',{class:'notice'},'技能发布已停用。Agent 无法通过网关发现或读取技能，仍可在此查看目录和预览。'));
   const hint={unsupported:'服务未声明 Skills 扩展。',unknown:'尚无技能发现记录，请刷新能力目录。',error:'技能采集失败，请检查服务后刷新。'}[data.skill_status];
   if(hint)body.append(el('p',{class:'notice'},hint));
  }
  if(data.cache_error)body.append(el('div',{class:'error',role:'alert'},data.cache_error));
  if(data.refresh_required)body.append(el('p',{class:'notice capability-cache-hint'},'检测到旧版发现缓存，请点击“刷新发现缓存”更新能力目录。'));
  for(const item of data.items.slice(0,CAPABILITY_PAGE_SIZE)){
   const card=el('article',{class:'card capability-card'});
   const detailButton=button('查看完整定义',()=>showDefinition(item,card,detailButton));
   detailButton.setAttribute('aria-expanded','false');
   const annotations=kind==='tools'?toolAnnotationHeading(item):{};
   card.append(
    el('div',{class:'capability-heading'},
     el('div',{class:'capability-identity'},el('strong',{class:'capability-name'},nameOf(item)),annotations.subtitle),
     annotations.badges),
    el('p',{class:'muted'},item.description||item.mimeType||'暂无描述'),
    kind==='skills'?el('div',{class:'muted capability-name'},item.uri+' · '+(item.dynamic?'动态内容，无法校验':item.file_count+' 个文件')):null,
    el('div',{class:'actions'},detailButton,
     kind==='skills'&&!item.dynamic&&resource.startsWith('/mcps/')?
      button('读取 SKILL.md（可能启动服务）',()=>preview(item,card)):null,
     kind==='tools'&&onTool?button('调用测试',async()=>{
      const definition=await api(capabilityDetailUrl(resource,kind,item),{signal:owned.signal});
      onTool(definition);
     }):null)
   );
   if(kind==='skills')card.append(el('div',{class:'skill-preview','aria-live':'polite'}));
   body.append(card);
  }
  if(!data.items.length)body.append(empty(q?'没有匹配能力。':'当前没有可展示的能力。'));
  foot.replaceChildren();
  const previous=button('上一页',()=>{if(page){page--;load()}});
  const next=button('下一页',()=>{if(data.next_cursor){page++;cursors[page]=data.next_cursor;load()}});
  previous.disabled=page===0;next.disabled=!data.next_cursor;
  foot.append(el('span',{class:'total'},'共 '+data.total+' 项 · 第 '+(page+1)+' 页'),previous,next);
 }
 async function load(){
  const request=++epoch;
  current?.abort();current=new AbortController();
  const relay=()=>current.abort();
  owned.signal.addEventListener('abort',relay,{once:true});
  body.setAttribute('aria-busy','true');
  body.replaceChildren(loading('正在加载能力摘要…'));foot.replaceChildren();
  try{
   const result=await api(capabilityListUrl(resource,{kind,q,cursor:cursors[page]}),{signal:current.signal});
   if(request!==epoch||owned.signal.aborted||!popup.isConnected)return;
   data=result;render();
  }catch(error){
   if(error.name!=='AbortError'&&request===epoch)body.replaceChildren(el('div',{class:'empty'},el('p',{class:'error'},error.message),button('重试',load)));
  }finally{
   owned.signal.removeEventListener('abort',relay);
   if(request===epoch)body.removeAttribute('aria-busy');
  }
 }
 for(const [value,label]of capabilityKinds){
  const tab=button(label,()=>{if(kind===value)return;kind=value;page=0;cursors=[null];tabState();load()});
  tab.dataset.kind=value;tab.setAttribute('role','tab');tabs.append(tab);
 }
 tabState();
 form.addEventListener('submit',event=>{event.preventDefault();q=search.value.trim();page=0;cursors=[null];load()});
 load();
 return popup;
}
