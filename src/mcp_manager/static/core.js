export const $=(s,root=document)=>root.querySelector(s);
export function el(tag,attrs={},...children){const n=document.createElement(tag);for(const[k,v]of Object.entries(attrs)){if(k.startsWith('on'))n.addEventListener(k.slice(2),v);else if(k==='class')n.className=v;else if(k==='text')n.textContent=v;else if(k==='checked'||k==='disabled'||k==='hidden')n[k]=!!v;else if(v!=null)n.setAttribute(k,v)}for(const c of children.flat(Infinity)){if(c!=null)n.append(c instanceof Node?c:document.createTextNode(String(c)))}return n}
export function icon(name='grid'){const paths={grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',server:'M4 3h16v7H4z M4 14h16v7H4z M7 6h.01 M7 17h.01',key:'M14 5a5 5 0 1 1-3 9l-7 7H1v-4l7-7a5 5 0 0 1 6-5z',logs:'M5 3h14v18H5z M8 7h8 M8 11h8 M8 15h5',audit:'M10 21H5V3h9l5 5v2 M14 3v5h5 M8 8h3 M8 12h2 M22 17a5 5 0 1 1-10 0 5 5 0 0 1 10 0 M17 14v3l2 1',approval:'M12 3l8 4v5c0 5-3.4 8-8 10-4.6-2-8-5-8-10V7z M9 12l2 2 4-5',users:'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M20 21v-2a4 4 0 0 0-3-4 M16 3a4 4 0 0 1 0 8',settings:'M4 21v-7 M4 10V3 M12 21v-9 M12 8V3 M20 21v-5 M20 12V3 M1 14h6 M9 8h6 M17 16h6',sun:'M12 4V2 M12 22v-2 M4 12H2 M22 12h-2 M6.3 6.3 4.9 4.9 M19.1 19.1l-1.4-1.4 M6.3 17.7l-1.4 1.4 M19.1 4.9l-1.4 1.4 M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8',monitor:'M3 4h18v13H3z M8 21h8 M12 17v4',globe:'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20 M2 12h20 M12 2c3 3 3 17 0 20 M12 2c-3 3-3 17 0 20',logout:'M10 17l5-5-5-5 M15 12H3 M21 19V5a2 2 0 0 0-2-2h-6',user:'M20 21v-2a7 7 0 0 0-14 0v2 M13 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8',doubleLeft:'M11 6l-6 6 6 6 M19 6l-6 6 6 6',doubleRight:'M5 6l6 6-6 6 M13 6l6 6-6 6',menu:'M3 6h18 M3 12h18 M3 18h18',moon:'M20 14a8 8 0 0 1-10-10 9 9 0 1 0 10 10',link:'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2'};
const n=document.createElementNS('http://www.w3.org/2000/svg','svg');n.setAttribute('viewBox','0 0 24 24');n.setAttribute('class','icon');n.setAttribute('aria-hidden','true');const p=document.createElementNS(n.namespaceURI,'path');p.setAttribute('d',paths[name]||paths.grid);n.append(p);return n}
export const pretty=x=>JSON.stringify(x,null,2);
export const oauthHint='请在 MCP 服务的“更多”或个人资料内点击“OAuth 授权”，完成 MCP 认证。';
export function errorText(data){const code=data?.code??data?.error?.code,d=data?.detail??data?.error?.message??data?.error??data;const message=code==='auth_required'?((typeof d==='string'&&d?d+'。':'')+oauthHint):typeof d==='string'?d:Array.isArray(d)?d.map(x=>(x.loc?.join('.')||'')+' '+(x.msg||pretty(x))).join('\n'):pretty(d)||'请求失败';return code?'['+code+'] '+message:message}
export function cacheInfo(data){const status=data.cache_status||(data.cache_error?'error':data.cache_at?'ready':'empty'),labels={empty:'从未刷新',refreshing:'正在刷新',ready:'已刷新',auth_required:'待授权',error:'刷新失败',disabled:'已禁用'};return el('div',{},el('span',{},data.cache_stale?'已保留上次成功目录':labels[status]||status),data.cache_at?el('span',{class:'subtext'},'缓存时间：'+date(data.cache_at)):null,status==='auth_required'?el('span',{class:'subtext'},oauthHint):data.cache_error?el('span',{class:'subtext danger'},errorText({detail:data.cache_error,code:data.cache_error_code})):null,data.last_refresh_error?el('span',{class:'subtext danger'},'最近刷新警告：'+errorText({detail:data.last_refresh_error,code:data.last_refresh_error_code})):null,data.last_refresh_failure_at?el('span',{class:'subtext'},'刷新失败时间：'+date(data.last_refresh_failure_at)):!data.cache_at&&data.cache_attempt_at?el('span',{class:'subtext'},'最近尝试：'+date(data.cache_attempt_at)):null)}
export async function api(path,{method='GET',body,signal}={}){const csrf=document.cookie.split('; ').find(x=>x.startsWith('mcp_csrf='))?.split('=').slice(1).join('=');const res=await fetch('/api/v1'+path,{method,credentials:'include',signal,headers:{...(body!==undefined?{'Content-Type':'application/json'}:{}),...(method!=='GET'&&csrf?{'X-CSRF-Token':decodeURIComponent(csrf)}:{})},body:body===undefined?undefined:JSON.stringify(body)});const text=await res.text();let data;try{data=text?JSON.parse(text):null}catch{data={detail:text.slice(0,1000)}}if(!res.ok){const e=new Error(errorText(data));e.status=res.status;e.code=data?.code??data?.error?.code;e.details=data;if(res.status===401){e.handled=true;document.dispatchEvent(new CustomEvent('session-expired'))}else if(res.status===403){e.handled=true;toast('权限不足：'+e.message,'warning')}throw e}return data}
export const button=(text,action,kind='')=>{const control=el('button',{type:'button',class:kind},el('span',{class:'button-label'},text));control.addEventListener('click',async()=>{if(control.dataset.pending==='true')return;control.dataset.pending='true';control.disabled=true;control.classList.add('is-busy');control.setAttribute('aria-busy','true');try{return await run(action)}finally{control.dataset.pending='false';control.disabled=false;control.classList.remove('is-busy');control.removeAttribute('aria-busy')}});return control};
export function toast(text,status='info'){
 const n=$('#toast');if(!n)return;
 const kind=status===false||['false','fail','error'].includes(status)?'fail':status===true?'success':['info','success','warning'].includes(status)?status:'info';
 n.textContent=text;n.dataset.status=kind;n.setAttribute('role',kind==='fail'?'alert':'status');n.setAttribute('popover','manual');
 n.classList.add('show');if(n.showPopover){if(n.matches(':popover-open'))n.hidePopover();n.showPopover()}
 clearTimeout(toast.timer);toast.timer=setTimeout(()=>{n.classList.remove('show');if(n.matches(':popover-open'))n.hidePopover()},4500)
}
export async function run(fn){try{return await fn()}catch(e){if(e.name!=='AbortError'&&!e.handled)toast(e.message||String(e),'fail')}}
export function field(label,value='',type='text',hint=''){const input=el(type==='textarea'?'textarea':'input',type==='textarea'?{}:{type});input.value=value??'';return{input,node:el('label',{},el('span',{class:'field-label'},label),input,hint?el('small',{},hint):null)}}
export function selectField(label,value,options){const input=el('select',{'aria-label':label},...options.map(o=>el('option',{value:Array.isArray(o)?o[0]:o},Array.isArray(o)?o[1]:o)));input.value=value;return{input,node:el('label',{},el('span',{class:'field-label'},label),input)}}
export function check(label,value=false){const input=el('input',{type:'checkbox',checked:value});return{input,node:el('label',{class:'check'},input,label)}}
export function jsonField(label,value,hint=''){const f=field(label,pretty(value),'textarea',hint);f.input.className='json';f.value=()=>{try{return JSON.parse(f.input.value)}catch(e){f.input.focus();throw new Error(label+'：JSON 格式不正确，'+e.message)}};return f}
export function dialog(title,content){const previous=document.activeElement;const d=el('dialog',{'aria-label':title});d.append(el('div',{class:'dialog-head'},el('h2',{},title),button('关闭',()=>d.close())),el('div',{class:'dialog-body'},content));document.body.append(d);d.addEventListener('close',()=>{d.remove();previous?.focus()},{once:true});d.showModal();return d}
export function formDialog(title,fields,onSave,{saveLabel='保存',before=[]}={}){const form=el('form',{class:'stack'},...before,...fields);const err=el('div',{class:'error',hidden:true,role:'alert'});const submit=el('button',{type:'submit',class:'primary'},saveLabel);form.append(err,el('div',{class:'actions dialog-foot'},submit));const d=dialog(title,form);form.addEventListener('submit',async e=>{e.preventDefault();submit.disabled=true;err.hidden=true;try{await onSave();d.close()}catch(x){err.textContent=x.message;err.hidden=false}finally{submit.disabled=false}});return d}
export function detail(title,data){dialog(title,el('pre',{},pretty(data)))}
export function download(name,data){const blob=new Blob([typeof data==='string'?data:pretty(data)],{type:'application/json;charset=utf-8'});const url=URL.createObjectURL(blob);const a=el('a',{href:url,download:name});document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000)}
export function directDownload(path,name=''){const a=el('a',{href:'/api/v1'+path,download:name});document.body.append(a);a.click();a.remove()}
export async function renderFullJson(node,value,{signal}={}){
 signal?.throwIfAborted();node.setAttribute('aria-busy','true');
 try{
  const text=typeof Worker==='undefined'?pretty(value):await new Promise((resolve,reject)=>{
   const worker=new Worker(new URL('./json-worker.js',import.meta.url)),cleanup=()=>{worker.terminate();signal?.removeEventListener('abort',cancel)},cancel=()=>{cleanup();reject(new DOMException('Aborted','AbortError'))};
   worker.onmessage=event=>{cleanup();resolve(event.data)};
   worker.onerror=event=>{cleanup();reject(new Error(event.message||'JSON 格式化失败'))};
   signal?.addEventListener('abort',cancel,{once:true});
   worker.postMessage(value);
  });
  node.replaceChildren();
  for(let offset=0;offset<text.length;offset+=32768){
   signal?.throwIfAborted();node.append(document.createTextNode(text.slice(offset,offset+32768)));
   if(offset+32768<text.length)await abortableDelay(0,signal);
  }
 }finally{node.removeAttribute('aria-busy')}
}
export function previewJson(value,maxBytes=65536){const seen=new WeakSet(),limit=Math.max(256,Math.floor(maxBytes/4));let cut=false;const walk=(item,budget)=>{if(budget.left<=0){cut=true;return '…'}if(typeof item==='string'){const text=item.slice(0,Math.max(0,budget.left));budget.left-=text.length;if(text.length<item.length)cut=true;return text+(text.length<item.length?'…':'')}if(item===null||typeof item!=='object'){budget.left-=16;return item}if(seen.has(item))return '[Circular]';seen.add(item);const output=Array.isArray(item)?[]:{};for(const [key,child]of Object.entries(item)){budget.left-=key.length+8;if(budget.left<=0){cut=true;if(!Array.isArray(output))output._truncated=true;break}output[key]=walk(child,budget)}return output},text=pretty(walk(value,{left:limit}));const encoded=new TextEncoder().encode(text);if(encoded.length<=maxBytes)return{text,truncated:cut};return{text:new TextDecoder().decode(encoded.slice(0,maxBytes-3))+'…',truncated:true}}
export const badge=(text)=>el('span',{class:'badge '+(['success','running','ready','active','eager','enabled'].includes(text)?'good':['failed','error','disabled','stopped'].includes(text)?'bad':'blue')},text??'—');
export const date=x=>x?new Date(x).toLocaleString('zh-CN'):'—';
export function route(){const [name='dashboard',query='']=location.hash.replace(/^#\/?/,'').split('?');return{name:name||'dashboard',params:new URLSearchParams(query)}}
export function navigate(name,params={}){const p=params instanceof URLSearchParams?params:new URLSearchParams(params);location.hash='/'+name+(p.size?'?'+p:'')}
export function title(name,description,actions=[]){return el('div',{class:'page-heading'},el('div',{},el('h1',{},name),el('p',{},description)),el('div',{class:'actions'},actions))}
export function loading(label='正在加载…'){return el('div',{class:'loading-state',role:'status','aria-live':'polite','aria-busy':'true'},el('div',{class:'spinner','aria-hidden':'true'}),el('span',{},label),el('div',{class:'skeleton-lines','aria-hidden':'true'},el('i'),el('i'),el('i')))}
export function empty(text='暂无数据'){return el('div',{class:'empty'},text)}
export async function allPages(path,filters={},progress=()=>{},signal){let page=1,items=[];while(true){const q=new URLSearchParams({...filters,page,page_size:100});const d=await api(path+'?'+q,{signal});items.push(...(d.items||[]));progress(items.length,d.total);if(!d.items?.length||page>=(d.total_pages||Math.ceil(d.total/100)||1))return items;page++;if(page>10000)throw new Error('结果超过安全加载上限，请缩小筛选范围')}}
export const terminalJobStatus=status=>['completed','completed_with_errors','interrupted','complete','failed','cancelled','done','success'].includes(status);
export function jobProgressModel(status={}){const total=Math.max(0,Number(status.total)||0),completed=Math.min(total,Math.max(0,Number(status.completed)||0));return{total,completed,succeeded:Math.max(0,Number(status.succeeded)||0),failed:Math.max(0,Number(status.failed)||0),cancelled:Math.max(0,Number(status.cancelled)||0),percent:total?Math.round(completed/total*100):0,status:status.status||'queued',terminal:terminalJobStatus(status.status),error:status.error||''}}
export function renderJobProgress(status={}){const value=jobProgressModel(status),root=el('section',{class:'job-progress','aria-live':'polite','aria-busy':String(!value.terminal)});root.append(el('div',{class:'job-progress-head'},el('strong',{},value.terminal?'任务已结束':'任务处理中'),badge(value.status)),el('progress',{max:Math.max(1,value.total),value:value.completed,'aria-label':'任务进度'}),el('div',{class:'job-counts'},el('span',{},'已完成 '+value.completed+' / '+value.total),el('span',{},'成功 '+value.succeeded),el('span',{},'失败 '+value.failed),el('span',{},'取消 '+value.cancelled)));if(value.error)root.append(el('div',{class:'error',role:'alert'},value.error));return root}
export function abortableDelay(milliseconds,signal){return new Promise((resolve,reject)=>{if(signal?.aborted){reject(new DOMException('Aborted','AbortError'));return}const done=()=>{signal?.removeEventListener('abort',cancel);resolve()},cancel=()=>{clearTimeout(id);signal?.removeEventListener('abort',cancel);reject(new DOMException('Aborted','AbortError'))},id=setTimeout(done,milliseconds);signal?.addEventListener('abort',cancel,{once:true})})}
export async function watchJob(job,signal,onProgress=()=>{}){if(!job?.id)return job;let current=job;while(!terminalJobStatus(current.status)){await abortableDelay(1000,signal);current=await api('/jobs/'+job.id,{signal});onProgress(current)}return current}
export function jobResultBrowser(jobId,signal){
 let cursor=null,next=null,history=[],epoch=0;
 const body=el('div',{class:'job-results','aria-live':'polite'}),foot=el('div',{class:'pagination'});
 const root=el('section',{class:'stack'},el('h3',{},'逐项结果'),body,foot);
 async function load(){
  const request=++epoch;body.replaceChildren(loading('正在加载结果摘要…'));foot.replaceChildren();
  try{
   const query=new URLSearchParams({limit:'50'});if(cursor)query.set('cursor',cursor);
   const page=await api('/jobs/'+jobId+'/results?'+query,{signal});
   if(request!==epoch||signal?.aborted)return;
   body.replaceChildren(...page.items.map(item=>{const ordinal=item.index,card=el('article',{class:'job-result-row'},el('div',{class:'job-result-summary'},el('strong',{},'#'+(ordinal+1)),badge(item.cancelled?'cancelled':item.outcome_unknown?'outcome_unknown':item.ok?'success':'failed'),el('span',{class:'muted'},item.error||item.item||'')));card.append(button('有限预览',async()=>{const value=await api('/jobs/'+jobId+'/results/'+ordinal,{signal});const preview=previewJson(value);dialog('任务结果 #'+(ordinal+1),el('div',{class:'stack'},preview.truncated?el('p',{class:'notice'},'预览已截断，请下载完整结果。'):null,el('pre',{},preview.text),button('下载完整结果',()=>directDownload('/jobs/'+jobId+'/results/'+ordinal+'/download','job-result.json'))))}),button('下载',()=>directDownload('/jobs/'+jobId+'/results/'+ordinal+'/download','job-result.json')));return card}));
   if(!page.items.length)body.append(empty('暂无逐项结果。'));
   next=page.next_cursor;
   const previous=button('上一页',()=>{if(history.length){cursor=history.pop();load()}}),forward=button('下一页',()=>{if(next){history.push(cursor);cursor=next;load()}});
   previous.disabled=!history.length;forward.disabled=!next;
   foot.append(el('span',{class:'total'},'共 '+page.total+' 项'),previous,forward);
  }catch(error){if(error.name!=='AbortError'&&request===epoch)body.replaceChildren(el('div',{class:'error',role:'alert'},error.message))}
 }
 load();return root
}
export async function jobDialog(job,options={}){
 if(!job?.id){detail('操作结果',job);return job}
 const abort=new AbortController(),actions=el('div',{class:'actions'});let status=renderJobProgress(job);
 const cancel=button(options.stopLabel||'取消后台任务',async()=>{await api('/jobs/'+job.id+'/cancel',{method:'POST'});toast('已请求取消任务','info')});actions.append(cancel);
 const hint=el('p',{class:'muted'},'关闭窗口仅停止状态观察，后台任务继续执行。');
 const content=el('div',{class:'stack'},hint,status,actions),d=dialog(options.title||'后台任务',content);
 d.addEventListener('close',()=>abort.abort(),{once:true});
 const update=current=>status.replaceWith(status=renderJobProgress(current));
 try{
  const result=await watchJob(job,abort.signal,update);
  update(result);hint.textContent='任务已结束，可按需查看分页结果。';
  const success=['completed','complete','done','success'].includes(result.status);
  actions.replaceChildren(...[el('span',{class:success?'muted':'error'},success?'已完成':'任务结束，请查看详情'),result.completed?button('查看逐项结果',()=>{if(!content.querySelector('.job-results'))content.insertBefore(jobResultBrowser(job.id,abort.signal),actions)}):null,button(options.completeLabel||'关闭',()=>d.close())].filter(node=>node!=null));
  if(success&&options.autoCloseOnSuccess)d.close();
  return result
 }catch(e){if(e.name!=='AbortError'){status.replaceWith(el('div',{class:'error',role:'alert'},e.message));actions.replaceChildren(button('关闭',()=>d.close()));toast(e.message,'fail')}return null}
}
let tableSelectionKey=null,tableSelected=new Set();
export function resetTableSelection(){tableSelectionKey=null;tableSelected=new Set()}
function selectedFor(path,params){
 const filters=new URLSearchParams([...params].filter(([key,value])=>!['page','page_size'].includes(key)&&value!==''));filters.sort();
 const key=route().name+':'+path+'?'+filters;
 if(key!==tableSelectionKey){resetTableSelection();tableSelectionKey=key}
 return tableSelected
}
export function capabilitySummary(data,{includeUnavailable=false}={}){
 if(data.cache_status!=='ready'&&!includeUnavailable)return null;
 return el('span',{class:'capability-summary'},...[
  ['工具',data.tool_count],['资源',data.resource_count],['提示词',data.prompt_count],['资源模板',data.template_count],['技能',data.skill_count]
 ].map(([label,count])=>{
  const off=label==='技能'&&data.publish_skills===false;
  return el('span',off?{class:'skill-off',title:'已停用向 Agent 发布技能，仍可查看目录和预览。'}:
    label==='资源'?{title:'资源总数包含技能，同一主文件只计一次。'}:{},label+' '+(count??'—')+(off?' · 已停用':''))
 }))
}
export const tablePageSizes = [10, 20, 50, 100];
export function renderPagination(foot, data, change, {label = '条'} = {}) {
 const page = data.page || 1, pageSize = data.page_size || 20;
 const pages = Math.max(1, data.total_pages || Math.ceil(data.total / pageSize));
 const setPage = value => change(Math.max(1, Math.min(pages, Math.trunc(value) || 1)), pageSize);
 const size = el('select', {'aria-label':'每页条数'}, ...tablePageSizes.map(value =>
  el('option', {value}, value + ' 条/页')));
 size.value = String(pageSize);
 size.onchange = () => change(1, Number(size.value));
 const previous = button('上一页', () => setPage(page - 1));
 const next = button('下一页', () => setPage(page + 1));
 previous.disabled = page <= 1;
 next.disabled = page >= pages;
 const jump = el('input', {type:'number', min:1, max:pages, value:page, 'aria-label':'跳转页码'});
 jump.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
   event.preventDefault();
   setPage(jump.valueAsNumber);
  }
 });
 foot.replaceChildren(el('span', {class:'total'}, '共 ' + data.total + ' ' + label),
  size, previous, el('span', {}, page + ' / ' + pages), next, jump, button('跳转', () => setPage(jump.valueAsNumber)));
}

