import {button, el} from '../../../core/dom.js';
import {renderPagination} from '../../../core/pagination.js';
import {actions, check, chip, hint, input, stack} from './controls.js';

export function channelPicker(ctx, setting, title, rule=false) {
  const root=stack(), members=el('div',{class:'nt-members'}), counter=hint(''), note=hint('');
  const search=input('',{type:'search',placeholder:'搜索渠道名称、类型或 ID','aria-label':'搜索渠道'});
  const foot=el('div',{class:'pagination'});
  root.classList.add('nt-picker');
  root.setAttribute('role','group');
  root.setAttribute('aria-label',title);
  const enabled=ctx.rows.filter(row=>row.enabled);
  const selected=new Set(setting.all_channels ? enabled.map(row=>row.id) : setting.targets);
  const rows=ctx.rows.filter(row=>row.enabled || selected.has(row.id));
  const auto=rule?null:check('自动包含以后启用的渠道',setting.all_channels,on=>{
    choose(enabled.map(row=>row.id),on);
  });
  let page=1, size=10, slice=[];
  function sync(){
    setting.targets=setting.all_channels?[]:[...selected];
    if(auto)auto.querySelector('input').checked=setting.all_channels;
    const count=enabled.filter(row=>selected.has(row.id)).length;
    counter.textContent='已选 '+count+' / '+enabled.length+' 个已启用渠道';
    note.textContent=rule?(selected.size?'仅对选中的订阅渠道匹配此条件。':'未限定渠道，此条件适用于本事件的全部订阅渠道。'):
      setting.all_channels?'今后新增并启用的渠道也会接收通知。':
      count?'只发送给勾选的渠道，停用期间暂停接收。':'未选择已启用渠道，本事件暂时不会发送。';
  }
  function choose(ids,all=false){
    if(!rule)setting.all_channels=all;
    selected.clear();
    ids.forEach(id=>selected.add(id));
    sync();
    draw();
  }
  function draw(){
    const keyword=search.value.trim().toLowerCase();
    const filtered=rows.filter(row=>[row.name,ctx.types[row.type_id],row.id].join(' ').toLowerCase().includes(keyword));
    page=Math.max(1,Math.min(page,Math.ceil(filtered.length/size)));
    slice=filtered.slice((page-1)*size,page*size);
    members.replaceChildren();
    for(const row of slice){
      const name=row.name+' · '+ctx.types[row.type_id]+' · '+row.id.slice(0,6);
      const option=check(name,selected.has(row.id),on=>{
        if(!rule)setting.all_channels=false;
        if(on)selected.add(row.id);
        else selected.delete(row.id);
        sync();
      });
      if(!row.enabled)option.append(chip('suppressed','已停用'));
      else if(row.paused)option.append(chip('failed','已熔断'));
      members.append(option);
    }
    if(!slice.length)members.append(hint(keyword?'没有匹配的渠道':'暂无可选渠道，请先创建并启用渠道。'));
    renderPagination(foot,{page,page_size:size,total:filtered.length},(p,n)=>{page=p;size=n;draw();});
  }
  search.oninput=()=>{page=1;draw();};
  root.append(el('div',{class:'nt-toolbar'},search,counter),
    actions(button('选择本页',()=>choose([...selected,...slice.filter(r=>r.enabled).map(r=>r.id)])),
      button('全选当前已启用',()=>choose(enabled.map(row=>row.id))),
      button('清空选择',()=>choose([]))),members,foot,auto,note);
  sync();
  draw();
  return root;
}
