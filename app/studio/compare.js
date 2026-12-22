'use strict';

// Advancing the shared observation date is an explicit preview. Only Apply changes the workspace.
function compareStudy() {
  const snapshot = study;
  const a = snapshot.params;
  const source = discovery;
  const chart = series;
  const settings = {
    post: {title:'双差窗口', method:'did', values:[5,10]},
    control: {title:'对照指数', method:'did', values:Object.keys(config.names).filter(k=>k!==a.treated)},
    bandwidth: {title:'断点带宽', method:'rdit', values:[10,15,20]}
  };
  const dates = config.dates;
  const first = dates.indexOf(a.event);
  const remaining = dates.length-first;
  const pre = snapshot.research?.data_info.pre_days ?? first;
  const day = n => dates[first+n-1];
  const describe = (key,v) => key==='control' ? name(v) : v+' 日';
  const postDays = (method,x) => method==='did' ? x.post : x.bandwidth;
  const preDays = (method,x) => x.outcome==='volume' ? 60 : (method==='did' ? 21 : x.bandwidth+1);
  const savedValues = {};
  const cache = new Map([[JSON.stringify(a), Promise.resolve(snapshot)]]);
  let stage = a.stage, key, selected, ticket = 0;
  panel('对比研究设定',`<div id="compareLab">
    <div class="cmp-meta"><strong>事件日 ${a.event} · ${outcomeName()}</strong><span>A 沿用工作台设定，B 只改一项</span></div>
    <div class="seg" id="cmpSwitch" role="group" aria-label="选择要改变的条件">
      ${Object.entries(settings).map(([k,item])=>`<button data-compare="${k}">${item.title}</button>`).join('')}
    </div>
    <div id="cmpSetup"></div>
    <div id="cmpClock"></div>
    <div id="cmpBody" aria-live="polite"></div>
  </div>`);
  const root = $('compareLab'), body = $('cmpBody');
  const current = n => n===ticket && root.isConnected && $('panel').open && snapshot===study;

  function baselineLabel() {
    if (key==='bandwidth') return name(a.control)+' · 事件两侧各取同样天数';
    if (key==='control') return name(a.treated)+' 减对照指数 · 事后 '+a.post+' 日';
    return name(a.treated)+' 减 '+name(a.control)+' · 事前 20 日';
  }
  function ranges(values) {
    const metrics = values.map(x=>x.metrics);
    const lower = Math.min(0,...metrics.map(m=>m.ci_lo));
    const upper = Math.max(0,...metrics.map(m=>m.ci_hi));
    const scale = upper-lower || 1;
    const position = v => 4+92*(v-lower)/scale;
    return `<div class="cmp-graph">
      <div class="cmp-zero" style="left:${position(0)}%"></div>
      ${metrics.map((m,i)=>`<div class="cmp-estimate cmp-${i}">
        <div class="cmp-range" style="left:${position(m.ci_lo)}%;width:${position(m.ci_hi)-position(m.ci_lo)}%"></div>
        <span class="cmp-point" style="left:${position(m.coef)}%"></span>
      </div>`).join('')}
      <span class="cmp-zero-label" style="left:${position(0)}%">0</span>
    </div>`;
  }
  function compareText(left,right) {
    const x = left.metrics, y = right.metrics;
    const direction = x.coef*y.coef > 0 ? '两组估计方向一致，' + (x.coef>0?'均为正':'均为负') : x.coef*y.coef < 0 ? '两组估计方向相反，结论对这项设定敏感' : '有一组估计为零';
    const overlapZero = [x,y].map((m,i)=>m.ci_lo<=0 && m.ci_hi>=0 ? 'AB'[i] : '').filter(Boolean);
    const conclusion = overlapZero.length ? overlapZero.join('、')+' 的区间包含零，方向仍有不确定性。' : '两个区间都没有跨过零。';
    const risks=[];
    const flags=[x,y].map((m,i)=>Number.isFinite(m.pretrend_p) && m.pretrend_p<.05?'AB'[i]:'').filter(Boolean);
    if (flags.length) risks.push(flags.join('、')+' 的事前趋势有差异（p < 0.05），需谨慎解读。');
    if (key==='control') risks.push('更换对照后，双差的参照对象也改变。');
    risks.push('两条区间不能判断 B 减 A 是否显著。');
    return {summary:direction+'。'+conclusion,risk:risks.join('')};
  }

  // Cache by the complete parameter set including stage. Never substitute a later estimate.
  async function evidence(x, method, end, n) {
    const id=JSON.stringify(x);
    if (!cache.has(id)) cache.set(id,api('study',x));
    try {
      const result=await cache.get(id);
      const out=result.research?.analysis?.[method];
      if (!out) throw Error(result.research?.pending?.[method] || result.errors?.research || '没有取得完整估计。');
      if (Object.keys(x).some(k=>result.params?.[k]!==x[k]) || result.as_of!==end ||
          out.params?.as_of!==end || out.as_of!==day(n) || out.as_of>end ||
          ![out.metrics?.coef,out.metrics?.ci_lo,out.metrics?.ci_hi].every(Number.isFinite)) {
        throw Error('两组的观察日、参数或样本未对齐，已停止比较。');
      }
      return out;
    } catch(e) {
      cache.delete(id);
      throw e;
    }
  }

  function card(entry,i,observed) {
    const {label,output,n,history}=entry;
    let content;
    if (output) {
      content=`<strong>${signed(output.metrics.coef)}</strong>
        <small>${ci(output.metrics)}</small><small>样本至 ${esc(output.as_of)}</small>`;
    } else {
      const short=pre<history;
      const count=short?pre:observed, total=short?history:n;
      content=`<div class="cmp-count">${short?'事前':'已收盘'} <b>${count}</b> / ${total} 日</div>
        <div class="cmp-track"><i style="width:${100*count/total}%"></i></div>
        <small>${short?'缺 '+(history-pre)+' 日事前行情':day(n)?'窗口至 '+day(n):'还需 '+(n-observed)+' 个收盘'}</small>`;
    }
    return `<div class="cmp-option cmp-${i}"><b>${label}</b>${content}</div>`;
  }

  function showNext(entries, observed, id) {
    const needed=Math.max(...entries.map(e=>e.n));
    const history=Math.max(...entries.map(e=>e.history));
    const short=pre<history;
    const blocked=short || remaining<needed;
    const target=day(needed);
    const canUseControl=key!=='control' && pre>=preDays('did',a) && remaining>=a.post;
    // A shorter second bandwidth may be available when the selected one is not.
    const otherH=key==='bandwidth' && settings.bandwidth.values.find(h=>
      h!==a.bandwidth && h!==selected && Math.max(h,a.bandwidth)<=remaining &&
      pre>=preDays('rdit',{...a,bandwidth:Math.max(h,a.bandwidth)}));
    let reason='事件日算第 1 日，还差 '+(needed-observed)+' 日才能比较。';
    if (short) reason=`本次比较至少需要 ${history} 个事前交易日，当前仅有 ${pre} 日。推进收盘日无法补齐事前行情。`;
    else if (blocked) reason=`本地行情截至 ${dates.at(-1)}，从事件日起最多有 ${remaining} 个收盘。两组比较需 ${needed} 个，还缺 ${needed-remaining} 个。`;
    body.insertAdjacentHTML('beforeend',`<div class="cmp-next">
      <p>${reason}</p>
      ${blocked?`<div class="cmp-fallback">
        <button class="secondary" id="cmpPickDate">${icon('CalendarDays')}换一个事件日</button>
        ${otherH || canUseControl?`<button class="primary" id="cmpAlternative">${otherH?'B 改用 '+otherH+' 日带宽':'改比对照指数'}</button>`:''}
      </div>`:
      `<button class="primary" id="cmpAdvance">推进至第 ${needed} 个收盘（${target}）并比较</button>
        <small>仅在此处预览。应用 A 或 B 后才会更新工作台。</small>`}
    </div>`);
    if (blocked) {
      $('cmpPickDate').onclick=()=>{if(current(id)) pickDate()};
      if ($('cmpAlternative')) $('cmpAlternative').onclick=()=>{
        if(!current(id)) return;
        if(otherH) savedValues.bandwidth=otherH;
        choose(otherH?'bandwidth':'control');
      };
    } else {
      $('cmpAdvance').onclick=()=>{
        if(!current(id))return;
        stage=needed-1;
        compute();
      };
    }
  }

  function showResult(entries,method,end,id) {
    const values=entries.map(e=>e.output);
    const text=compareText(...values);
    const delta=values[1].metrics.coef-values[0].metrics.coef;
    body.insertAdjacentHTML('beforeend',`${ranges(values)}
      <div class="cmp-legend">圆点为估计值，横线为 95% 区间 · ${unit()}</div>
      <div class="cmp-result">
        <div class="line"><strong>B 减 A</strong><b>${signed(delta)} ${unit()}</b></div>
        <p>${text.summary}</p>
      </div>
      <p class="muted">${text.risk}</p>
      ${source?`<p class="fine">${esc(selectionText(source,a))}</p>`:''}
      <div class="cmp-actions">
        <button id="cmpExport" aria-label="下载对比记录">${icon('Download')}<span>下载记录</span></button>
        <button id="cmpApplyA" class="secondary">应用 A</button>
        <button id="cmpApply" class="primary">应用 B</button>
      </div>`);
    ['cmpApplyA','cmpApply'].forEach((action,i)=>{
      $(action).onclick=()=>{
        if(current(id)) load(entries[i].params,'',false,source,chart);
      };
    });
    $('cmpExport').onclick=()=>{
      if(!current(id))return;
      const report={event:a.event,as_of:end,original_as_of:snapshot.as_of,selection:source,changed:key,method,unit:unit(),delta_B_minus_A:delta,
        ...text,estimates:entries.map(entry=>({label:entry.label,params:entry.params,evidence:entry.output,
          url:researchRoutes.url(entry.params,chart,source)}))};
      download(JSON.stringify(report,null,2),'EventLens_'+a.event+'_'+key+'_对比.json','application/json');
    };
  }

  async function compute() {
    const id=++ticket;
    const method=settings[key].method;
    const observed=Math.min(stage+1,remaining);
    const end=day(observed);
    const preview=stage!==a.stage;
    $('cmpClock').innerHTML=`<span id="cmpAsOf">${icon('CalendarClock')}共同截至 ${end} · 第 ${observed} 日</span>
      ${preview?`<button class="link" id="cmpRestore">${icon('RefreshCw')}恢复至 ${snapshot.as_of}</button>`:''}`;
    if(preview) $('cmpRestore').onclick=()=>{
      if(!current(id))return;
      stage=a.stage;
      compute();
    };
    const entries=[{...a,stage},{...a,stage,[key]:selected}].map((params,i)=>({
      label:'AB'[i]+' · '+describe(key,params[key]), params,
      n:postDays(method,params),history:preDays(method,params)
    }));
    body.innerHTML='<p class="muted">正在按同一截止日复算…</p>';
    try {
      await Promise.all(entries.map(async e=>{
        if(pre>=e.history && observed>=e.n) e.output=await evidence(e.params,method,end,e.n);
      }));
      if(!current(id))return;
      body.innerHTML=`<div class="cmp-caption"><b>${method==='did'?'双重差分':'时间断点'}</b><span>${baselineLabel()}</span></div>
        <div class="cmp-pair">${entries.map((e,i)=>card(e,i,observed)).join('')}</div>`;
      if(entries.every(e=>e.output)) showResult(entries,method,end,id);
      else {
        if (entries.some(e=>e.output)) {
          body.insertAdjacentHTML('beforeend','<div class="cmp-legend cmp-partial">方括号内为 95% 区间 · '+unit()+'</div>');
        }
        showNext(entries,observed,id);
      }
    }catch(e){
      if(!current(id))return;
      body.innerHTML=`<p role="alert" class="note">${esc(e.message)}</p><button id="cmpRetry" class="secondary">重新计算</button>`;
      $('cmpRetry').onclick=()=>{if(current(id))compute()};
    }
  }

  function choose(k) {
    key=k;
    const choices=settings[key].values.filter(v=>v!==a[key]);
    selected=savedValues[key]??choices[0];
    root.querySelectorAll('[data-compare]').forEach(btn=>{
      const on=btn.dataset.compare===key;
      btn.classList.toggle('selected',on);
      btn.setAttribute('aria-pressed',String(on));
    });
    $('cmpSetup').innerHTML=`<span>A · ${describe(key,a[key])}</span>
      <label>B <select id="cmpVariant" aria-label="设定 B 的${settings[key].title}">
      ${choices.map(v=>`<option value="${v}" ${v===selected?'selected':''}>${describe(key,v)}</option>`).join('')}</select></label>`;
    $('cmpSetup').hidden=choices.length===1;
    $('cmpVariant').disabled=choices.length===1;
    $('cmpVariant').onchange=e=>{
      selected=choices.find(v=>String(v)===e.target.value);
      savedValues[key]=selected;
      compute();
    };
    compute();
  }
  $('cmpSwitch').onclick=e=>{
    const k=e.target.closest('[data-compare]')?.dataset.compare;
    if(k && k!==key) choose(k);
  };
  // Prefer a comparison already possible at today's cutoff.
  const now=Math.min(remaining,stage+1);
  choose(a.post===5 && now<10 && (now>=5 || remaining<10) ? 'control':'post');
}