export async function tablePage(main,{name,path,columns,filters=[],actions=[],rowActions,bulk,rowOrder,signal,pollInterval=10000,pollEnabled=()=>true,onData=()=>{},onPollError=()=>{},pruneSelection=false}){const r=route(),params=r.params;const selected=selectedFor(path,params);let data;const toolbar=el('form',{class:'toolbar'});const search=el('input',{type:'search',placeholder:'搜索名称、关键词…','aria-label':'搜索'});search.value=params.get('q')||'';toolbar.append(search);const filterInputs=[];for(const [key,label,options]of filters){const f=selectField(label,params.get(key)||'', [['','全部'+label],...options]);f.input.setAttribute('aria-label',label);toolbar.append(f.input);filterInputs.push([key,f.input])}toolbar.append(el('button',{type:'submit'},'搜索'),...actions);toolbar.addEventListener('submit',e=>{e.preventDefault();const p=new URLSearchParams(params);p.set('q',search.value);p.set('page','1');for(const[k,v]of filterInputs){if(v.value)p.set(k,v.value);else p.delete(k)};navigate(r.name,p)});
const selectedLabel=el('span',{class:'muted','aria-live':'polite'},'已选 '+selected.size+' 项'),bulkbar=el('div',{class:'toolbar'},selectedLabel),wrap=el('div',{class:'table-scroll',...(rowOrder?{tabindex:0,role:'region','aria-label':'横向滚动'}:{})}),foot=el('div',{class:'pagination'});
const update=()=>{selectedLabel.textContent='已选 '+selected.size+' 项';const box=wrap.querySelector('thead input');if(box){const count=(data?.items||[]).filter(x=>selected.has(x.id)).length;box.checked=!!data?.items?.length&&count===data.items.length;box.indeterminate=count>0&&count<data.items.length}};
if(bulk)bulkbar.append(
 button('选择全部筛选结果',async()=>{try{const items=await allPages(path,Object.fromEntries(params),(n,total)=>selectedLabel.textContent='正在选择 '+n+' / '+total,signal);signal?.throwIfAborted();items.forEach(x=>selected.add(x.id));draw()}finally{update()}}),
 button('清空选择',()=>{selected.clear();update();draw()}),
 ...bulk.map(([text,action,options={}])=>button(text,async()=>{if(!selected.size)throw new Error('请先选择记录');const result=await action([...selected]);if(result===false||options.reload===false)return;selected.clear();update();if(!signal?.aborted&&main.isConnected)await load()}))
);
main.append(el('section',{class:rowOrder?'card table-card service-table':'card table-card'},toolbar,bulk?bulkbar:null,wrap,foot));
const makeCell=(row,[label,render])=>el('td',rowOrder?{'data-column':label}:{},typeof render==='function'?render(row):row[render]??'—');
const makeRow=row=>{const cb=el('input',{type:'checkbox','aria-label':'选择 '+(row.name||row.username||row.id),checked:selected.has(row.id)});cb.addEventListener('change',()=>{cb.checked?selected.add(row.id):selected.delete(row.id);update()});return el('tr',{'data-row-id':row.id},bulk?el('td',{},cb):null,...columns.map(column=>makeCell(row,column)),rowActions?el('td',{},el('div',{class:'actions'},rowActions(row))):null)};
const go=(page,size)=>{const p=new URLSearchParams(params);p.set('page',String(page));if(size!==Number(params.get('page_size')||20))p.set('page_size',String(size));navigate(r.name,p)};
const drawPager=()=>renderPagination(foot,{...data,page:Number(params.get('page')||1),page_size:Number(params.get('page_size')||data.page_size||20)},go);
const draw=()=>{
 update();wrap.replaceChildren();foot.replaceChildren();
 if(!data.items?.length){
  wrap.append(empty(data.total>0?'当前页暂无记录，请返回有效页继续查看。':'没有匹配记录，调整筛选条件或创建第一条记录。'));
  foot.append(el('span',{class:'total'},'共 '+(data.total??0)+' 条'));
  if(data.total>0){
   const page=Number(params.get('page')||1),target=Math.max(1,Math.min(page,data.total_pages||Math.ceil(data.total/(data.page_size||20))));
   foot.append(button('返回第 '+target+' 页',()=>target===page?load():go(target,Number(params.get('page_size')||20))));
  }
  return;
 }
 const pageCheck=el('input',{type:'checkbox','aria-label':'选择当前页',checked:data.items.every(x=>selected.has(x.id))});
 pageCheck.addEventListener('change',()=>{data.items.forEach(x=>pageCheck.checked?selected.add(x.id):selected.delete(x.id));update();draw()});
 const table=el('table',{},el('thead',{},el('tr',{},bulk?el('th',{},pageCheck):null,
  ...columns.map(c=>el('th',{},c[0])),rowActions?el('th',{},'操作'):null)),
  el('tbody',{},data.items.map(makeRow)));
 wrap.append(table);update();drawPager();
};
const accept=next=>{if(pruneSelection&&Array.isArray(next.visible_ids)){const live=new Set(next.visible_ids);for(const id of selected)if(!live.has(id))selected.delete(id)}onData(next)};
let stopped=false,retryAfter=0,failures=0,loadingData=false,polling=false,pollFinished=Promise.resolve(),finishPoll=()=>{};const load=async(keepRows=false)=>{if(loadingData||signal?.aborted)return;loadingData=true;try{if(polling)await pollFinished;signal?.throwIfAborted();if(!keepRows){foot.replaceChildren();wrap.replaceChildren(loading())}data=await api(path+'?'+params,{signal});accept(data);onPollError(null);draw()}catch(e){if(e.name==='AbortError')return;if([401,403].includes(e.status)){resetTableSelection();stopped=true;throw e}wrap.replaceChildren(el('div',{class:'empty'},el('p',{class:'error'},e.message),button('重试',load)))}finally{loadingData=false}};rowOrder?.bind(wrap,()=>load(true));await load();
const silent=async()=>{if(stopped||loadingData||polling||!pollEnabled()||rowOrder?.busy||Date.now()<retryAfter||document.hidden||signal?.aborted||!main.isConnected)return;polling=true;pollFinished=new Promise(resolve=>{finishPoll=resolve});try{const next=await api(path+'?'+params,{signal});if(rowOrder?.busy)return;failures=0;retryAfter=0;delete main.dataset.refreshError;accept(next);onPollError(null);if(pretty(next)===pretty(data))return;const pagerChanged=next.total!==data?.total||next.total_pages!==data?.total_pages;const orderTotalChanged=next.order_total!==data?.order_total;const previous=new Map((data?.items||[]).map(x=>[String(x.id),x]));const tbody=wrap.querySelector('tbody');if(!tbody||!next.items?.length){data=next;draw();return}const nodes=new Map([...tbody.children].map(n=>[n.dataset.rowId,n]));let position=0;for(const fresh of next.items||[]){const id=String(fresh.id),before=previous.get(id),node=nodes.get(id);if(node){if(orderTotalChanged||pretty(before)!==pretty(fresh)){Object.assign(before,fresh);columns.forEach((column,i)=>{const cell=node.children[i+(bulk?1:0)],candidate=makeCell(before,column);if(!cell.isEqualNode(candidate))cell.replaceChildren(...candidate.childNodes)})}if(tbody.children[position]!==node)tbody.insertBefore(node,tbody.children[position]||null);position++;nodes.delete(id)}else{tbody.insertBefore(makeRow(fresh),tbody.children[position]||null);position++}}for(const node of nodes.values())node.remove();data={...next,items:(next.items||[]).map(x=>previous.get(String(x.id))||x)};if(pagerChanged)drawPager();update()}catch(e){if(e.name!=='AbortError'){main.dataset.refreshError=e.message;onPollError(e);if([401,403].includes(e.status)){resetTableSelection();stopped=true;clearInterval(timer);if(e.status===401)document.dispatchEvent(new CustomEvent('session-expired'))}else{retryAfter=Date.now()+Math.min(120000,10000*2**failures++)}}}finally{polling=false;finishPoll()}};
const timer=setInterval(silent,Math.max(1000,pollInterval));signal?.addEventListener('abort',()=>clearInterval(timer),{once:true});return load}

