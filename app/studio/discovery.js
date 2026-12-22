'use strict';
// A compact rendering of the server's request-scoped desk and its actual execution log.
const eventDesk=(()=>{
 const groups=[
   ['collect','数据收集','Database','定位公开来源、获取收盘数据、对齐日期。',[
      ['news','事件检索','Search','查阅有出处的事件记录。报道发布日期与事件日期分开标注。'],
      ['quotes','行情采集','ChartLine','读取交易历史，核对价格口径。不同标的并行取数。'],
      ['align','日期校验','CalendarDays','检查观察日、重复行和缺失记录。']]],
   ['study','分析','ChartSpline','并行计算各标的价格和量能，再按交易日合并。',[
      ['signal','量价筛查','Radar','以当日收盘前可用的历史窗口计算滚动排名。'],
      ['breadth','横向比较','Layers','用首日前一日收盘为基准计算区间涨跌幅。'],
      ['did','双重差分','ChartLine','比较两组指标的前后变化。'],
      ['rdit','时间断点','ChartSpline','估计事件前后的局部跳跃。'],
      ['forecast','走势预测','ChartLine','历史滚动预测。'],
      ['match','事件对照','ListChecks','合并各标的信号并对照同期事件。']]],
   ['check','回测检验','ListChecks','比较历史信号和普通交易日，核查是否看到了未来数据。',[
      ['history5','历史回测','ChartLine','仅用区间开始前已到期且不重叠的信号，比较此后 5 日均收益。'],
      ['placebo','安慰剂检验','ListChecks','比较非事件日期的估计结果。'],
      ['audit5','样本核验','SearchCheck','检查样本量、日期截断和历史窗口，标记不足部分。']]]
 ];
 const roles=Object.fromEntries(groups.flatMap(g=>[g,...g[4]]).map(v=>[v[0],v]));
 const title=k=>roles[k]?.[1];
 const online=()=>modelSettings.research().payload.online;
 const label=el=>{const enabled=online();el.innerHTML=icon('Search')+(enabled?'联网已开':'联网');el.setAttribute('aria-pressed',String(enabled));el.title='公开事件与证券行情数据源'};
 function setup(){
   modelSettings.data();
 }
 function memory(t){
   const d=t?.answer?.desk;
   if(!d)return null;
   const {start,end,codes,symbol,cutoff,metric,peak}=d;
   return {start,end,codes,symbol,cutoff,metric,peak,dates:d.events.map(v=>v.date)};
 }
 function context(d){
   const range=d.start?(d.start===d.end?d.start:d.start+' 至 '+d.end):'定位日期中';
   return [d.query,range,d.symbol||d.codes.map(k=>config.names[k]||k).join('、'),d.online?'允许联网':'本地数据'].filter(Boolean).join(' · ');
 }
 function map(t,states,step,replay){
   const aliases={signal:['radar','extreme'],breadth:['baseline','risk'],quotes:['prices'],match:['correlation','chart','fundamentals','paper']};
   const plan=t?.plan, tasks=plan?.tasks||[];
   const slots=k=>[k,...(aliases[k]||[])].filter(v=>tasks.includes(v));
   const state=k=>states[k]?.state||(!plan?'idle':!tasks.includes(k)||t.answer&&!replay?'skipped':'waiting');
   const status=k=>{
     if(!plan||tasks.includes(k))return state(k);
     const keys=roles[k]?.[4]?.flatMap(v=>slots(v[0]))||slots(k);
     const vals=keys.map(state);
     return !vals.length?'skipped':vals.every(x=>x==='done')?'done':vals.some(x=>x==='start'||x==='interpreting')?'start':vals.includes('pending')?'pending':vals.includes('done')?'start':'waiting';
   };
   const captions={start:'运行中',done:'完成',pending:'数据不足',skipped:'未执行',waiting:'等待',idle:''};
   function box(row,parent=false){
     const [key,base,glyph,desc]=row,s=status(key);
     const attached=slots(key), actual=attached.includes(step?.key)?step.key:attached[0]||key;
     const name=actual===key?base:({radar:'异动筛查',baseline:'市场基线',extreme:'极值筛查',prices:'行情采集',risk:'风险分析',correlation:'相关分析',chart:'图表生成',fundamentals:'财务分析',paper:'小组研究'})[actual]||base;
     if(attached.length>1&&!parent)return '<div class="desk-multi">'+attached.map(k=>'<button class="desk-node '+state(k)+'" data-node="'+k+'">'+esc(financeSkills.meta(k)?.title||k)+'</button>').join('')+'</div>';
     const attr=!plan?.desk&&!parent&&attached.length?'data-node':'data-desk-role';
     return `<button class="desk-node ${parent?'desk-parent':''} ${s} ${replay&&step?.key===actual?'live':''}" ${attr}="${actual}" title="${esc(states[actual]?.summary||desc)}">
        ${icon(glyph)}<span>${name}${parent?' Agent':''}</span>${parent?`<small>${captions[s]||'主管'}</small>`:`<i aria-label="${captions[s]}"></i>`}</button>`;
   }
   return `<div class="desk-board"><button class="desk-chief" data-desk-role="chief">${icon('BotMessageSquare')}<b>总 Agent</b><small>${replay?'回放中':!t?.plan?'研究调度':t.answer?t.answer.status==='unavailable'?'待补充':'已汇总':'执行中'}</small></button>
     <div class="desk-chain">${groups.map((g,i)=>`<section class="desk-block ${status(g[0])}"><div>${box(g,true)}</div>
       <div class="desk-leaves">${g[4].map(v=>box(v)).join('')}</div></section>`).join('')}</div>
     <div class="desk-key"><span>未调用</span><span>→　按需调度</span><span><i></i> 已完成</span></div></div>`;
 }
 function detail(key,t,states){
   const row=roles[key],e=states[key];
   if(row?.[4]&&!t?.plan?.desk){
     const buttons=[...$('taskMap').querySelector('[data-desk-role="'+key+'"]').closest('section').querySelectorAll('[data-node]')];
     panel(row[1]+' Agent','<p>'+esc(row[3])+'</p><p>本轮调用 · '+esc(buttons.map(b=>b.textContent.trim()).join('、')||'无')+'</p>');return;
   }
   if(!row){
    panel('总 Agent · 研究调度',`<p>总 Agent 解析问题，依次交给三位主管。每位主管根据上一步的结果安排工具。可以并行的任务同时运行，依赖日期或数据的任务会等待。</p>
      <p>已知日期时并行查消息和取行情。只有事件名称时先定位时间。分析组核对量价与事件，检验组回看历史样本。数值由程序计算，主模型可选。</p>
      <p class="note">历史案例和单项金融工具仍可独立运行。回放按执行记录逐步显示，不会再次请求数据。</p>`);return;
   }
   panel(row[1]+' Agent',`<h3>${esc(row[3])}</h3><p>${esc(e?.summary||'当前步骤还没有返回结果。')}</p>
     ${e?.detail&&Object.keys(e.detail).length?`<details open><summary>实际返回数据</summary><pre class="desk-json">${esc(JSON.stringify(e.detail,null,2))}</pre></details>`:''}
     ${!t?.plan?'<button class="primary" data-prompt="2025年7月有没有异常事件">扫描 2025 年 7 月</button>':''}`);
 }
 const val=(v,n=2,unit='%')=>Number.isFinite(v)?v.toFixed(n)+unit:'—';
 const pct=v=>Number.isFinite(v)?(v>0?'+':'')+val(v):'—';
 function link(v){
   const safe=/^https:\/\//i.test(v.url||'');
   return `<div class="desk-source"><small>${v.date_kind==='published'?'报道':'事件'} · ${esc(v.date||'无日期')} · ${esc(v.source)}</small>
    ${safe?`<a target="_blank" rel="noopener noreferrer" href="${esc(v.url)}">${esc(v.title)} ↗</a>`:esc(v.title)}
    ${v.snippet?`<p>${esc(v.snippet)}</p>`:''}
    ${/^20\d\d-\d\d-\d\d$/.test(v.date)?`<button class="link" data-prompt="${esc(v.reaction_date||v.date)} 发生了什么？">按此日期分析</button>`:''}</div>`
 }
 function view(t,i){
   const d=t.answer.desk,events=d.events;
   const rows=d.series;
   const head=rows.length?`<section class="desk-fig">
    <div class="desk-title"><b>${d.start===d.end?'观察日表现':'信号分布'}</b><small>${{both:'绝对涨跌幅或量比',price:'绝对涨跌幅',volume:'量比'}[d.metric]} · 近 121 日前 ${d.cutoff} 名</small></div>
    ${rows.map(x=>`<div class="desk-rank"><span>${esc(x.name)}</span><div><i style="width:${100*x.count/Math.max(1,...rows.map(v=>v.count))}%"></i></div><b>${x.count} 次</b><small>${pct(x.period_return)}</small></div>`).join('')}
    <small>右列为区间涨跌幅。点击日期查看当日证据。</small>
    ${events.length?`<div class="desk-days">${events.map(v=>`<button data-desk-report="${i}" data-day="${esc(v.date)}" title="${esc(v.summary)}"><b>${esc(d.start.slice(0,4)===d.end.slice(0,4)?v.date.slice(5):v.date)}</b><small>${v.signals.filter(x=>x.hit).length} 个信号</small></button>`).join('')}</div>`:''}
    </section>`:''; 
   const tests=rows.filter(v=>v.backtest?.n);
   return head+`<div class="desk-links">${rows.length?`<button class="secondary" data-desk-report="${i}">${icon('FileText')}研究报告</button><button class="link" data-team="review:${i}">回看分工</button>`:''}
     ${events.length&&d.peak&&t.answer.params?.event===d.peak?`<button class="link" data-prompt="完整复盘 ${esc(d.peak)} 创业板和沪深300的成交量双重差分">复盘 ${esc(d.peak)} · 含事后行情</button>`:''}<button data-desk-book class="link">打开事件库</button>${!d.online&&(!rows.length||d.gaps.length)?'<button data-desk-net class="link">联网设置</button>':''}</div>`+
     (d.start===d.end&&events.length?`<p>${esc(events[0].summary)}</p>`:'')+
     `<details class="desk-extra" ${!rows.length?'open':''}><summary>消息与出处 · ${d.sources.length} 条</summary>
      <p>${esc(d.source_note||'没有匹配的消息。')}</p>${d.sources.map(link).join('')}</details>`+
     (rows.length?`<details class="desk-extra"><summary>历史回测 · 信号后 5 个交易日</summary>
      ${tests.length?table(['标的','信号数','平均收益','普通样本','上涨占比'],tests.map(x=>[esc(x.name),x.backtest.n,pct(x.backtest.mean),pct(x.backtest.baseline),val(x.backtest.win,1)])):'历史不足。'}
      <p>${esc(d.method)}</p><p>历史样本必须在研究开始前走完 5 个交易日。同一标的信号窗口不重叠，普通样本取全部可比起点。</p></details>`:'');
 }
 return {title,groups,online,setup,label,memory,context,map,detail,view,roles};
})();

