'use strict';

// The server owns routing and estimation. Threads retain completed turns locally. Only a bounded context is sent per request.
const team = (() => {
  const root = $('conversation');
  const names = {
    radar: '异动筛查', baseline:'市场基线', did:'双重差分',
    rdit:'时间断点', placebo:'安慰剂检验', forecast:'走势预测'
  };
  const roles = {
    radar:'筛查异常交易日', baseline:'计算收益与回撤', did:'比较两组的前后变化',
    rdit:'估计事件日的跳跃', placebo:'与历史伪事件对照', forecast:'估计次日上涨概率'
  };
  const starter = [
    ['Layers','事件复盘','完整复盘九二四的成交量，为什么两组都放量，双差却为负？'],
    ['Radar','事件发现','2025年7月有没有异常事件'],
    ['BrainCircuit','走势预测','站在 2025-04-07 收盘，预测创业板次日涨跌']
  ];
  const titleFor=k=>eventDesk.title(k)||names[k]||financeSkills.getTitle(k);
  const hasMember=plan=>plan.tasks.some(k=>Object.hasOwn(names,k));
  const hasExtras=plan=>plan?.flow&&plan.tasks.some(k=>!Object.hasOwn(names,k));
  function skillPicker(t){
    if(running)return;
    stopReplay();
    const source=t?.plan?t:latest();
    const last=source?.plan?.flow;
    financeSkills.open(source?.plan?.params||paramsNow(),last,(manual,title)=>{
      fusionChat.clear();personal=false;send(title,source,false,manual);
    },modeButton);
    fusionChat.offer();
  }
  let rounds=[], base=null, selection=null, active=-1, cursor=-1, running=false, controller;
  let draft='', clock=null, handoff=false;
  const buttons=(a, label, glyph='', cls='')=>`<button type="button" data-team="${a}" class="${cls}">${glyph?icon(glyph):''}${label}</button>`;
  const current=()=>rounds[active];
  const latest=()=>handoff ? null : rounds.findLast(t=>!t.fusion&&t.answer&&t.plan&&!t.plan.report&&(
    t.answer.status!=='unavailable'||(hasMember(t.plan)&&!t.plan.tasks.includes('extreme')&&t.steps.some(v=>v.state==='pending'))
  ));
  const baseActive=()=>!!(base&&(handoff||!rounds.length||rounds.at(-1)?.fusion));
  const paramsNow=()=>baseActive()?base:latest()?.plan.params || base || {...config.defaults,event:preset};
  const workbenchContext=()=>{
    if(!base)return '';
    const parts=[config.events?.[base.event]?`${config.events[base.event]}（${base.event}）`:base.event];
    const pair=base.treated?name(base.treated)+' 对 '+name(base.control):base.control?name(base.control):'';
    if(pair)parts.push(pair);
    parts.push(labelFor(base));
    if(base.post)parts.push('双差 '+base.post+' 日');
    if(base.bandwidth)parts.push('带宽 '+base.bandwidth+' 日');
    if(base.direction&&base.direction!=='all')parts.push(base.direction==='up'?'仅上涨':'仅下跌');
    if(base.cutoff)parts.push('筛选前 '+base.cutoff+' 名');
    return parts.filter(Boolean).join(' · ');
  };
  const labelFor=para=>para.outcome==='volume'?'成交量':'收益率';
  const unitFor=para=>para.outcome==='volume'?'对数成交量点':'日对数百分点';
  const ms=x=>Number.isFinite(x)?x.toFixed(1)+' ms':'—';
  function capture(){
    return {rounds:rounds.filter(t=>t.answer||t.message),base,selection,handoff,personal,preset,active};
  }
  function save(){threads.save(capture())}
  const threads=makeThreads({
    busy:()=>running,
    snapshot:()=>({draft,state:capture()}),
    valid:data=>Array.isArray(data?.rounds)&&data.rounds.every(t=>typeof t?.question==='string'&&
      Array.isArray(t.steps)&&(t.fusion?t.answer&&Array.isArray(t.plan?.tasks):t.message||t.plan?.tasks?.every(k=>Object.hasOwn(names,k)||Object.hasOwn(eventDesk.roles,k)||Object.hasOwn(financeSkills.glyph,k)))),
    select(data,text,restoring=false){
      fusionChat.clear();
      stopReplay();
      root.classList.remove('expanded');
      rounds=data?.rounds||[]; base=data?.base||null; selection=data?.selection||null;
      handoff=!!data?.handoff; personal=!!data?.personal; preset=Object.hasOwn(cases,data?.preset)?data.preset:'2024-09-24';
      active=data?.active===-1&&handoff?-1:rounds[data?.active]?data.active:rounds.length-1;
      cursor=-1;draft=text;
      if(!root.hidden&&config){
        render();
        if(!restoring&&innerWidth>880)$('chatInput').focus({preventScroll:true});
      }
    }
  });
  let personal=false, preset='2024-09-24';
  const cases={'2020-02-03':'春节复市','2022-03-16':'金融委会议','2024-09-24':'九二四政策'};
  // Each example is a reading of an existing project table, never a simulated model reply.
  const examples = [
 ["双重差分","九二四后，两个指数都放量，为什么成交量双差为负？","did","2024-09-24","volume"],
 ["方法比较","金融委会议前后，时间断点与双重差分分别衡量什么？","compare","2022-03-16","return"],
 ["工具变量","为什么标普 500 的下跌信号难以识别成交量对收益的因果效应？","iv","2024-09-24","volume"],
 ["稳健性检验","换用上证综指作对照，九二四的成交量双差还显著吗？","check","2024-09-24","volume"]
];
  const dialogStarters=examples.map(row=>row[1]);
  const related=[3,0,1,2];
  function referenceAnswer(index,book) {
    const [label,,topic,day,outcome]=examples[index];
    const data=book.cases[day][outcome];
    const d=data.did.metrics, r=data.rdit.metrics, s=data.placebo.metrics;
    let answer;
    if(topic==='did'){
      answer=`**两组都在放量，沪深 300 的增幅更大。** 双差看的是两组变化相差多少。

以事件前 20 个交易日为基准，比较从 9 月 24 日起的 5 个交易日。

- **创业板指**的日均对数成交量上升 ${fmt(d.treated_change)} 个对数点。
- **沪深 300** 上升 ${fmt(d.control_change)} 个对数点。

按“创业板指减沪深 300”计算，${fmt(d.treated_change)} − ${fmt(d.control_change)} = **${fmt(d.coef)} 个对数点**。负号表示创业板指放量较少，两组的成交量都高于事前。`;
    } else if(topic==='compare'){
      answer=`**沪深 300 在会议前后明显反弹，创业板指相对大盘的变化却很小。** 这两项估计衡量的对象不同。

- **时间断点**关注沪深 300 自身。在会议日前后以 15 个交易日为带宽拟合局部趋势，分界处的日收益跳跃为 **${signed(r.coef)} 个对数百分点**。
- **双重差分**关注两组的相对变化。用事前 20 日与含事件日的 5 日比较，创业板指减沪深 300 的收益双差为 **${signed(d.coef)} 个对数百分点**，95% 置信区间为 [${signed(d.ci_lo)}, ${signed(d.ci_hi)}]。

前者反映市场重估，后者没有给出明显风格分化的证据。两者都还需考虑同期消息的影响。`;
    } else if(topic==='iv'){
      const wald=Object.keys(book.events).sort().map(date=>book.events[date]+' '+fmt(book.cases[date].volume.baseline.metrics.wald,3));
      answer=`**这项工具变量检验有两处限制。**

1. **相关性较弱。** 以开盘前可观察到的标普 500 下跌信号解释相对成交量，三个事件的第一阶段 Wald 统计量都小于 1（${wald.join('、')}）。信号对成交量的解释力不足。
2. **排除限制难以成立。** 海外市场下跌也可能直接改变 A 股的风险定价，收益的变化未必都经过成交量传导。

这些样本可以描述量价的共同变化，尚不足以估计成交量对相对收益的因果效应。`;
    } else {
      answer=`**换用上证综指后，双差仍为负，95% 置信区间包含零。**

| 对照指数 | 成交量双差 | 95% 置信区间 |
| --- | ---: | ---: |
| 沪深 300 | ${signed(d.coef)} | [${signed(d.ci_lo)}, ${signed(d.ci_hi)}] |
| 上证综指 | ${signed(s.other_did)} | [${signed(s.other_lo)}, ${signed(s.other_hi)}] |

两种设定都用创业板指减对照指数，单位为对数成交量点。更换对照后，估计值更接近零。**方向一致，显著性对对照指数的选择敏感。**`;
    }
    return {title:label+' · '+(topic==='iv'?'三个事件':day),answer,reference:index,topic:'reference',actions:[],suggestions:[]};
  }
  function opening(){
    if(personal)return `<div class="greeting discussion">
       <small>EventLens　/　研究助理</small><h1>自由对话</h1>
       <p>选一个问题，查看小组原表中的计算和解释。也可以直接输入问题，接着上一轮结果追问。</p>
       <div class="sample-list question-menu">${dialogStarters.map(q=>`<button data-reference="true" data-prompt="${esc(q)}">${esc(q)} ${icon('ArrowUpRight')}</button>`).join('')}</div></div>`;
    const context=base?esc(base.event+' · '+name(base.control)+' · '+labelFor(base)):'';
    return `<div class="greeting">
      ${base?`<h1>继续研究 ${context}</h1><p>沿用工作台参数，也可以直接更换日期、指标或指数。</p>`:eventStage.markup(preset,cases)}
      <div class="sample-list">${(base?[
        ['ChartLine','解释结果','这次双差怎么算的？'],['FlaskConical','检验结论','这个结论稳健吗？'],['BrainCircuit','回到当时','预测那天之后的次日涨跌']
      ]:starter.map(([g,l,q])=>[g,l,l==='事件复盘'&&preset!=='2024-09-24'?'完整复盘'+cases[preset]+'，比较创业板和沪深300的成交量':q])).map(([g,l,q])=>`<button data-prompt="${esc(q)}"><small>${icon(g)}${l}</small><strong>${esc(q)}</strong>${icon('ChevronRight')}</button>`).join('')}</div>
      ${base?'':`<div class="team-shortcuts"><button data-prompt="介绍你的功能">使用说明</button><button data-prompt="九二四的双差和断点为什么方向相反？">双差与断点为何相反</button><button data-prompt="三次事件的工具变量有效吗？">工具变量有效吗</button></div>`}
      </div>`;
  }
  function chooseMode(free) {
    if(running)return;
    if(free)fusionChat.clear();
    personal=free;
    threads.save(capture(),false);
    stopReplay();renderFeed();graph();
    $('chatInput').focus({preventScroll:true});
  }
  function context(plan){
    if(plan.desk)return eventDesk.context(plan.desk);
    const x=plan.params;
    if(plan.flow&&!hasMember(plan))return financeSkills.context(plan);
    if (plan.report) return '原报告 · 事后复盘 · '+plan.report.days.map(d=>config.events[d]).join(' / ')+(['iv','event'].includes(plan.report.topic)?'':' · '+labelFor(x));
    const parts=[x.event, name(x.control)];
    if(plan.tasks.some(k=>['did','baseline','rdit'].includes(k))){
      if(plan.tasks.includes('did')||plan.tasks.includes('baseline')) parts[1]=name(x.treated)+' 对 '+name(x.control);
      if(plan.tasks.includes('did')||plan.tasks.includes('rdit')) parts.push(labelFor(x));
      if(plan.tasks.includes('did')) parts.push('双差 '+x.post+' 日');
      if(plan.tasks.includes('rdit')) parts.push('带宽 '+x.bandwidth+' 日');
      if(plan.as_of!==x.event) parts.push('截至 '+plan.as_of);
    }
    if(hasExtras(plan)){
      const more=financeSkills.context(plan);
      if(more)parts.push(more);
    }
    return parts.join('  ·  ');
  }
  function evidence(t,k){
    return t.steps.find(v=>v.key===k&&v.state==='done')?.evidence;
  }
  function graphic(t,i){
    if(t.answer?.desk)return eventDesk.view(t,i);
    if (t.plan.report) {
      const keys=t.plan.tasks;
      const files = [...new Set(keys.flatMap(key=>evidence(t,key)?.params?.source||[]))];
      return `<div class="paper-evidence"><div class="paper-tags">${keys.map(key=>`<button data-detail="${i}:${esc(key)}">${icon(agency[key][0])}${esc(evidence(t,key)?.params?.report||names[key])}${icon('ChevronRight')}</button>`).join('')}</div>
       <details><summary>数据出处 · ${files.length} 张原表</summary>${files.map(f=>`<div>${esc(f)}</div>`).join('')}</details></div>`;
    }
    const x=t.plan.params;
    const d=evidence(t,'did')?.metrics, f=evidence(t,'forecast')?.metrics;
    if(d){
      const changes=[['treated',d.treated_post-d.treated_pre],['control',d.control_post-d.control_pre]];
      const max=Math.max(...changes.map(([,v])=>Math.abs(v)),.01);
      const negative=changes.some(([,v])=>v<0);
      return `<button class="mini-evidence" data-detail="${i}:did">
        <span class="row mini-title"><b>日均${labelFor(x)}的前后变化</b><small>${unitFor(x)}</small>${icon('ChartColumnIncreasing')}</span>
        ${changes.map(([side,v])=>`<span class="difference"><span>${esc(name(x[side]))}</span><span class="track ${negative?'with-neg':''}"><i style="left:${negative?(v<0?50-50*Math.abs(v)/max:50):0}%;width:${(negative?50:100)*Math.abs(v)/max}%"></i></span><b>${signed(v)}</b></span>`).join('')}
        <span class="diff-total"><span>双差 · ${esc(name(x.treated))}减${esc(name(x.control))}</span><b>${signed(d.coef)}</b></span>
      </button>`;
    }
    if(f && t.plan.intent==='future' && t.plan.forecast_focus){
      const coverage = t.plan.forecast_focus==='range';
      const n=coverage?f.n_test_5d:f.n_test;
      const entries=coverage?[['低于下界',f.below_5d],['区间以内',f.inside_5d],['超过上界',f.above_5d]]:
        [['模型判对',f.both_right+f.model_only],['基准判对',f.both_right+f.base_only]];
      return `<button class="mini-evidence" data-team="audit:${i}"><span class="mini-title"><b>${coverage?'五日区间':'次日方向'}</b><small>核对历史记录</small>${icon('ChevronRight')}</span>
        ${entries.map(([label,count])=>`<span class="difference"><span>${label}</span><span class="track"><i style="width:${pct(count/n)}"></i></span><b>${count} / ${n}</b></span>`).join('')}</button>`;
    }
    if(f && t.plan.intent==='future'){
      return `<button class="mini-evidence" data-detail="${i}:forecast"><span class="mini-title"><b>次日上涨概率</b><small>按 50% 划分方向</small></span>
       <span class="difference"><span>模型预测</span><span class="track with-neg"><i style="width:${pct(f.up_probability)}"></i></span><b>${pct(f.up_probability,2)}</b></span>
       <span class="difference"><span>历史频率</span><span class="track with-neg"><i style="width:${pct(f.base_probability)}"></i></span><b>${pct(f.base_probability,2)}</b></span></button>`;
    }
    return '';
  }
  function modeTitle(plan){
    if(plan.desk)return plan.lead_api?.status==='ok'?plan.lead_api.label+' · 三组协作':'三组协作 · 本地调度';
    if(plan.flow)return plan.flow.engine;
    if (plan.report) return '查阅原表';
    const lead=plan.lead_api;
    return lead?.status==='ok' ? lead.label+' 分派' : lead ? '主 Agent 已回退' : plan.mode==='LLM'?'模型分派':'本地分派';
  }
  function apiDetails(t){
    if(!t?.plan)return '';
    const lead=t.plan.lead_api;
    const steps=t.steps.filter(v=>v.state==='done' && v.api);
    const called=[lead,t.answer?.review,...steps.map(v=>v.api)].filter(Boolean);
    const unused=Object.keys(t.plan.member_models||{}).filter(k=>!steps.some(v=>v.key===k));
    if(!called.length && !unused.length)return '';
    const successful=called.filter(v=>v.status==='ok').length;
    const row=(title,api,note)=>`<div class="model-line">
      <div><b>${esc(title)}</b> <span>${esc(api.label)} · ${esc(api.model)}</span> <small>${ms(api.ms)}</small></div>
      ${api.status==='ok'?formatAssistantAnswer(note):`<p class="model-warning">${esc((api.reason||'服务未响应')+'，已采用本地结果。')}</p>`}</div>`;
    return `<details class="model-notes" ${called.length>successful?'open':''}><summary>API 记录与解读 · ${successful} 次成功${successful<called.length?' · '+(called.length-successful)+' 次回退':''}${unused.length?' · '+unused.length+' 项跳过':''}</summary>
      ${lead?row('主 Agent',lead,'模型选择任务，本地核对研究参数。'):''}
      ${lead?.skipped?.length?`<p>主模型还建议了${esc(lead.skipped.map(titleFor).join('、'))}。本轮没有找到对应的独立需求，已跳过。可以在「金融 Skill」中手动添加。</p>`:''}
      ${t.answer?.review?row('主 Agent · 复核',t.answer.review,t.answer.interpretation||'检查本轮摘要与任务覆盖范围。'):''}
      ${steps.map(v=>row(names[v.key],v.api,v.interpretation)).join('')}
      ${unused.length?`<p>数据未齐，跳过${unused.map(k=>names[k]).join('、')}的 API 请求。</p>`:''}
      <small>模型解读仅供参考。简报和数值均以本地计算为准。</small></details>`;
  }
  function modeButton(){
    const el=$('chatMode');
    if(!el)return;
    const on=modelSettings.count()>0;
    const hint=$('dialogueHint');
    const provider=modelSettings.leadName();
    const rules=financeSkills.opts.mode==='rules';
    if(hint)hint.textContent=rules&&!personal?'离线规则 · 数据截至 '+config.dates.at(-1):
      provider&&!rules?provider+' · 发送问题、参数与近 3 轮摘要'+(financeSkills.opts.review?' · 含复核':''):
      config.local_chat?'本机千问 1.5B · '+(personal?'本机对话':'自动规划 · 数据截至 '+config.dates.at(-1)):
      personal?'请在 API 设置中启用主 Agent':'离线规则 · 可手动组合工具';
    if($('skillButton'))$('skillButton').disabled=running;
    el.innerHTML=icon(on?'Sparkles':'SlidersHorizontal')+esc(modelSettings.label());
    el.classList.toggle('online',on);
    el.title='为主 Agent 和六个成员分别选择模型';
    if(hint&&!personal&&(!handoff||fusionChat.forced())&&fusionChat.route($('chatInput')?.value||'',handoff?null:rounds.at(-1))){
      const cfg=fusionChat.settings();
      hint.textContent='自主研究 · '+cfg.label+(cfg.payload.engine==='rules'?' · 本地计算':' · 可分轮调用模型');
    }
  }
  function configure(key='lead'){
    if(running){notice('本轮完成后即可修改 API 设置。');return}
    stopReplay();
    modelSettings.open((dialogue=false)=>{
      if((key!=='data'||dialogue)&&(modelSettings.leadName()||fusionChat.settings().preferred))financeSkills.opts.mode='auto';
      sourceButton();modeButton();
      if(dialogue)chooseMode(true);
    },personal&&key==='all'?'lead':key);
  }
  function transcript(t,i){
    if(t.fusion)return fusionChat.transcript(t,i,buttons);
    const a=t.answer, plan=t.plan;
    const points=a?.points||[];
    const links=plan?.desk?'':plan?.report&&a ? `<div class="answer-tools">
      ${buttons('book:'+i,'核对原研究','BookOpen','secondary')}
      ${buttons('review:'+i,'回看分工','Workflow','link')}
      ${buttons('export:'+i,'下载记录','Download','link')}</div>` : plan&&a ? `<div class="answer-tools">
      ${hasExtras(plan)&&!hasMember(plan)?buttons('picker:'+i,'调整方案','SlidersHorizontal','secondary'):buttons('open:'+i,plan.params.view==='predict'?'打开预测实验室':plan.params.view==='radar'?'打开异动雷达':'查看完整图表','ChartSpline','secondary')}
      ${['future','joint'].includes(plan.intent)&&t.steps.some(v=>v.explanation)?buttons('sense:'+i,'拆解概率','SlidersHorizontal','link'):''}
      ${buttons('review:'+i,'回看分工','Workflow','link')}
      ${buttons('note:'+i,'简报','FileText','link')}
    </div>` : '';
    return `<article class="turn" data-turn="${i}">
      ${t.handoff?'<div class="context-line">已从工作台带入新参数</div>':''}
      <div class="user-q"><button type="button" title="把问题放回输入框修改" aria-label="编辑这个问题" data-team="edit:${i}">修改</button><span>${esc(t.question)}</span></div>
      <div class="reply-label"><span class="lead-icon">${icon(t.message?.topic==='reference'?'BookOpen':'Bot')}</span><b>${t.message?.topic==='reference'?'原表解读':'主 Agent'}</b><small>${plan?esc(plan.title)+' · '+esc(modeTitle(plan)):t.retryable?'本轮未完成':t.message?esc(t.message.title||'使用说明'):t.freeChat?'自由对话':'解析问题中…'}</small>${plan&&a?`<button data-team="focus:${i}" title="在协作图中查看这一轮">${icon('Network')} ${plan.tasks.length} 项任务</button>`:''}</div>
      <div class="answer-body">
      ${plan?`<div class="turn-context">${esc(context(plan))}</div>`:''}
      ${plan?.reason?`<div class="model-status">${esc(plan.reason)}</div>`:''}
      ${a?`<p class="main-answer">${esc(a.headline)}</p>
        ${financeSkills.limits(a)}
        ${graphic(t,i)}
        ${a.paragraphs.map(x=>`<p>${esc(x)}</p>`).join('')}
        ${points.length?`<div class="chat-points">${points.map(v=>`<button data-prompt="复盘 ${esc(v.date)}" data-candidate="${esc(v.date)}" data-parent="${i}">${esc(v.date)} ${change(v.value)}</button>`).join('')}</div>`:''}
        ${a.risks.length?`<p class="caution">${icon('Info')}<span>${esc(a.risks.join(''))}</span></p>`:''}
        ${financeSkills.render(t,i)}
        ${apiDetails(t)}
        ${!plan?.desk&&a?.status!=='unavailable'&&t.steps.some(s=>s.evidence)&&!plan.report?.days?.[1]?'<button class="link desk-legacy-report" data-desk-report="'+i+'">查看研究报告</button>':''}
        ${links}`:t.message?`${guideAnswer(t.message)}${['unavailable','clarify','error'].includes(t.message.topic)?buttons('picker','选择工具','Layers','secondary pad'):t.message.topic==='reference'&&examples[t.message.reference]?`<div class="answer-tools">${buttons('reference:'+i,'核对原表','BookOpen','secondary')}${buttons('more-questions','其他研究问题','ChevronRight','link')}</div>`:''}${t.retryable?buttons('retry:'+i,'按本次条件本地重试','RefreshCw','secondary'):''}`:`<p class="live-msg">${plan?'正在调用分析工具，右侧显示实际进度。':t.readTable?'正在读取小组研究原表…':t.freeChat?(t.waitForLead?'正在等待主模型回答…':'本机千问正在回答，首次加载可能需要十几秒…'):t.waitForLead?'主模型正在读取需求并选择工具…':'正在确定需要的日期、指数和方法…'}</p>`}
      </div>
    </article>`;
  }
  function syncComposer() {
    const input=$('chatInput'), btn=$('chatSend');
    if(!input||!btn||running)return;
    $('fresh').disabled=running;
    const filled=!!input.value.trim();
    btn.innerHTML=icon('ArrowUpRight')+(filled?'发送':'发送示例');
    btn.title=filled?'发送研究问题':'直接发送「'+input.placeholder+'」';
    btn.setAttribute('aria-label',filled?'发送':'发送示例');
    $('fillExample').hidden=filled;
  }
  function editQuestion(value){
    if(running)return;
    const field=$('chatInput');
    draft=field.value=value;
    syncComposer();modeButton();
    field.focus();
    field.setSelectionRange(value.length,value.length);
  }
  function renderFeed(scroll=true){
    $('turns').innerHTML=rounds.length?rounds.map(transcript).join('')+(handoff&&!running&&active<0?opening():''):opening();
    eventStage.bind(preset);
    root.classList.toggle('talking',personal);
    $('freeChat').setAttribute('aria-pressed',String(personal));
    $('studyChat').setAttribute('aria-pressed',String(!personal));
    $('studyChat').disabled=running;
    $('chatInput').maxLength=1200;
    const box=$('turns');
    const showMore=()=>{$('moreReply').hidden=!rounds.length||handoff||box.scrollHeight-box.clientHeight-box.scrollTop<26};
    box.onscroll=showMore;
    requestAnimationFrame(showMore);
    fusionChat.banner(running);
    const latestTurn=rounds.at(-1);
    const hints=personal||(handoff&&active<0)?[]:((latestTurn?.answer||latestTurn?.message)?.suggestions||[]);
    $('follow').innerHTML=hints.map(q=>`<button type="button" data-prompt="${esc(q)}">${esc(q)}</button>`).join('');
    $('follow').hidden=!hints.length;
    const x=paramsNow();
    $('contextButton').innerHTML='<span>'+(!base&&!latest()?'默认 · ':'沿用 · ')+esc(x.event)+'</span><span>'+esc(name(x.control))+'</span>';
    const lastDesk=latestTurn?.answer?.desk;
    if(lastDesk?.start)$('contextButton').textContent=lastDesk.start===lastDesk.end?lastDesk.start:'沿用研究区间';
    if(!personal&&(fusionChat.forced()||!handoff&&latestTurn?.fusion))$('contextButton').textContent='研究方式';
    const waiting=latestTurn?.message?.topic==='clarify';
    const answerFor=latestTurn?.message?.answer||'';
    const missingExample=answerFor.includes('对照')?'上证综指':answerFor.includes('指数')?'沪深300和创业板指':answerFor.includes('区间')?'2024-01-02 至 2024-12-31':'2024-09-24';
    const example=waiting?missingExample:personal?(latestTurn?.answer?'这项结论依赖哪些识别假设？':latestTurn?.message?.topic==='chat'?'这项分析有哪些局限？':dialogStarters[related[latestTurn?.message?.reference]??0]):hints[0] || (base||latest()?'完整复盘这一天':'完整复盘'+cases[preset]+'的成交量');
    $('chatInput').placeholder=!personal&&!handoff&&latestTurn?.fusion?(hints[0]||'请说明本次研究的数据来源和适用范围'):example;
    $('fillExample').hidden=running;
    $('fresh').disabled=running;
    $('chatSend').classList.toggle('stop',running);
    $('chatSend').type=running?'button':'submit';
    if(running){
      $('chatSend').innerHTML=icon('X')+'停止';
      $('chatSend').title='停止本轮';
      $('chatSend').setAttribute('aria-label','停止');
    } else syncComposer();
    $('freeChat').disabled=running;
    $('chatInput').disabled=running;
    $('chatMode').disabled=running;
    sourceButton();
    modeButton();
    if(scroll){
      const el=$('turns');
      el.scrollTop=el.lastElementChild?.offsetTop || 0;
      showMore();
    }
  }
  function sourceButton(){
    eventDesk.label($('netSource'));
    if(fusionChat.hasFile()){
      $('netSource').textContent='附件模式';
      $('netSource').setAttribute('aria-pressed','false');
      $('netSource').title='附件模式关闭联网取数，清除附件即可恢复。';
    }
    $('netSource').disabled=running||fusionChat.hasFile();
  }
  function timeline(t){
    if(t?.fusion)return [...t.steps,...(t.answer?[{state:'answer',summary:t.answer.headline,title:fusionChat.statuses[t.answer.status]}]:[])];
    if(!t?.plan)return [];
    return [{state:'plan',at:t.plan.at},...t.steps,...(t.answer?[{state:'answer',at:t.answer.at}]:[])];
  }
  function stateAt(t,idx){
    const timelineItems=timeline(t);
    const position=idx<0?timelineItems.length-1:Math.min(idx,timelineItems.length-1);
    const states={};
    for(const v of timelineItems.slice(0,position+1)){
      if(v.key)states[v.key]=v;
    }
    return {states,position,entries:timelineItems,step:timelineItems[position]};
  }
  const phase={start:'开始',interpreting:'API 解读',done:'完成',pending:'数据不足',plan:'分派任务',answer:'汇总答复'};
  function graph(){
    if(!$('taskMap'))return;
    const t=current(), plan=t?.plan, tasks=plan?.tasks||[];
    const {states,position,entries,step={}}=stateAt(t,cursor);
    const count=Object.values(states).filter(x=>x.state==='done').length;
    const pending=Object.values(states).filter(x=>x.state==='pending').length;
    const replay=cursor>=0;
    $('teamMap').classList.toggle('in-review',replay);
    $('teamMap').classList.toggle('has-plan',!!plan);
    const status = !t?'待命':t.answer?.status==='partial'&&!replay?'部分完成':t.answer?.status==='unavailable'&&!replay?'条件不足':t.retryable?'未完成':t.message?(t.message.topic==='clarify'?'待补充':t.message.topic==='unavailable'?'超出范围':t.message.topic==='error'?'未完成':t.message.topic?'已回答':'等待补充'):step?.state==='answer'?'汇总完成':plan?'执行中':t.waitForLead?'API 分派中':'读题中';
    $('workStatus').innerHTML=plan?`<span class="work-pill">${replay?(clock?'回放中':'回放')+' · '+count+'/'+tasks.length:count+' / '+tasks.length+' 完成'}</span>`:`<span class="fine">总调度 · 3 组</span>`;
    if(t?.fusion&&!tasks.length)$('workStatus').textContent=t.answer?fusionChat.statuses[t.answer.status]||'未完成':'准备中';
    $('taskMap').innerHTML=t?.fusion?fusionChat.map(t,states,step,replay):eventDesk.map(t,states,step,replay)+(plan?.flow&&!replay?financeSkills.preview(t):'');
    let body='';
    if(!plan){
      body=`<div class="guide"><h3>${icon('MousePointerClick')} ${t?.message?.topic?'主 Agent 已答复':'任务分工'}</h3><p>${t?.message?.topic?'本轮没有重新计算行情。点选成员，可以查看分析方法和示例。':'输入时间或事件名称。三组依次交接，组内任务可并行。点击节点查看职责。'}</p></div>`;
    }else{
      const caption=t.fusion?[step.title,fusionChat.states[step.state]].filter(Boolean).join(' · '):step.key?titleFor(step.key)+' · '+phase[step.state]:phase[step.state];
      const detail=t.fusion?(step.summary||'正在等待服务端返回执行记录。'):step.state==='answer'?('收到 '+count+' 份结果'+(pending?'，还有 '+pending+' 项等待数据':'')+'。点选节点查看证据。'):step.state==='plan'?(plan.desk?'先定位事件与行情，再比较量价，最后检验历史样本。':'已派给 '+tasks.map(titleFor).join('、')+'。'):(step.summary||agency[step.key]?.[2]||financeSkills.meta(step.key)?.summary||'').replace(/^(\d+)\s*\/\s*(\d+)\s*≥\s*本次$/, '$2 次伪事件中，有 $1 次达到本次幅度。');
      body=`<div class="log-preview">
      <div class="line"><h3>${icon(replay?'CirclePlay':'ListChecks')}${replay?esc(caption):'第 '+(active+1)+' 轮 · '+esc(plan.title)}</h3><small>${ms(step.at)}</small></div>
      <p>${esc(detail)}</p>
      ${t.answer&&(!t.fusion||t.steps.length)?replay?`<div class="play-track"><input aria-label="回看进度" id="playhead" type="range" min="0" max="${entries.length-1}" value="${position}"><small>${position+1}/${entries.length}</small></div><div class="line review-controls"><button data-team="prev" ${position===0?'disabled':''}>上一步</button><button data-team="next" ${position===entries.length-1?'disabled':''}>下一步</button>${buttons('auto',clock?'暂停':'播放',clock?'Pause':'Play')}${buttons('end-review','结束回看','X')}</div>`:
       `<div class="row">${buttons('begin','逐步回看','CirclePlay','secondary')}${buttons('log','执行日志','SquareTerminal','plain')}${t.fusion?(window.fusionWorkbench?.canOpen(t.answer)?buttons('fusion-work:'+active,'工作台复核','ChartSpline','link'):''):plan.desk?(t.answer.desk.series.length?'<button class="link" data-desk-report="'+active+'">研究报告</button>':''):hasExtras(plan)?buttons('picker:'+active,'调整方案','Layers','link'):plan.report?buttons('book:'+active,'看原表','BookOpen','link'):buttons('open:'+active,plan.params.view==='predict'?'看预测':plan.params.view==='radar'?'看雷达':'看图表','ChartSpline','link')}</div>`:''}
      </div>`;
    }
    // Keep the range element attached during scrubbing and keyboard stepping.
    const bottom=$('flowBottom'), playhead=$('playhead');
    if(playhead&&replay&&t?.answer&&plan){
      const next=document.createElement('template');
      next.innerHTML=body;
      const updated=next.content;
      for(const selector of ['.log-preview>.line:first-child','.log-preview>p','.play-track small']){
        const part=updated.querySelector(selector);
        if(part)bottom.querySelector(selector).innerHTML=part.innerHTML;
      }
      playhead.max=String(entries.length-1);
      if(Number(playhead.value)!==position)playhead.value=String(position);
      for(const button of updated.querySelectorAll('.review-controls button')){
        const live=bottom.querySelector('[data-team="'+button.dataset.team+'"]');
        if(!live)continue;
        live.disabled=button.disabled;
        if(live.innerHTML!==button.innerHTML)live.innerHTML=button.innerHTML;
      }
    }else bottom.innerHTML=body;
    window.renderConstellation?.();
    if(root.classList.contains('expanded')){
      const events=entries.map((event,i)=>{
        const tag=t.fusion?event.title:event.key?titleFor(event.key):'主 Agent';
        const title=t.fusion?(fusionChat.states[event.state]||'研究答复'):event.state==='plan'?'分派任务':event.state==='answer'?'汇总答复':phase[event.state];
        const detail=event.key?(event.summary||roles[event.key]||financeSkills.meta(event.key)?.summary||''):'';
        return `<button data-team="seek:${i}" class="${i===position?'now':i<position?'past':'later'}" ${running?'disabled':''}>
          <i></i><span><b>${esc(tag)} · ${esc(title)}</b>${detail&&i<=position?`<small>${esc(detail)}</small>`:''}</span><time>${ms(event.at)}</time></button>`;
      }).join('');
      $('stageRail').innerHTML=plan?`<div class="rail-heading"><small>${replay?'记录回放':'执行顺序'}</small><b>${esc(t.question)}</b></div><div class="trace-list">${events}</div>`:
        `<div class="rail-heading"><small>分析分工</small><b>选择节点查看方法和示例</b></div><div class="trace-list overview">${Object.entries(names).map(([key,title])=>`<button data-node="${key}">${icon(agency[key][0])}<span><b>${title}</b><small>${roles[key]}</small></span>${icon('ChevronRight')}</button>`).join('')}</div>`;
      const currentStep=$('stageRail').querySelector('.now');
      if(currentStep){const box=currentStep.parentElement;box.scrollTop=Math.max(0,currentStep.offsetTop-box.clientHeight/2+currentStep.clientHeight/2)}
    }
    $('showMap').innerHTML=icon('Workflow')+(plan?'协作进度 '+count+'/'+tasks.length:'查看协作图');
  }
  function render(){
    root.innerHTML=`${threads.shell()}<div class="chat-side">
      <div class="chat-head"><button id="threadToggle" type="button" data-thread="toggle" aria-controls="threads" aria-label="历史对话">${icon("PanelLeft")}</button><div class="chat-tabs" role="group" aria-label="对话方式"><button id="studyChat" data-team="study">研究分析</button><button id="freeChat" data-team="talk">自由对话</button></div><div class="row"><button id="moreReply" data-team="more" hidden type="button">查看下文 ${icon('ChevronDown')}</button><button type="button" data-team="mobile" id="showMap"></button><button type="button" class="plain" id="fresh" data-team="fresh">${icon('Plus')}新对话</button></div></div>
      <div id="turns" role="log" aria-label="研究对话内容" tabindex="0"></div>
      <div class="compose-area">
        <div id="follow"></div>
        <form id="chatForm">
          <div class="input-shell"><textarea id="chatInput" maxlength="200" rows="2" aria-label="向主 Agent 提问" aria-describedby="composeHelp"></textarea>
          <button type="button" data-team="fill" id="fillExample" title="把示例填入输入框，修改后再发送">填入</button></div>
          <div class="compose-foot"><button id="chatMode" type="button" data-team="mode"></button><button id="skillButton" type="button" data-team="picker">${icon("Layers")}金融 Skill</button><button type="button" id="netSource" data-desk-net></button><button id="contextButton" type="button" data-team="context"></button><button id="chatSend" class="primary" type="submit"></button></div>
        </form>
        <div class="source-line" id="composeHelp"><small id="dialogueHint"></small><span>回车发送，Shift + 回车换行</span></div>
      </div>
    </div>
    <aside class="map-side" id="teamMap">
      <div class="chat-head"><h2>${icon('Network')} Agent 协作</h2><div id="workStatus"></div><button id="flowZoom" type="button" data-team="zoom" title="展开协作图" aria-label="展开协作图">${icon('ScanLine')}</button></div>
      <div id="taskMap"></div><div id="stageRail"></div>
      <div id="flowBottom"></div>
      <button type="button" data-team="return" class="map-back">${icon('BotMessageSquare')}返回对话</button>
    </aside>`;
    threads.update();
    eventDesk.label($('netSource'));
    $('chatInput').value=draft;
    $('chatInput').oninput=e=>{draft=e.target.value;syncComposer();modeButton()};
    $('chatForm').onsubmit=e=>{e.preventDefault(); if(!running) send($('chatInput').value.trim()||$('chatInput').placeholder,null,false,null,!$('chatInput').value.trim())};
    $('chatSend').onclick=e=>{if(running){ e.preventDefault(); controller?.abort() }};
    $('chatInput').onkeydown=e=>{
      if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
        e.preventDefault(); if(!e.repeat) $('chatForm').requestSubmit();
      }
    };
    renderFeed();
    graph();
  }
  function cancelNavigation(){
    ++seq;
    clearError();
    document.body.classList.remove('busy');
    resetQuestionBar();
    history.replaceState(null,'','#chat');
  }
  function open(params,sel,question=''){
    if(params&&running) {notice('这轮分析还在进行，请稍候。');return}
    cancelNavigation();
    if(!root.hidden&&!params){window.scrollTo(0,0);return}
    stopReplay();root.classList.remove('expanded');
    if(params){
      personal=false;
      fusionChat.clear();base={...params}; selection=sel; handoff=true; active=-1; draft=question; save();
    }
    $('panel').close();
    $('workspace').hidden=true;
    root.hidden=false;
    cursor=-1;
    document.body.classList.add('in-chat');
    document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',b.hasAttribute('data-go-chat')));
    render();
    window.scrollTo(0,0);
  }
  async function sendResearch(question){
    const previous=handoff?null:rounds.at(-1);
    const context=handoff&&base?workbenchContext():'';
    const t={question,fusion:true,steps:[],plan:{title:'自主研究',tasks:[]}};
    if(handoff)t.handoff=true;
    if(context)t.workbench=context;
    stopReplay();
    running=true;cursor=-1;
    draft='';$('chatInput').value='';
    controller=new AbortController();
    rounds.push(t);active=rounds.length-1;
    renderFeed();graph();
    try{
      await fusionChat.request(t,previous,controller,detail=>{
        if($('fusionProgress'))$('fusionProgress').textContent=detail;
        graph();
      },context);
    }catch{
      t.answer={status:'error',headline:'无法启动研究，请检查模型和金融数据设置。'};
    }finally{
      running=false;controller=null;
      if(t.answer.status!=='error'&&t.answer.status!=='cancelled')handoff=false;
      save();renderFeed();graph();
      if(!root.hidden&&t.steps.length>1&&t.answer.status==='complete'&&document.documentElement.classList.contains('presenting')&&innerWidth>880&&!$('panel').open){
        cursor=0;playback();
      }
      if(!root.hidden&&innerWidth>880&&!$('panel').open)$('chatInput').focus({preventScroll:true});
    }
  }
  async function send(q,parent,retry=false,manual=null,example=false,original=false){
    const question=q.trim();
    if(root.classList.contains('expanded'))zoom(false);
    if(running||root.hidden)return;
    if(question.length>1200){notice('本轮最多输入 1200 字');return}
    if(!question){ notice('请先输入研究问题'); $('chatInput').focus(); return }
    if(fusionChat.secret(question)){notice('请从问题中移除密钥，并在 API 设置中填写。');return}
    cancelNavigation();
    await modelSettings.ready;
    if(running||root.hidden)return;
    const recent=handoff?null:rounds.at(-1);
    const starterIndex=dialogStarters.indexOf(question);
    if(!original&&!manual&&!retry&&!personal&&!parent&&(!handoff||fusionChat.forced())&&(!example||recent?.fusion||fusionChat.forced())&&starterIndex<0&&fusionChat.route(question,recent)){
      return sendResearch(question);
    }
    const prior=parent?.plan?parent:latest();
    const startParams=prior?.plan?.params || paramsNow();
    // A manual local retry, replay or export never reuses a paid configuration.
    const freeChat=manual?false:retry?!!parent?.freeChat:personal;
    const reference=freeChat&&starterIndex>=0?starterIndex:-1;
    // Reading the original tables does not consume a one-shot API setting.
    const settings=financeSkills.opts;
    const models=retry||manual||(!freeChat&&settings.mode==='rules')?{}:modelSettings.take(freeChat);

    const last=!parent&&!handoff?rounds.at(-1):null;
    const paper=last?.plan?.report;
    const topic=parent?.topic||(paper ? ['paper',paper.topic,paper.day,paper.outcome].join('/') : last?.message?.topic);
    const handoffIndex=rounds.findLastIndex(t=>t.handoff);
    const history=parent||(handoff&&active<0)?[]:rounds.slice(Math.max(0,handoffIndex)).filter(v=>!v.upload&&!v.retryable&&!v.plan?.tasks?.includes('fundamentals')&&(v.answer||v.message?.topic&&!['error','setup'].includes(v.message.topic))).slice(-4).map(v=>[v.question.slice(0,400),(v.message?.answer||[v.answer?.headline,...(v.answer?.paragraphs||[])].join(' ')).slice(0,400)]);
    const prev=prior?.plan?.flow||(prior?.plan?.tasks?{steps:prior.plan.tasks,args:{}}:null);
    const memory=prev?{steps:prev.steps,args:prev.args,pending:prev.pending}:{};
    if(memory.args){
      const {profit,revenue,equity,...conditions}=memory.args;
      memory.args=conditions;
    }
    if(last?.message?.topic==='clarify'){
      const pending=[];
      for(let i=rounds.length-1;i>=0&&rounds[i].message?.topic==='clarify'&&pending.length<3;i--)pending.unshift(rounds[i].question);
      memory.pending=pending.join(' ').slice(0,300);
    }
    const skills=manual?{mode:'manual',steps:manual.steps,args:manual.args,replayLimits:retry?manual.gaps:undefined}:
      {mode:retry?(config.local_chat?'auto':'rules'):settings.mode,fromPanel:!!(base||handoff),review:!!models.lead&&settings.review,memory};
    const previousScan=prior?.answer?.desk;
    const follow=previousScan?.events?.length&&!manual&&!retry&&!freeChat;
    const pick=follow&&/^(?:请|帮我|选择|选出|看看|分析|其中|最强的|上面|找出|那|的|这几天里)*(?:异常程度最高|异常最强|最异常|最极端|最剧烈)(?:的|那|一|天|日|交易|是哪|[？?。])*$/.test(question);
    const study=follow&&previousScan.peak===startParams.event&&/双差|差分|断点|安慰剂|DID|RDiT/i.test(question)&&!/截至|截止|只看|当天|当日|事前|第.{1,3}日|20\d\d|九二四|春节|金融委|什么是|解释/.test(question);
    const payload={question:pick&&!models.lead?'最强':question,online:!manual&&!retry&&eventDesk.online(),discovery:eventDesk.memory(last||parent),topic,history,freeChat,params:startParams,intent:prior?.plan?.intent,selected:!!(prior?.plan?.selected||(!prior&&selection)),model:false,models,skills};
    stopReplay();
    const t={question,steps:[], input:{question:payload.question,freeChat,topic,plan:{params:startParams,intent:payload.intent,selected:payload.selected,flow:memory},selection:prior?.selection||(!prior?selection:null)}};
    const remember=()=>{
      if(!t.input)return;
      t.input.question=payload.question;
      t.input.plan.params=t.plan?.params||payload.params;
      t.input.plan.intent=t.plan?.intent||payload.intent;
      t.input.plan.selected=!!(t.plan?.selected||payload.selected);
      t.input.selection=t.selection||t.input.selection;
    };
    if(study){
      payload.params={...startParams,stage:19};
      notice('历史复盘 · '+startParams.event+' 起使用至第 20 个收盘的数据');
    }
    remember();
    if(models.lead)t.waitForLead=true;
    t.freeChat=freeChat;
    t.readTable=reference>=0;
    if(handoff && active<0 && startParams===base)t.handoff=true;
    running=true; cursor=-1;
    if(!retry){ draft=''; $('chatInput').value=''; }
    controller=new AbortController();
    rounds.push(t);
    active=rounds.length-1;
    renderFeed(); graph();
    let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;controller?.abort()},Object.keys(models).length?(skills.review?78000:56000):42000);
    try{
      if(reference>=0&&!models.lead){
        const source=await fetch('/api/research',{signal:controller.signal,redirect:'error'});
        if(!source.ok)throw Error();
        t.message=referenceAnswer(reference,await source.json());
        return;
      }
      const response=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:controller.signal,redirect:'error'});
      if(!response.ok && [400,403].includes(response.status)){
        const problem=await response.json();
        t.message={answer:(problem.error||'配置无效。')+'请检查 API 设置，或改用本地模式。',suggestions:[]};
        t.retryable=true;
        return;
      }
      if(!response.ok||!response.body)throw Error();
      const reader=response.body.getReader();
      const decoder=new TextDecoder();
      let buffer='';
      while(true){
        const data=await reader.read();
        buffer+=decoder.decode(data.value||new Uint8Array(),{stream:!data.done});
        const lines=buffer.split('\n');
        buffer=lines.pop();
        for(const line of lines){
          if(!line.trim())continue;
          const event=JSON.parse(line);
          if(event.type==='plan'){t.plan=event; if(event.desk&&personal){personal=false;t.freeChat=false;} t.selection=event.desk?null:event.selection||(event.selected?(prior?.selection||selection):null); remember(); renderFeed()}
          if(event.type==='step')t.steps.push(event);
          if(event.type==='answer'){
            t.answer=event;
            if(event.desk){
              t.plan.params=event.params;t.plan.as_of=event.as_of;
              const {events,series,notes,gaps,sources,method,...scope}=event.desk;
              t.plan.desk=scope;
            }
            if(t.plan?.flow){
              t.plan.params=event.params;t.plan.as_of=event.as_of;
              t.plan.flow.status=event.status;t.plan.flow.limits=event.limits;
            }
            remember();
          }
          if(event.type==='message'){
            t.message=event;
            if(models.lead&&(event.topic==='error'||event.retryLocal))t.retryable=true;
          }
          if(event.type==='error')throw Error();
          graph();
        }
        if(data.done)break;
      }
      if(!t.answer&&!t.message)throw Error();
      if(t.answer){
        if(!t.plan.report)handoff=false;
        if(t.selection) {
          const origin=selectionText(t.selection,t.plan.params);
          t.answer.risks=[origin,...t.answer.risks.filter(r=>!r.startsWith('这是事后挑出的'))];
        }
        const d=evidence(t,'did')?.metrics;
        const before=prior?.steps && evidence(prior,'did')?.metrics;
        const cur=t.plan.params;
        if(!t.plan.report&&d&&before&&['event','outcome','treated','control'].every(k=>startParams[k]===cur[k])&&startParams.post!==cur.post){
          t.answer.paragraphs.unshift('与上轮对照，窗口从 '+startParams.post+' 日改为 '+cur.post+' 日，双差从 '+signed(before.coef)+' 变到 '+signed(d.coef)+'，'+(d.coef*before.coef>0?'方向一致。':'方向发生变化。'));
        }
      }
    }catch(err){
      t.retryable=true;
      const cause=timedOut?'本地服务响应超时。':controller.signal.aborted?'本轮已停止。':'本地服务没有返回完整结果，请确认 EventLens 已启动。';
      t.message={answer:cause+(t.freeChat?'可以修改问题后重新发送。':'重试会沿用这次提问的日期、指数和筛选条件。'),suggestions:[]};
      t.steps=[]; delete t.plan; delete t.answer;
    }finally{
      clearTimeout(timer);
      controller=null; running=false; delete t.waitForLead;
      save(); if(t.answer)eventLibrary.save(t);renderFeed(); graph();
      if(!root.hidden&&!personal&&t.answer&&t.plan?.tasks?.length>1&&document.documentElement.classList.contains('presenting')&&innerWidth>880&&!$('panel').open){
        cursor=0;playback();
      }
      if(!root.hidden&&window.innerWidth>880&&!$('panel').open)$('chatInput').focus({preventScroll:true});
    }
  }
  function member(k,t=current(),fixed=false){
    if(clock){stopReplay();graph()}
    if(!Object.hasOwn(names,k)){
      financeSkills.details(k,stateAt(t,fixed?-1:cursor).states[k]);return;
    }
    const [glyph,title,method]=agency[k];
    const v=stateAt(t,fixed?-1:cursor).states[k];
    const e=v?.evidence;
    const desc=!t?.plan?'提问后，主 Agent 会根据问题决定是否调用这个成员。':!t.plan.tasks.includes(k)?'本轮无需调用这个成员。':!v?'已分配，尚未开始。':v.state==='start'?'正在计算。':v.summary;
    const example={radar:'查看首日信号',baseline:'分析最大回撤和波动率',did:'双差是怎么算的？',rdit:'看看时间断点',placebo:'结论稳健吗？',forecast:'预测次日涨跌'}[k];
    const details=e?
       dataRow('分析对象',esc(e.universe.map(name).join(' / ')))+dataRow('实际数据截至',esc(e.as_of))+dataRow('本次用时',ms(v.ms))+
       `<p>${esc(e.conclusion)}</p><p class="note">${esc(e.risk.join(' '))}</p><details><summary>核对输入参数和七字段 JSON</summary><pre>${esc(JSON.stringify(e,null,2))}</pre></details>`:'';
    panel(title+' Agent',`<h3 class="row">${icon(glyph)} ${esc(desc)}</h3><p>${esc(t?.plan?.report && e ? config.methods[k][2] : method)}</p>
      ${v?.api?`<div class="model-line"><b>${esc(v.api.label)} · ${esc(v.api.model)}</b>
        ${formatAssistantAnswer(v.interpretation || (v.api.status==='fallback'?v.api.reason+'，已采用本地结果。':'正在解读本地结果…'))}</div>`:''}
      ${details}
      ${researchLink(k,t?.plan?.params||paramsNow())}`+
      `<div class="row pad">${!running?buttons('model:'+k,'API 设置','SlidersHorizontal','secondary'):''}${e?buttons('raw:'+rounds.indexOf(t)+':'+k,'导出证据','Download','secondary'):''}${v?.explanation?buttons('sense:'+rounds.indexOf(t),'拆解概率','SlidersHorizontal','secondary'):''}<button class="primary" data-prompt="${example}" data-parent="${rounds.indexOf(t)}">${esc(example)}</button></div>`);
  }
  function log(){
    const t=current();
    if(t?.fusion)return fusionChat.log(t);
    if(!t?.plan||!t.answer)return;
    const lines=timeline(t).map(v=>{
      const api=v.state==='plan'?t.plan.lead_api:v.api;
      const source=api?(api.status==='fallback'?api.label+' → 本地':api.label):'本地';
      return [ms(v.at),v.key?titleFor(v.key):'主 Agent',phase[v.state],esc(source),v.state==='done'?ms(v.ms):v.state==='plan'&&api?ms(api.ms):'—'];
    });
    panel('本轮执行日志',`<p>${esc(t.question)}</p><p class="muted">${esc(context(t.plan))}</p>
      <p class="note">${t.plan.report?'小组研究查表。按问题分配成员，各自读取对应的固定估计并汇总，未改动工作台回放日期。':esc(modeTitle(t.plan))+'，由本机核验参数。用时包含缓存读取，并行任务的耗时不能直接相加。'}</p>
      ${table(['相对时间','执行者','动作','来源','用时'],lines)}
      ${apiDetails(t)}
      <h3>数据与计算</h3><p>${t.plan.report?'原始来源见回答中的数据出处。事后报告和实时点回放分开。':t.plan.flow?esc(financeSkills.source(t)):'小组真实日线缓存 · 雷达和预测取自 CSV，事件研究通过 DuckDB 取数。'}日志起点为服务端收到任务的时刻。</p>
      ${t.plan.flow?'<p class="note">本地复算会按本轮工具和参数重新计算，不再调用模型。完整记录含本轮问题和计算输入。'+(t.plan.tasks.includes('fundamentals')?'其中包括手填金额，请核对后分享。':'')+'</p>':''}
      <div class="row">${buttons('export:'+active,'下载完整记录','Download','secondary')}${buttons('rerun:'+active,'本地复算','RefreshCw','primary')}</div>`);
  }
  function note(i){
    const t=rounds[i], a=t.answer;
    if(hasExtras(t.plan)||(t.plan.flow&&a.limits?.length))return financeSkills.report(t,i);
    const url=replayLink(t.plan.params,t.plan.params.outcome,t.selection);
    const x=t.plan.params;
    const records=Object.fromEntries(t.steps.filter(v=>v.state==='done').map(v=>[v.key,v.evidence]));
    const chosen=t.plan.tasks.map(titleFor).join('、');
    const setup=[name(x.control)];
    if(t.plan.tasks.some(k=>['did','baseline','rdit'].includes(k))) {
      setup.push(labelFor(x),'第 '+(config.dates.indexOf(t.plan.as_of)-config.dates.indexOf(x.event)+1)+' 个收盘');
    }
    if(t.plan.tasks.includes('radar'))setup.push('筛选前 '+x.cutoff+' 名');
    const brief=briefs.build({x,asOf:t.plan.as_of,title:t.plan.title+' · '+name(x.control),
      mode:modeTitle(t.plan)+' · 本地汇总',records,summary:a.headline,question:t.question,
      source:['第 9 组真实指数日线缓存，腾讯行情与新浪核验记录。','本轮分派给'+chosen+'。'],
      findings:[...a.paragraphs,...a.points.map(v=>v.date+' 当日 '+signed(v.value)+'%')],
      risks:[...a.risks,'仅供课程研究，不构成投资建议。自选日期用于比较，不能自动归因。'],
      reproduce:setup.join(' · ')+'。打开链接在工作台复算，可下载本轮记录核对输入和原始结果。',url});
    const summary=brief.markdown;
    panel('核对本轮简报',`${brief.html}<div class="brief-actions">${buttons('export:'+i,'导出记录','Download','secondary')}<button class="secondary" data-action="print-brief">确认打印 / 存 PDF</button><button id="noteSave" class="primary">确认下载简报</button></div>`);
    $('noteSave').onclick=()=>{download(summary,'EventLens_'+t.plan.params.event+'_对话简报.md','text/markdown;charset=utf-8'); $('panel').close()};
  }
  function stopReplay(){
    if(clock)clearInterval(clock);
    clock=null;
  }
  function playback(){
    if(clock){stopReplay(); graph(); return}
    const end=timeline(current()).length-1;
    if(cursor===end)cursor=0;
    clock=setInterval(()=>{
      if(!root.hidden&&!$('panel').open) {
        cursor=Math.min(cursor+1,end);
        if(cursor===end)stopReplay();
        graph();
      }else stopReplay();
    },current()?.plan?.desk?670:1050);
    graph();
  }
  function zoom(show){
    root.classList.toggle('expanded',show);
    const z=$('flowZoom');
    z.title=show?'收起协作图':'展开协作图';
    z.setAttribute('aria-label',z.title);
    z.setAttribute('aria-expanded',String(show));
    z.innerHTML=icon(show?'X':'ScanLine');
    if(!show)$('stageRail').replaceChildren();
    graph();if(show)window.scrollTo(0,0);
  }
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&!$('panel').open&&!root.hidden&&root.classList.contains('expanded'))zoom(false);
  });
  matchMedia('(max-width:880px)').addEventListener('change',e=>{
    if(e.matches&&root.classList.contains('expanded'))zoom(false);
  });
  function focus(i,replay){
    stopReplay();
    if(running)return;
    active=i; cursor=replay?0:-1; graph();
    if(personal){personal=false;renderFeed(false)}
    if(matchMedia('(max-width: 880px)').matches)$('teamMap').scrollIntoView({block:'start'});
  }
  function doAction(value){
    const [action,id,k]=value.split(':');
    const t=rounds[Number(id)];
    if(['prev','next','end-review'].includes(action)){
      stopReplay();
      cursor=action==='prev'?Math.max(0,cursor-1):action==='next'?Math.min(timeline(current()).length-1,cursor+1):-1;
      graph(); return
    }
    switch(action){
      case 'zoom':zoom(!root.classList.contains('expanded'));break;
      case 'seek':
        if(running||!current()?.plan)return;
        stopReplay();cursor=Number(id);graph();break;
      case 'study':chooseMode(false);break;
      case 'talk':chooseMode(true);break;
      case 'preset':
        if(!running&&Object.hasOwn(cases,id)){
          preset=id;renderFeed(false);
          root.querySelector('[data-team="preset:'+id+'"]')?.focus({preventScroll:true});
        }break;
      case 'fill': editQuestion($('chatInput').placeholder);break;
      case 'edit': if(t)editQuestion(t.question);break;
      case 'auto':playback();break;
      case 'more':$('turns').scrollBy({top:$('turns').clientHeight*.78,behavior:'smooth'});break;
      case 'fresh':threads.create();break;
      case 'cancel': $('panel').close(); break;
      case 'fusion-clear':if(!running){fusionChat.clear();renderFeed(false)}break;
      case 'fusion-settings':
        if(!running)fusionChat.configure(question=>{
          personal=false;
          renderFeed(false);
          if(question)editQuestion(question);else $('chatInput').focus({preventScroll:true});
        });break;
      case 'fusion-download':if(t?.answer?.markdown)fusionChat.save(t.answer,true);break;
      case 'fusion-export':if(t?.answer)fusionChat.save(t.answer,false);break;
      case 'fusion-log':stopReplay();if(t?.fusion)fusionChat.log(t);break;
      case 'fusion-work':
        if(!running&&t?.fusion&&window.fusionWorkbench?.canOpen(t.answer)){stopReplay();window.fusionWorkbench.open(t.answer)}
        break;
      case 'context':{
        if(!personal&&(fusionChat.forced()||!handoff&&rounds.at(-1)?.fusion)){doAction('fusion-settings');break}
        if(current()?.answer?.desk){panel('事件研究条件','<p>'+esc(eventDesk.context(current().answer.desk))+'</p><p>'+esc(current().answer.desk.method)+'</p>');break}
        const x=paramsNow();
        const fromBase=baseActive();
        panel('下一轮研究参数',`${fromBase?'<p class="note">来源：工作台带入（本页条件）；优先于更早的普通对话轮次。</p>':''}<p>追问会沿用最近一次研究的设定。样本不足时可以接着修改截止日，或在问题里说明要改哪一项。</p>`+
          dataRow('事件日',esc(x.event))+dataRow('主指数 · 断点与预测',esc(name(x.control)))+dataRow('比较指数',esc(name(x.treated)))+
          dataRow('双差',labelFor(x)+' · 事后 '+esc(x.post)+' 日')+dataRow('断点单侧带宽',esc(x.bandwidth)+' 日')+dataRow('筛查门槛','前 '+esc(x.cutoff)+' 名')+
          `<p class="note">双差按比较指数减主指数计算。提到两个指数时，第二个作为主指数。例如“分析 2025-04-07 创业板和沪深300的收益”。未指定日期时使用上面的事件日，“最新”指缓存末日。</p>`);
        break;
      }
      case 'mode': configure();break;
      case 'picker': skillPicker(t);break;
      case 'paperskill': {
        const ref=t.steps.find(v=>v.card?.reference)?.card.reference;
        if(ref)teamLibrary.open(ref.topic,ref.day,ref.outcome);break;
      }
      case 'model': configure(id);break;
      case 'lead':
        panel('主 Agent · 研究调度',`<p>自动规划时，主模型先读取可用工具、研究参数和问题。歧义会先追问，超出数据范围会标明缺口。程序验证计划、处理依赖并汇总真实结果。可在「金融 Skill」手动搭配工具，或保存研究方案。</p><p>需要找日期时，主 Agent 先在指定区间比较各日涨跌，再把选出的日期交给分析成员。</p><p>异动和预测只看到事件日收盘。基线、双差和断点共用按观察日截取的数据。安慰剂检验要等双差返回，才能计算历史上有多少次变化至少一样大。</p>
          <p>主 Agent 汇总返回的结果，标出缺失数据与解释限制。点开成员可核对原始数字。</p>
          ${!running?buttons('model:lead','主 Agent 的 API 设置','SlidersHorizontal','secondary'):''}
          ${current()?.answer?'<div class="note">'+esc(context(current().plan))+'</div>'+buttons('log','查看执行日志','ListChecks','secondary pad'):''}`);
        break;
      case 'mobile': $('teamMap').scrollIntoView();break;
      case 'return': root.scrollIntoView();break;
      case 'focus': case 'review': focus(Number(id),action==='review');break;
      case 'begin': focus(active,true);playback();break;
      case 'log': log();break;
      case 'note': note(Number(id));break;
      case 'raw': download(JSON.stringify(evidence(t,k),null,2),'EventLens_'+t.plan.params.event+'_'+k+'.json','application/json');break;
      case 'export': download(JSON.stringify(t,null,2),'EventLens_'+t.plan.params.event+'_执行记录.json','application/json');break;
      case 'audit':
        load({...t.plan.params},'',true,t.selection,null,t.plan.forecast_focus==='range'?'range':'accuracy');
        break;
      case 'sense': {
        const step=t.steps.find(v=>v.key==='forecast'&&v.state==='done');
        sensitivityLab(step.evidence,step.explanation);
        break;
      }
      case 'reference':{
        const [, , topic,day,outcome]=examples[t.message.reference];
        teamLibrary.open(topic,day,outcome);break;
      }
      case 'more-questions':
        panel('研究问题',`<div class="question-menu">${examples.map(([label,q],n)=>`<button data-prompt="${esc(q)}" data-reference="true"><span class="item-index">0${n+1}</span><small>${label}</small><span>${esc(q)}</span>${icon('ChevronRight')}</button>`).join('')}</div>`);break;
      case 'book': {
        const {topic,day,outcome}=t.plan.report;
        stopReplay();
        teamLibrary.open(topic,day,outcome);break;
      }
      case 'open': load({...t.plan.params},'',true,t.selection);break;
      case 'retry': {
        if(running || !t?.retryable)return;
        const input=t.input||{};
        const plan={...(input.plan||t.plan||{})};
        plan.params=input.plan?.params||t.plan?.params||t.input?.plan?.params;
        const snapshot={...t,question:input.question||t.question,plan,selection:input.selection||t.selection,freeChat:!!input.freeChat,topic:input.topic||t.topic};
        send(snapshot.question,snapshot,true);
        break;
      }
      case 'rerun': $('panel').close(); send(t.question,t.input||t,true,t.plan.flow||null); break;
    }
  }
  function clicked(event){
    const b=event.target.closest('button');
    if(!b)return;
    const d=b.dataset;
    if(d.fusionStep && current()?.fusion){
      stopReplay();
      fusionChat.log(current(),d.fusionStep,cursor<0?current().steps:current().steps.slice(0,cursor+1));return;
    }
    if(d.deskBook!==undefined){eventLibrary.open();return}
    if(d.deskNet!==undefined){if(!running)configure('data');return}
    if(d.deskReport!==undefined){stopReplay();graph();eventLibrary.show(rounds[Number(d.deskReport)],d.day||'');return}
    if(d.deskRole){stopReplay();graph();eventDesk.detail(d.deskRole,current(),stateAt(current(),cursor).states);return}
    if(d.prompt!==undefined){
      if(running)return;
      if(d.reference)personal=true;
      if(d.parent!==undefined||d.candidate)personal=false;
      if($('panel').open)$('panel').close();
      const parent=rounds[Number(d.parent)];
      if(d.candidate && parent?.plan) {
        const picked=candidateContext(parent.plan.params,d.candidate,parent.plan.intent==='analog'?'analog':'alert');
        const boundary=picked.params.stage<14?'，只看第'+(picked.params.stage+1)+'个交易日收盘为止的数据':'';
        send(d.prompt+boundary,{plan:{params:picked.params,selected:true},selection:picked.selection});
      } else send(d.prompt,parent,false,null,!!d.reference,!b.closest('#follow')||!rounds.at(-1)?.fusion);
      if(window.innerWidth<=880)root.scrollIntoView({block:'nearest'});
    }else if(d.team) doAction(d.team);
    else if(d.node)member(d.node);
    else if(d.detail){
      const [id,k]=d.detail.split(':');
      member(k,rounds[Number(id)],true);
    }
  }
  root.addEventListener('click',clicked);
  new MutationObserver(()=>{if($('skillSheet'))fusionChat.offer()}).observe($('inside'),{childList:true});
  window.addEventListener('eventlens-model-ready',()=>{if(!root.hidden&&config)modeButton()});
  window.addEventListener('resize',()=>{if(!$('conversation').hidden)$('turns')?.onscroll?.()});
  $('inside').addEventListener('click',clicked);
  function seekReplay(e){
    if(e.target.id!=='playhead')return;
    const next=Number(e.target.value);
    if(clock||cursor!==next){stopReplay();cursor=next;graph()}
  }
  root.addEventListener('pointerdown',seekReplay);
  root.addEventListener('input',seekReplay);
  root.addEventListener('change',seekReplay);
  threads.init();
  function route(view) {
    const x=paramsNow();
    const fromBase=baseActive();
    if(!latest()&&!base)return null;
    return {
      params:{...x,view},
      selection:fromBase?selection:(latest()?.selection||(!latest()?selection:null)),
      source:fromBase?'workbench':'round'
    };
  }
  function ask(params,sel,q){
    if(running){notice('请先等当前任务完成。');return}
    open(params,sel);send(q,null,false,null,false,true);
  }
  return {open,route,ask};
})();