export function pagedList({items=[],key='list',label='记录',renderItem,searchText=x=>pretty(x),filters=[],pageSize=10,emptyText='暂无匹配记录'}){
 const params=route().params,read=k=>params.get(key+'_'+k),state={q:read('q')||'',page:Math.max(1,Number(read('page'))||1),size:[5,10,20,50].includes(Number(read('size')))?Number(read('size')):pageSize,filter:read('filter')||''};
 const root=el('div',{class:'paged-list','aria-label':label+'列表'}),search=el('input',{type:'search',placeholder:'搜索'+label+'…','aria-label':'搜索'+label});search.value=state.q;
 const filter=el('select',{'aria-label':label+'筛选'},el('option',{value:''},'全部'+label),...filters.map(([id,name])=>el('option',{value:id},name)));filter.value=state.filter;
 const body=el('div',{class:'list-items'}),foot=el('div',{class:'pagination'}),form=el('form',{class:'toolbar'},search,filters.length?filter:null,el('button',{type:'submit'},'搜索'));
 const persist=()=>{const r=route();for(const[k,v]of Object.entries(state))r.params.set(key+'_'+k,String(v));history.replaceState(null,'','#/'+r.name+'?'+r.params)};
 const draw=()=>{const query=state.q.toLocaleLowerCase(),predicate=filters.find(x=>x[0]===state.filter)?.[2],matching=items.filter(x=>(!query||String(searchText(x)).toLocaleLowerCase().includes(query))&&(!predicate||predicate(x))),pages=Math.max(1,Math.ceil(matching.length/state.size));state.page=Math.min(pages,Math.max(1,state.page));body.replaceChildren(...matching.slice((state.page-1)*state.size,state.page*state.size).map(renderItem));if(!matching.length)body.append(empty(emptyText));
 const size=el('select',{'aria-label':label+'每页条数'},...[5,10,20,50].map(n=>el('option',{value:n},n+' 条/页')));size.value=state.size;size.onchange=()=>{state.size=Number(size.value);state.page=1;persist();draw()};
 const prev=button('上一页',()=>{state.page--;persist();draw()}),next=button('下一页',()=>{state.page++;persist();draw()});prev.disabled=state.page<=1;next.disabled=state.page>=pages;const jump=el('input',{type:'number',min:1,max:pages,value:state.page,'aria-label':label+'跳转页码'});
 foot.replaceChildren(el('span',{class:'total','aria-live':'polite'},'共 '+matching.length+' 条'),size,prev,el('span',{},state.page+' / '+pages),next,jump,button('跳转',()=>{state.page=Math.min(pages,Math.max(1,Number(jump.value)||1));persist();draw()}));};
 form.onsubmit=e=>{e.preventDefault();state.q=search.value.trim();state.filter=filter.value;state.page=1;persist();draw()};filter.onchange=()=>form.requestSubmit();root.append(form,body,foot);draw();return root;
}
export function tabPanels(entries,{key='tab',label='选项卡',onChange=()=>{}}={}){
 const root=el('div'),tabs=el('div',{class:'tabs',role:'tablist','aria-label':label}),panels=el('div');let current=route().params.get(key)||entries[0][0];if(!entries.some(x=>x[0]===current))current=entries[0][0];
 const buttons=[];const activate=(id,focus=false)=>{current=id;entries.forEach(([k,,node],i)=>{node.hidden=k!==id;buttons[i].setAttribute('aria-selected',String(k===id));buttons[i].tabIndex=k===id?0:-1;buttons[i].classList.toggle('active',k===id);if(k===id&&focus)buttons[i].focus()});const r=route();r.params.set(key,id);history.replaceState(null,'','#/'+r.name+'?'+r.params);onChange(id)};
 entries.forEach(([id,name,node],i)=>{const b=button(name,()=>activate(id));b.id=key+'-tab-'+id;b.setAttribute('role','tab');b.setAttribute('aria-controls',key+'-panel-'+id);node.id=key+'-panel-'+id;node.setAttribute('role','tabpanel');node.setAttribute('aria-labelledby',b.id);b.onkeydown=e=>{let next;if(e.key==='ArrowRight')next=(i+1)%entries.length;if(e.key==='ArrowLeft')next=(i-1+entries.length)%entries.length;if(e.key==='Home')next=0;if(e.key==='End')next=entries.length-1;if(next!==undefined){e.preventDefault();activate(entries[next][0],true)}};buttons.push(b);tabs.append(b);panels.append(node)});root.append(tabs,panels);activate(current);return root;
}

