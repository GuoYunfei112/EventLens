'use strict';

// One immutable research snapshot per result. The date index points into the same
// snapshot, so different questions about one trading day remain distinguishable.
window.eventLibrary = (() => {
  const obj = x => x && typeof x === 'object' ? x : {};
  const list = x => Array.isArray(x) ? x : [];
  const num = x => Number.isFinite(x) ? x : null;
  const asDay = x => /^\d{4}-\d{2}-\d{2}$/.test(x) ? x : '';
  const clean = x => typeof x === 'string' ? x.trim()
    .replace(/\b(?:sk-|sess-)[\w-]{8,}/gi, '[已隐去]')
    .replace(/\b(?:bearer\s+|(?:api[_ -]?key|token|secret|password|密钥)\s*[:=：]\s*)[^\s，。；]+/gi,'[已隐去]') : '';
  const lines = (...parts) => [...new Set(parts.flat().map(clean).filter(Boolean))];
  const asPct = x => num(x) === null ? '—' : signed(x)+'%';
  const moment = ms => new Date(ms).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
  const indexName = code => clean(config?.names?.[code]) || clean(code);
  const range = (a,b) => a && b && a!==b ? a+' 至 '+b : a||b;
  const options = {both:'价格或量比',price:'价格',volume:'量比'};
  const venue = {work:'研究工作台',radar:'异动雷达',predict:'预测实验室'};
  const dayTitle = date => clean(config?.events?.[date]) || '自选交易日';
  function sourceUrl(value) {
    try {
      const u=new URL(value);
      if(!['http:','https:'].includes(u.protocol)||u.username||u.password) return '';
      for(const key of u.searchParams.keys()) if(/key|sign|secret|token|auth|pass/i.test(key))return '';
      if(clean(u.href)===u.href)return u.href;
    }catch{}
    return '';
  }
  function sources(raw){
    const seen=new Set(), result=[];
    for(const item of list(raw)){
      if(!item)continue;
      const url=sourceUrl(item.url),title=clean(item.title)||clean(item.source)||url;
      if(!title||seen.has(url||title))continue;
      seen.add(url||title);
      result.push({title,url,date:asDay(item.date),source:clean(item.source),kind:clean(item.date_kind),snippet:clean(item.snippet)});
    }
    return result;
  }
  function event(row){
    return {date:asDay(row.date),title:clean(row.title),summary:clean(row.summary),sources:sources(row.sources),
      signals:list(row.signals).filter(Boolean).map(s=>({
        name:clean(s.name)||indexName(s.code),code:clean(s.code),ret:num(s.ret),volume_ratio:num(s.volume_ratio),
        price_rank:num(s.price_rank),volume_rank:num(s.volume_rank),reason:clean(s.reason),
        forward_5d_pct:num(s.forward_5d_pct),end_date:asDay(s.end_date)
      }))};
  }
  function instrument(row){
    const b=obj(row.backtest);
    return {
      code:clean(row.code),name:clean(row.name)||indexName(row.code),source:clean(row.source),url:sourceUrl(row.url),
      total:num(row.total),eligible:num(row.eligible),count:num(row.count),summary:clean(row.summary),
      backtest:{n:num(b.n),mean:num(b.mean),win:num(b.win),baseline:num(b.baseline),summary:clean(b.summary),
        history_start:asDay(b.history_start),history_end:asDay(b.history_end),actual:num(b.actual),pending:num(b.pending)}
    };
  }
  function selectionOf(x){
    const s=obj(x);
    if(!s.kind&&!s.code&&!s.end&&!s.direction&&!s.method&&!s.cutoff&&!s.count)return null;
    return {kind:clean(s.kind),code:clean(s.code),event:asDay(s.event),end:asDay(s.end),
      direction:clean(s.direction),cutoff:num(s.cutoff),count:num(s.count),method:clean(s.method),value:num(s.value)};
  }
  // Only named fields cross the storage boundary. Never copy t, payloads, raw
  // financial forms, request headers, API metadata or model configuration.
  function capture(t,work=false){
    const a=t?.answer,plan=t?.plan;
    if(!a||!plan||t.retryable||(t.freeChat&&!a.desk)||['unavailable','error','clarify','missing'].includes(a.status))return null;
    const p=obj(plan.params),d=obj(a.desk),task=obj(plan.desk);
    const selection=selectionOf(t?.selection);
    if(selection&&!selection.event)selection.event=asDay(p.event);
    const research=Boolean(a.desk||plan.desk);
    const series=list(d.series).filter(Boolean).map(instrument);
    const completed=list(t.steps).filter(s=>s?.state==='done');
    if(research&&!series.some(x=>x.total===null||x.total>0))return null;
    if(!research&&(!asDay(p.event)||!completed.length||plan.report?.days?.length>1))return null;
    const events=list(d.events).filter(x=>asDay(x?.date)).map(event);
    const start=research?asDay(d.start)||asDay(task.start):p.event;
    const end=research?asDay(d.end)||asDay(task.end):p.event;
    if(!start||!end)return null;
    const asOf=asDay(a.as_of)||asDay(plan.as_of)||end;
    const items=series.map(x=>x.name).filter(Boolean);
    const question=clean(t.question)||clean(task.query);
    const evidence=[],methods=[],findings=[],cautions=[];
    if(!research){
      for(const step of completed){
        const ev=obj(step.evidence),m=obj(ev.metrics),k=step.key;
        const role=agency[k]?.[1]||clean(step.title)||clean(k);
        const unit=p.outcome==='volume'?' 对数成交量点':' 日对数百分点';
        let value='';
        if(k==='radar'&&num(m.return_pct)!==null)value=asPct(m.return_pct);
        if(k==='baseline'&&num(m.control_return_pct)!==null)value='累计收益 '+asPct(m.control_return_pct);
        if(['did','rdit'].includes(k)&&num(m.coef)!==null){
          value=signed(m.coef)+unit;
          if(num(m.ci_lo)!==null&&num(m.ci_hi)!==null)value+='，95% 区间 ['+signed(m.ci_lo)+', '+signed(m.ci_hi)+']';
          if(num(m.se)!==null)value+='，标准误 '+fmt(m.se,3);
          if(num(m.pretrend_p)!==null)value+='，事前趋势 p = '+m.pretrend_p.toPrecision(3);
        }
        if(k==='placebo'&&num(m.n_ge)!==null&&num(m.n)!==null)value='达到本次幅度 '+m.n_ge+' / '+m.n;
        if(k==='forecast'&&num(m.up_probability)!==null)value='次日上涨概率 '+pct(m.up_probability,2)+(num(m.accuracy)!==null?'，历史命中率 '+pct(m.accuracy,2):'');
        value=value||clean(step.summary)||clean(ev.conclusion);
        if(value)evidence.push([role,value,asDay(ev.as_of)||asOf]);
        if(agency[k]?.[2])methods.push(agency[k][2]);
        if(ev.conclusion&&value!==ev.conclusion)findings.push(ev.conclusion);
        cautions.push(...list(ev.risk));
      }
      if(!evidence.length&&!a.headline)return null;
    }
    const pair=completed.some(x=>['did','rdit','placebo','baseline'].includes(x.key));
    const cutoff=num(task.cutoff)??num(p.cutoff);
    const params=research?[...items,options[task.metric],cutoff?'前 '+cutoff+' 名':'']:
      [indexName(p.control),pair?indexName(p.treated):'',pair?(p.outcome==='volume'?'成交量':'收益率'):'',
        pair&&num(p.post)?'事后 '+p.post+' 日':'',pair&&num(p.bandwidth)?'带宽 '+p.bandwidth+' 日':'',
        cutoff&&completed.some(x=>x.key==='radar')?'前 '+cutoff+' 名':''];
    const title=research?(question||range(start,end)+' · 量价研究'):(question||dayTitle(start)+' · '+indexName(p.control));
    const summary=clean(a.headline)||findings.map(clean).find(Boolean)||evidence[0]?.[1]||'';
    const source=research?sources(d.sources):[];
    return {
      start,end,asOf,title,summary,origin:research?'事件研究':work?(venue[p.view]||'工作台'):'研究对话',
      dates:[...new Set(research?events.map(x=>x.date):[start])],events,series,evidence,
      params:lines(params).join(' · '),methods:lines(d.method,methods),
      findings:lines(a.paragraphs||[],a.interpretation,findings).filter(x=>x!==summary),
      risks:lines(a.risks||[],a.limits||[],cautions),
      sources:source,partial:a.status==='partial',selection
    };
  }

  const cache=new Map();
  let temporary=false;
  const ready=new Promise(resolve=>{
    let request;
    try{request=indexedDB.open('EventLens.EventLibrary',1)}catch{temporary=true;resolve(null);return}
    request.onupgradeneeded=()=>{
      const records=request.result.createObjectStore('reports',{keyPath:'id'});
      records.createIndex('byDate','dates',{multiEntry:true});
    };
    request.onblocked=request.onerror=()=>{temporary=true;resolve(null)};
    request.onsuccess=()=>{const db=request.result;db.onversionchange=()=>{db.close();temporary=true};resolve(db)};
  });
  async function digest(report){
    const text=JSON.stringify(report);
    if(globalThis.crypto?.subtle){
      const h=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text));
      return Array.from(new Uint8Array(h),n=>n.toString(16).padStart(2,'0')).join('');
    }
    let a=5381,b=2166136261;
    for(let i=0;i<text.length;i++){a=(Math.imul(a,33)^text.charCodeAt(i))>>>0;b=Math.imul(b^text.charCodeAt(i),16777619)>>>0}
    return a.toString(16)+'-'+b.toString(16);
  }
  function transaction(db,mode,operation) {
    return new Promise((resolve,reject)=>{
      const tx=db.transaction('reports',mode);
      const result=operation(tx.objectStore('reports'));
      tx.oncomplete=()=>resolve(result());
      tx.onabort=tx.onerror=()=>reject(tx.error);
    });
  }
  async function records(){
    const db=await ready;
    if(db&&!temporary){
      try{
        const rows=await transaction(db,'readonly',store=>{const q=store.getAll();return ()=>q.result});
        cache.clear();for(const r of rows)cache.set(r.id,r);
      }catch{temporary=true}
    }
    return [...cache.values()].filter(x=>!x.removed).sort((a,b)=>b.created-a.created);
  }
  async function put(r,action='save'){
    const db=await ready;
    // Suppress repeat imports of deleted history without retaining any of its text.
    const next=action==='remove'?{id:r.id,removed:true}:r;
    let result;
    if(db&&!temporary){
      try{
        result=await transaction(db,'readwrite',store=>{
          const q=store.get(r.id);let row;
          q.onsuccess=()=>{
            if(q.result&&action==='save')row=q.result;
            else {store.put(next);row=next}
          };
          return ()=>row;
        });
      }catch{temporary=true;if(action==='remove')throw Error('浏览器未完成删除，请稍后重试。')}
    }
    if(action==='remove'&&temporary&&db)throw Error('存储不可用，暂时无法确认删除。');
    result=result||(action==='save'&&cache.get(r.id))||next;
    cache.set(r.id,result);
    return result.removed?null:result;
  }
  async function archive(t,work=false){
    const r=capture(t,work);if(!r)return null;
    const id=await digest(r);
    return put({...r,id,created:Date.now()});
  }
  const save=t=>archive(t).catch(()=>null);
  function asTurn(study,query){
    if(!study?.params)return null;
    const rows={...study.research?.analysis,radar:study.radar,forecast:study.forecast};
    const steps=Object.entries(rows).filter(([,value])=>value).map(([key,evidence])=>({key,evidence,state:'done'}));
    const limits=[...Object.values(study.errors||{}),...Object.values(study.research?.pending||{})];
    return {question:query,plan:{params:study.params,as_of:study.as_of},selection:study.selection||null,steps,
      answer:{...study.answer,limits}};
  }
  const work=(study,query)=>archive(asTurn(study,query),true).catch(()=>null);
  const buttonFor=(action,label,glyph='',extra='',cls='')=>`<button type="button" class="${cls}" data-lib-action="${action}" ${extra}>${glyph?icon(glyph):''}${esc(label)}</button>`;
  const linkTo=(report,date='')=>`data-lib-action="read" data-id="${esc(report.id)}" data-lib-date="${esc(date)}"`;
  const md=text=>String(text).replace(/[\r\n]+/g,' ').replace(/[\\|`*_[\]<>]/g,'\\$&');
  const asRank=n=>num(n)!==null?'第 '+n+' 名':'—';
  const printTime=ms=>new Date(ms).toLocaleString('zh-CN',{hour12:false});
  function build(r,date){
    const current=r.events.find(e=>e.date===date);
    const events=current?[current]:r.events;
    const heading=current?(date+' · '+(current.title||'交易日回顾')):r.title;
    const caption=[r.origin,current?'单日复盘':range(r.start,r.end),'数据截至 '+r.asOf,(r.partial?'部分完成 · ':'')+'归档于 '+printTime(r.created)].join('　·　');
    const html=[`<header class="lib-head"><small>EventLens　/　研究报告</small><h2>${esc(heading)}</h2><p>${esc(caption)}</p></header>`];
    const markdown=['# '+md(heading),md(caption)];
    const section=heading=>{
      html.push('<h3>'+esc(heading)+'</h3>');
      markdown.push('## '+md(heading));
    };
    const para=text=>{
      if(!text)return;
      html.push('<p>'+esc(text)+'</p>');markdown.push(md(text));
    };
    function grid(keys,rows){
      const cells=values=>'| '+values.map(md).join(' | ')+' |';
      markdown.push([cells(keys),'| '+keys.map(()=>'---').join(' | ')+' |',...rows.map(cells)].join('\n'));
      html.push('<div class="lib-scroll"><table><thead><tr>'+keys.map(x=>'<th>'+esc(x)+'</th>').join('')+'</tr></thead><tbody>'+
        rows.map(values=>'<tr>'+values.map((x,i)=>'<td data-label="'+esc(keys[i])+'">'+esc(x)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>');
    }
    if(current)para('所属研究　'+r.title);
    para(r.params);
    if(r.selection){
      const s=r.selection,event=s.event||start,market=indexName(s.code)||'该指数';
      let note;
      if(s.kind==='analog')note=`以 ${s.end} 的${market}行情为参照，按涨跌、量比和事前走势选出 ${event}。`;
      else if(s.kind==='alert')note=`截至 ${s.end}，从${market}的${{up:'上涨',down:'下跌',all:'全部'}[s.direction]||'全部'}异动中选出 ${event}，当天绝对涨跌幅进入滚动 121 日前 ${s.cutoff} 名。`;
      else if(s.kind==='chart')note=`从截至 ${s.end} 的${market}走势图中手动选取 ${event}。`;
      else note=`截至 ${s.end}，搜索了 ${s.count} 个交易日，${market}${s.method}的日期为 ${event}${s.value===null?'':'（'+signed(s.value)+'%）'}。`;
      para('选样记录　'+note+'这是事后选样，不能用这一次的结果评价预测能力。');
    }
    const summary=current?current.summary:r.summary;
    if(summary){
      html.push('<p class="lib-lead">'+esc(summary)+'</p>');
      markdown.push('**'+md(summary)+'**');
    }
    if(r.series.length){
      section('数据覆盖');
      grid(['标的','交易日','可评估','触发日','行情来源'],r.series.map(s=>[s.name,s.total??'—',s.eligible??'—',s.count??'—',s.source||'—']));
      if(current)para('上表统计原研究区间 '+range(r.start,r.end)+'。');
    }
    if(r.evidence.length){
      section('计算结果');
      grid(['分析项目','结果','数据截至'],r.evidence);
    }
    if(r.methods.length){
      section('计算依据');
      r.methods.forEach(para);
    }
    if(!current&&r.findings.length){
      section('研究发现');
      r.findings.forEach(para);
    }
    if(events.length){
      section(current?'当日行情':'事件明细');
      for(const e of events){
        if(!current){
          const label=e.date+'　'+(e.title||'当日行情');
          html.push(`<h4><button type="button" ${linkTo(r,e.date)}>${esc(label)}${icon('ChevronRight')}</button></h4>`);
          markdown.push('### '+md(label));para(e.summary);
        }
        if(e.signals.length)grid(['标的','日涨跌','量比','价格排名','量比排名','随后 5 日'],e.signals.map(x=>[
          x.name,asPct(x.ret),x.volume_ratio===null?'—':fmt(x.volume_ratio)+' 倍',asRank(x.price_rank),asRank(x.volume_rank),
          x.forward_5d_pct===null?'未到期或无数据':asPct(x.forward_5d_pct)+(x.end_date?' 至 '+x.end_date:'')]));
        for(const x of e.signals)if(x.reason)para(x.name+'　'+x.reason);
      }
    }
    const tests=r.series.filter(x=>x.backtest.summary||x.backtest.n!==null);
    if(tests.length){
      section('历史回测');
      grid(['标的','有效信号','平均 5 日收益','上涨占比','同期基线'],tests.map(({name,backtest:b})=>[
        name,b.n??'—',asPct(b.mean),b.win===null?'—':fmt(b.win,1)+'%',asPct(b.baseline)]));
      tests.forEach(x=>{if(x.backtest.summary)para(x.name+'　'+x.backtest.summary)});
    }
    const links=sources([...events.flatMap(e=>e.sources),...(current?[]:r.sources),
      ...r.series.filter(x=>x.url).map(x=>({title:x.name+' · '+(x.source||'行情来源'),url:x.url}))]);
    section('资料与边界');
    if(!r.series.length)para('行情来自本地指数日线。各项估计的实际数据截止日见计算结果。');
    for(const item of links){
      const label=lines(item.date,item.source,item.title).join('　');
      const labelHtml=item.url?`<a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${icon('Link2')}${esc(label)}</a>`:esc(label);
      html.push('<p class="lib-cite">'+labelHtml+'</p>');
      markdown.push(item.url?'['+md(label)+'](<'+item.url+'>)':md(label));
      if(item.snippet)para(item.snippet);
    }
    r.risks.forEach(para);
    if(r.series.length)para('量价异动只能定位值得复盘的日期。同期报道与市场变化之间的因果关系仍需单独检验。');
    para('仅供课程研究，不构成投资建议。');
    const json={...r,events,dates:current?[date]:r.dates,selectedDate:date||undefined};
    if(current){json.title=heading;json.summary=current.summary;json.findings=[];json.sources=current.sources||[];}
    return {html:'<article class="el-research-sheet summary-sheet">'+html.join('')+'</article>',md:markdown.join('\n\n')+'\n',json:JSON.stringify(json,null,2)};
  }

  let reports=[],term='',byDate=false,limit=24,generation=0;
  const storageNote=()=>temporary?'存储不可用，当前修改仅在本页有效。':'仅在此浏览器保存，删除对话不会删除已归档的报告。';
  function shelf(title,content){
    panel(title,'<div id="eventShelf">'+content+'</div>');
    $('eventShelf').onclick=activate;
    $('inside').scrollTop=0;
    $('panel').scrollTop=0;
  }
  function index(){
    shelf('事件库',`<div class="lib-tools">
      <label>${icon('Search')}<input id="eventFind" value="${esc(term)}" placeholder="搜索日期、事件或指数" type="search" autocomplete="off" aria-label="搜索事件库"></label>
      ${buttonFor('refresh','刷新','RefreshCw')}
    </div>
    <div class="lib-tabs">${buttonFor('reports','研究报告')}${buttonFor('dates','按事件日')}<small id="libCount" role="status"></small></div>
    <div id="libList"></div><small class="lib-tip">${esc(storageNote())}</small>`);
    $('eventFind').oninput=e=>{term=e.target.value;limit=24;draw()};
    draw();
  }
  function draw(){
    const q=term.trim().toLowerCase();
    const matches=(...values)=>!q||values.join(' ').toLowerCase().includes(q);
    const groups=new Map(),entries=[];
    for(const r of reports){
      const base=[r.title,r.params,r.series.map(s=>s.code).join(' ')];
      if(byDate){
        for(const dt of r.dates){
          const e=r.events.find(x=>x.date===dt);
          if(!matches(...base,dt,e?.title,e?.summary,!e?r.summary:''))continue;
          if(!groups.has(dt))groups.set(dt,[]);
          groups.get(dt).push({r,e});
        }
      }else if(matches(...base,r.start,r.end,r.summary,...r.events.flatMap(e=>[e.date,e.title,e.summary])))entries.push(r);
    }
    const count=byDate?groups.size:entries.length;
    const chooser=$('eventShelf');
    chooser.querySelector('[data-lib-action=dates]').setAttribute('aria-pressed',String(byDate));
    chooser.querySelector('[data-lib-action=reports]').setAttribute('aria-pressed',String(!byDate));
    $('libCount').textContent=byDate?count+' 个日期':count+' 份报告';
    const html=[];
    if(byDate){
      const dates=[...groups.keys()].sort().reverse().slice(0,limit);
      for(const dt of dates){
        const group=groups.get(dt),{r,e}=group[0];
        html.push(`<section class="lib-day"><button type="button" class="lib-open" ${linkTo(r,dt)}>
          <span class="lib-meta"><time>${esc(dt)}</time> · ${group.length} 个版本</span>
          <strong>${esc(e?.title||r.title)}</strong><span>${esc(e?.summary||r.summary)}</span>${icon('ChevronRight')}</button></section>`);
      }
    }else for(const r of entries.slice(0,limit)){
      html.push(`<section class="lib-item">
        <button type="button" class="lib-open" ${linkTo(r)}>
          <span class="lib-meta">${esc(range(r.start,r.end))}　·　${esc(r.origin)}${r.events.length?'　·　'+r.dates.length+' 个事件日':''}</span>
          <strong>${esc(r.title)}</strong><span>${esc(r.summary||r.params)}</span>${icon('ChevronRight')}
        </button>${buttonFor('remove','删除','Trash2','data-id="'+esc(r.id)+'" title="删除本版报告"','lib-remove')}</section>`);
    }
    if(count>limit)html.push(buttonFor('more','查看更多','ChevronDown','','lib-more'));
    if(!count)html.push(`<div class="lib-empty">${icon('FolderOpen')}
      <h3>${q?'没找到匹配项':byDate?'暂无可归档的事件日':'还没有研究报告'}</h3>
      <p>${q?'可以换成日期或指数名称搜索。':byDate?'未发现信号的区间仍可在「研究报告」查看。':'在研究对话或工作台完成分析后，报告会自动保存在这里。'}</p></div>`);
    $('libList').innerHTML=html.join('');
  }
  async function open(reset=true){
    const key=++generation;
    const rows=await records();
    if(key!==generation)return;
    reports=rows;
    if(reset){term='';byDate=false;limit=24}
    index();
  }
  let current,focusDay,documentData,hidden;
  function detail(r,date=''){
    current=r;focusDay=date;
    hidden=!reports.some(v=>v.id===r.id);
    documentData=build(r,date);
    const versions=date?reports.filter(v=>v.dates.includes(date)):[];
    const links=versions.length>1?`<label class="lib-switch">复盘版本<select id="libVersion">${versions.map(v=>`<option value="${esc(v.id)}" ${v.id===r.id?'selected':''}>${esc(moment(v.created)+' · '+(v.params||v.title))}</option>`).join('')}</select></label>`:'';
    shelf(date?'单日复盘':'研究报告',`<div class="lib-nav">
      ${buttonFor('back','事件库','ChevronLeft')}${date&&r.events.length?buttonFor('all','完整报告','FileText'):''}
      ${links}</div>
      ${hidden?'<div class="lib-removed">此报告已从事件库删除。'+buttonFor('restore','重新归档')+'</div>':''}
      ${documentData.html}
      <div class="lib-export">${buttonFor('print','打印 / PDF','FileText')}${buttonFor('json','导出数据','Database','','secondary')}${buttonFor('md','下载报告','Download','','primary')}</div>`);
    if($('libVersion'))$('libVersion').onchange=e=>{const found=reports.find(v=>v.id===e.target.value);if(found)detail(found,date)};
  }
  async function show(t,date='',workspace=false){
    const key=++generation;
    const report=capture(t,workspace);
    if(!report){notice('尚未取得可归档的研究数据。');return}
    const id=await digest(report),r={...report,id,created:Date.now()};
    const stored=await put(r);
    const rows=await records();
    if(key!==generation)return;
    reports=rows;detail(stored||r,asDay(date));
  }
  async function activate(e){
    const b=e.target.closest('[data-lib-action]');if(!b)return;
    e.stopPropagation();
    const {libAction:action,id,libDate:date}=b.dataset;
    const found=reports.find(r=>r.id===id);
    if(action==='read'&&found)return detail(found,date);
    if(action==='back')return index();
    if(action==='all')return detail(current);
    if(action==='refresh')return open(false);
    if(action==='dates'||action==='reports'){byDate=action==='dates';limit=24;draw();return}
    if(action==='more'){limit+=24;draw();return}
    if(action==='remove'&&found){
      shelf('删除这份报告？',`<p>「${esc(found.title)}」及其关联的日期索引将从本浏览器移除。其他复盘版本和对话记录会保留。</p>
        <div class="lib-nav">${buttonFor('back','取消','','','secondary')}${buttonFor('confirm','确认删除','','data-id="'+esc(id)+'"','primary')}</div>`);
      return;
    }
    if(action==='confirm'&&found){
      b.disabled=true;
      try{await put(found,'remove');await open(false)}catch(err){b.disabled=false;notice(err.message)}
      return;
    }
    if(action==='restore'){await put(current,'restore');reports=await records();return detail(current,focusDay)}
    if(action==='print')return briefs.printBrief();
    if(action==='md'||action==='json'){
      const title='EventLens_'+(focusDay||range(current.start,current.end).replace(' 至 ','_'))+'_'+current.id.slice(0,6)+'.'+action;
      download(documentData[action],title,action==='md'?'text/markdown;charset=utf-8':'application/json;charset=utf-8');
    }
  }
  return {ready,save,work,open,show,showWork:(study,query)=>show(asTurn(study,query),'',true)};
})();
