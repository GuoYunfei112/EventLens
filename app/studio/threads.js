'use strict';
// Conversations stay in the browser, separately from parameter-only workbench records.
// Only completed turns supplied by team.save() enter the store, never the API configuration.
function makeThreads({select, busy, snapshot, valid}) {
  const activeSlot='eventlens.thread', oldSlot='eventlens-dialog-2';
  const dbName='EventLens.Conversations', records=new Map(), drafts=new Map();
  let active='', editId='', search='', revision=0, sessionOnly=false;
  const $id=id=>document.getElementById(id);
  const host=$id('conversation'), wide=matchMedia('(min-width:1240px)');
  function read(slot){try{return sessionStorage.getItem(slot)||''}catch{return ''}}
  function remember(){try{sessionStorage.setItem(activeSlot,active||'new')}catch{}}
  function uid(){return globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2)}
  const db=new Promise(resolve=>{
    let req;
    try{req=indexedDB.open(dbName,1)}catch{resolve(null);return}
    req.onupgradeneeded=()=>req.result.createObjectStore('chats',{keyPath:'id'});
    req.onerror=req.onblocked=()=>resolve(null);
    req.onsuccess=()=>resolve(req.result);
  });
  // Notify other tabs without putting any messages in localStorage or on the channel.
  let channel, pending=0, outdated=false;
  try{channel=new BroadcastChannel(dbName);channel.onmessage=refresh}catch{}
  function notify(){
    if(channel)channel.postMessage('refresh');
    else try{localStorage.setItem(dbName,uid())}catch{}
  }
  window.addEventListener('storage',e=>{if(e.key===dbName)refresh()});
  window.addEventListener('pageshow',e=>{if(e.persisted)refresh()});
  async function access(op,value,previous){
    const handle=await db;
    if(!handle)throw Error('Storage unavailable');
    return new Promise((resolve,reject)=>{
      const tx=handle.transaction('chats',op==='getAll'?'readonly':'readwrite');
      const store=tx.objectStore('chats');
      let req, result;
      if(op==='put'&&previous){
        // Compare and commit in one transaction. A stale tab cannot resurrect a deletion.
        req=store.get(value.id);
        req.onsuccess=()=>{
          if(!req.result){result='deleted';return}
          if(req.result.token!==previous.token){
            if(value.state.rounds.length>previous.state.rounds.length){
              // Two tabs submitted different next turns. Retain both continuations.
              result={...value,id:uid(),title:value.title+'（分支）',custom:true};
              store.add(result);
            }else result='changed';
            return;
          }
          store.put(value);
        };
      }else req=value===undefined?store[op]():store[op](value);
      tx.oncomplete=()=>resolve(op==='put'?result:req.result);
      tx.onabort=tx.onerror=()=>reject(tx.error);
    });
  }
  function warning(){
    sessionOnly=true;
    const n=$id('threadStorage');
    if(n)n.textContent='存储不可用，更新仅在本页保留';
  }
  async function refresh(){
    outdated=true;
    if(!ready||busy()||pending||sessionOnly)return;
    outdated=false;
    const version=revision;
    try{
      const all=await access('getAll');
      if(version!==revision||busy()||pending){outdated=true;return}
      const before=records.get(active);
      records.clear();
      for(const rec of all)if(rec?.id&&valid(rec.state))records.set(rec.id,rec);
      for(const id of drafts.keys())if(id&&!records.has(id))drafts.delete(id);
      if(active){
        const current=records.get(active);
        if(!current){
          active='';remember();select(null,drafts.get('')||'',true);
        }else if(current.token!==before?.token){
          select(structuredClone(current.state),snapshot().draft,true);
        }
      }
      list();
    }catch{warning()}
  }
  async function write(rec){
    const previous=records.get(rec.id);
    rec.token=uid();
    records.set(rec.id,rec);
    pending++;
    try{
      const result=await access('put',rec,previous);
      if(result){
        outdated=true;
        if(typeof result==='object'){
          records.set(result.id,result);
          if(active===rec.id){active=result.id;remember()}
          notice('其他标签页也在续写，本轮已另存为分支。');
        }else notice(result==='deleted'?'这段对话已在其他标签页删除。':'已同步其他标签页的更新。');
      }
      if(!result||typeof result==='object')notify();
      try{sessionStorage.removeItem(oldSlot)}catch{}
    }catch{warning()}
    finally{if(!--pending&&outdated)refresh()}
  }
  function save(state,updateTime=true){
    if(!state.rounds.length&&!state.base)return;
    revision++;
    const prev=records.get(active);
    if(!active){active=uid();drafts.delete('')}
    const title=prev?.custom?prev.title:(state.rounds[0]?.question||'工作台 · '+state.base.event).replace(/\s+/g,' ').trim().slice(0,80);
    const rec={id:active,custom:!!prev?.custom,pinned:!!prev?.pinned,title,updated:!prev||updateTime?Date.now():prev.updated,state:structuredClone(state)};
    write(rec);remember();list();
  }
  function todayGroup(when){
    const a=new Date(),b=new Date(when);
    const delta=(Date.UTC(a.getFullYear(),a.getMonth(),a.getDate())-Date.UTC(b.getFullYear(),b.getMonth(),b.getDate()))/86400000;
    return delta<=0?'今天':delta===1?'昨天':delta<7?'最近 7 天':'更早';
  }
  const byTime=()=>[...records.values()].sort((a,b)=>Number(!!b.pinned)-Number(!!a.pinned)||b.updated-a.updated);
  function list(){
    const box=$id('threadList');if(!box)return;
    let group='',html='';
    const q=search.toLocaleLowerCase().trim();
    for(const rec of byTime()){
      const data=rec.state;
      if(q&&![rec.title,...data.rounds.flatMap(t=>[t.question,t.answer?.headline,t.message?.answer,t.answer?.interpretation,...(t.answer?.paragraphs||[])])].some(v=>typeof v==='string'&&v.toLocaleLowerCase().includes(q)))continue;
      const next=rec.pinned?'已置顶':todayGroup(rec.updated);
      if(group!==next){group=next;html+='<h3>'+group+'</h3>'}
      const date=new Date(rec.updated);
      const stamp=todayGroup(rec.updated)==='今天'?date.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}):date.toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'});
      html+=`<div class="thread-item ${active===rec.id?'active':''}">
        <button type="button" data-thread="open" data-id="${esc(rec.id)}" title="${esc(rec.title)}" ${active===rec.id?'aria-current="true"':''}><span>${esc(rec.title)}</span><small>${stamp}　${data.rounds.length} 轮</small></button>
        <button type="button" class="thread-more" data-thread="menu" data-id="${esc(rec.id)}" aria-label="管理对话 ${esc(rec.title)}" title="重命名、置顶或删除">${icon('Ellipsis')}</button>
      </div>`;
    }
    box.innerHTML=html||`<div class="thread-empty">${icon(q?'Search':'BotMessageSquare')}<b>${q?'没有找到对话':'还没有历史对话'}</b><span>${q?'换一个关键词试试':'发送第一个问题后，对话和协作记录会保存在这里。'}</span></div>`;
    if($id('clearThreads'))$id('clearThreads').hidden=!records.size;
    if(sessionOnly)warning();
  }
  let folded=false,presenting=document.documentElement.classList.contains('presenting'),stageOpen=false;
  const defaultOpen=()=>wide.matches&&(presenting?stageOpen:!folded);
  window.addEventListener('presentationchange',e=>{
    presenting=e.detail?.active??document.documentElement.classList.contains('presenting');
    stageOpen=false;
    if($id('threads'))display(defaultOpen());
  });
  try{folded=localStorage.getItem('eventlens.folded')==='true'}catch{}
  function display(open){
    const drawer=!wide.matches;
    host.classList.toggle('with-history',open&&!drawer);
    host.classList.toggle('drawer',open&&drawer);
    $id('threads').hidden=!open;
    $id('threadShade').hidden=!open||!drawer;
    const toggle=$id('threadToggle');
    if(toggle){toggle.setAttribute('aria-expanded',String(open));toggle.title=open?'收起对话栏':'历史对话'}
    for(const surface of host.querySelectorAll('.chat-side,.map-side'))surface.inert=drawer&&open;
    if(open&&drawer){
      const first=matchMedia('(pointer:coarse)').matches||innerWidth<=730?host.querySelector('.thread-new'):$id('findThread');
      first.focus({preventScroll:true});
    }
  }
  function update(){
    list();
    $id('findThread').value=search;
    display(defaultOpen());
  }
  function toggle(){
    const open=$id('threads').hidden;
    if(wide.matches&&presenting)stageOpen=open;
    else if(wide.matches){
      folded=!open;
      try{localStorage.setItem('eventlens.folded',String(folded))}catch{}
    }
    display(open);
    if(!open)$id('threadToggle')?.focus({preventScroll:true});
  }
  function change(id,removing=false){
    if(busy()){notice('请先停止当前分析，或等这轮完成后再切换。');return}
    const rec=id?records.get(id):null;
    if(id&&!rec)return;
    if(id&&id===active&&host.classList.contains('drawer')){display(false);return}
    const before=snapshot();
    if(!removing){
      if(before.draft)drafts.set(active,before.draft);else drafts.delete(active);
      // Completed turns are already committed. Keep display-only choices in this tab.
      const previous=records.get(active);
      if(previous)previous.state=structuredClone(before.state);
    }
    revision++;
    active=id;remember();search='';
    select(rec?structuredClone(rec.state):null,drafts.get(id)||'');
    update();if(outdated)refresh();
  }
  function edit(id){
    if(busy()){notice('本轮完成后可管理历史对话。');return}
    const item=records.get(id);if(!item)return;
    editId=id;
    panel('管理对话',`<form id="threadEdit"><label for="threadName">对话名称</label>
      <input type="text" id="threadName" value="${esc(item.title)}" maxlength="80" autocomplete="off" required>
      <label class="pin-choice"><input type="checkbox" id="threadPin" ${item.pinned?'checked':''}>置顶这段对话</label>
      <div class="thread-actions"><button type="button" id="threadRemove">${icon('Trash2')}删除对话</button>
      <button class="primary" type="submit">保存</button></div></form>`);
    $id('threadName').select();
    $id('threadRemove').onclick=()=>remove(id);
    $id('threadEdit').onsubmit=e=>{
      e.preventDefault();const title=$id('threadName').value.trim();
      if(!title||!records.has(editId))return;
      const rec={...records.get(editId),title,custom:true,pinned:$id('threadPin').checked};write(rec);
      $id('panel').close();list();
    };
  }
  function remove(id){
    if(busy()){notice('请先等待本轮完成。');return}
    const single=!!id;
    const title=single?'删除这段对话？':'清空全部历史对话？';
    panel(title,`<p class="thread-confirm">${single?'“'+esc(records.get(id).title)+'”及其协作记录将从本机删除。':'此浏览器中的对话和协作记录都将删除。'}工作台的研究记录和已存方案会保留。</p>
      <div class="thread-actions"><button id="threadKeep" class="secondary">取消</button><button class="primary" id="threadYes">确认删除</button></div>`);
    $id('threadKeep').onclick=()=>$id('panel').close();
    $id('threadYes').onclick=async()=>{
      if(busy())return;
      $id('threadYes').disabled=true;
      try{if(await db)await access(single?'delete':'clear',id||undefined)}
      catch{warning();$id('panel').close();notice('本地存储不可用，删除没有完成。');return}
      if(single){records.delete(id);drafts.delete(id)}else{records.clear();drafts.clear()}
      revision++;notify();
      try{sessionStorage.removeItem(oldSlot)}catch{}
      $id('panel').close();
      if(!single||active===id)change(byTime()[0]?.id||'',true);else list();
    };
  }
  const shell=()=>`<div id="threadShade" data-thread="toggle" hidden></div>
    <aside id="threads" aria-label="历史对话" hidden>
      <div class="history-head"><h2>历史对话</h2><button type="button" data-thread="toggle" title="收起对话栏" aria-label="收起历史对话">${icon('PanelLeft')}</button></div>
      <button type="button" class="thread-new" data-thread="new">${icon('Plus')}新对话</button>
      <label class="thread-search">${icon('Search')}<input type="search" id="findThread" placeholder="搜索对话" aria-label="搜索历史对话"></label>
      <div id="threadList"></div>
      <div class="thread-foot"><span id="threadStorage">仅保存在此浏览器</span><button type="button" data-thread="clear" id="clearThreads" title="清空历史对话" aria-label="清空历史对话">${icon('Trash2')}</button></div>
    </aside>`;
  host.addEventListener('input',e=>{if(e.target.id==='findThread'){search=e.target.value;list()}});
  host.addEventListener('click',e=>{
    const item=e.target.closest('[data-thread]');if(!item)return;
    const {thread,id}=item.dataset;
    if(thread==='new')change('');
    if(thread==='open')change(id);
    if(thread==='menu')edit(id);
    if(thread==='clear')remove('');
    if(thread==='toggle')toggle();
  });
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&!$id('panel').open&&host.classList.contains('drawer'))toggle();
  });
  wide.addEventListener('change',()=>{if($id('threads'))display(defaultOpen())});
  let ready=false;
  async function init(){
    const version=revision;
    try{
      const all=await access('getAll');
      for(const rec of all)if(rec?.id&&typeof rec.title==='string'&&valid(rec.state)&&!records.has(rec.id))records.set(rec.id,rec);
    }catch{warning()}
    try{
      if(!busy()&&revision===version){
        const old=JSON.parse(read(oldSlot)||'null'),key=read(activeSlot);
        if(old&&valid(old)&&old.rounds.length&&!key){save(old);select(old,'',true)}
        else if(key&&records.has(key)){active=key;select(structuredClone(records.get(key).state),'',true)}
      }
    }catch{active=''}
    ready=true;list();if(outdated)refresh();
    for(const rec of records.values())for(const t of rec.state.rounds)if(t.answer)await eventLibrary.save(t);
  }
  return {shell,init,update,save,create:()=>change(''),ready:()=>ready};
}