/** Mouse-only horizontal dragging, with explicit opt-in for clickable content. */
export function enableTableDragging(){
 let drag=null,suppress=null;
 document.addEventListener('pointerdown',e=>{
  if(e.pointerType!=='mouse'||e.button!==0||e.target.closest('button:not([data-table-drag-start]),a,input,select,textarea,label,[contenteditable],[role="button"],[data-service-sort-handle]'))return;
  const node=e.target.closest('.table-scroll');if(!node||node.scrollWidth<=node.clientWidth)return;
  drag={node,id:e.pointerId,x:e.clientX,y:e.clientY,left:node.scrollLeft,active:false};suppress=null
 });
 document.addEventListener('pointermove',e=>{
  if(!drag||e.pointerId!==drag.id)return;
  const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
  if(!drag.active){if(Math.abs(dx)<6)return;if(Math.abs(dy)>Math.abs(dx)){drag=null;return}drag.active=true;drag.node.setPointerCapture(e.pointerId);drag.node.classList.add('dragging');getSelection()?.removeAllRanges()}
  e.preventDefault();drag.node.scrollLeft=drag.left-dx
 },{passive:false});
 const end=e=>{if(!drag||e.pointerId!==drag.id)return;const{node,id,active}=drag;drag=null;node.classList.remove('dragging');if(node.hasPointerCapture(id))node.releasePointerCapture(id);if(active){suppress=node;setTimeout(()=>suppress=null,0)}};
 document.addEventListener('pointerup',end);document.addEventListener('pointercancel',end);
 document.addEventListener('click',e=>{if(suppress&&suppress.contains(e.target)){e.preventDefault();e.stopImmediatePropagation();suppress=null}},true)
}
