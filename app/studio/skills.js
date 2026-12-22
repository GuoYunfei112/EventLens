'use strict';
// Plans carry only skills and validated arguments. No model credentials are persisted.
const financeSkills=(()=>{
  const slot='eventlens-recipes-1';
  const opts={mode:'auto',review:false};
  const glyph={risk:'ChartLine',extreme:'ScanSearch',prices:'Database',chart:'ChartSpline',
               fundamentals:'FileText',paper:'BookOpen',correlation:'ChartScatter'};
  function meta(k){return (config?.skills||[]).find(v=>v.name===k)}
  const getTitle=k=>meta(k)?.title||k;
  function recipes(){
    try{
      const a=JSON.parse(localStorage.getItem(slot)||'[]');
      return Array.isArray(a)?a.filter(r=>typeof r?.name==='string'&&r.args&&Array.isArray(r.steps)&&r.steps.every(k=>meta(k))).slice(0,12):[];
    }catch{return []}
  }
  function save(items){
    try{localStorage.setItem(slot,JSON.stringify(items));return true}catch{notice('本机未允许保存方案。');return false}
  }
  function open(params,last,onRun,onChange,recipe){
    const cat=config.skills;
    if(!cat?.length){notice('请重新启动新版网站后再试。');return}
    const saved=recipes();
    const selected=recipe||last;
    const a={...params,...(selected?.args||{})};
    // Transactions are never defaults. Only explicit replay uses the original input.
    for(const key of ['profit','revenue','equity'])delete a[key];
    const checks=selected?.steps||['risk','correlation','chart'];
    const codes=a.codes||[a.control,a.treated];
    const groups=[...new Set(cat.map(v=>v.group))];
    const input=(key,label,type,val,attrs='')=>`<label class="field">${label}<input name="${key}" type="${type}" value="${esc(val??'')}" ${attrs}></label>`;
    const select=(key,label,values,val)=>`<label class="field">${label}<select name="${key}">${Object.entries(values).map(([k,v])=>`<option value="${esc(k)}" ${String(k)===String(val)?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`;
    const symbols=config.names;
    const cal='min="'+config.dates[0]+'" max="'+config.dates.at(-1)+'" required';
    const amounts='step="any" placeholder="与净利润同单位"';
    panel('金融 Skill',`<div id="skillSheet">
      <section class="skill-settings"><div class="line"><b>自然语言提问</b><select id="chooseEngine" aria-label="提问模式"><option value="auto">模型自动规划</option><option value="rules">离线规则</option></select></div>
      <div id="skillEngineState" class="fine"></div>
      <label class="skill-consent"><input type="checkbox" id="askReview" ${opts.review?'checked':''}>让主模型复核结果，可追加工具</label>
      <div class="fine">原版分工默认只规划一次。开启复核后，主 API 会再收到一次问题和结果摘要。最多追加两项本地检查，沿用原截止日，不再调用成员 API。自主研究遵循单独的预算。本设置仅当前页有效。</div></section>
      <div class="line skill-section"><b>手动组合工具</b><span class="fine">本地计算 · 不消耗 API</span></div>
      <div class="skill-presets"><button data-recipe="range">风险与走势</button><button data-recipe="find">筛选后检验</button><button data-recipe="paper">核对论文</button>${last?'<button data-recipe="recent">上次方案</button>':''}</div>
      ${saved.length?`<div class="line skill-saved"><select aria-label="本机方案" id="savedSkills">${saved.map((r,i)=>`<option value="${i}">${esc(r.name)}</option>`).join('')}</select><button id="useSkills" class="link">载入</button><button class="link" id="deleteSkills">删除</button></div>`:''}
      <form id="skillForm">
       ${groups.map(g=>`<div class="skill-group"><b>${g}</b><div>${cat.filter(v=>v.group===g).map(v=>`<label title="${esc(v.summary)}"><input type="checkbox" name="steps" value="${v.name}" ${checks.includes(v.name)||v.name==='report'?'checked':''} ${v.name==='report'?'disabled':''}>${v.title}</label>`).join('')}</div></div>`).join('')}
       <p class="fine" id="orderPreview"></p>
       <fieldset id="skillInterval"><legend>区间与指数</legend><div class="code-choices">${Object.entries(symbols).map(([k,v])=>`<label><input type="checkbox" value="${k}" name="codes" ${codes.includes(k)?'checked':''}>${esc(v)}</label>`).join('')}</div>
       <div class="param-grid">${select('range','选择区间',{days:'最近交易日数',start:'按起止日期'},a.start?'start':'days')}${input('days','交易日数','number',a.days||(checks.includes('extreme')?250:60),'min="1" max="2046" required')}${input('start','开始日期','date',a.start||'2024-01-02',cal)}${input('end','截止日期','date',a.end||config.dates.at(-1),cal)}
       ${select('screen','定位哪只指数',symbols,codes[0])}${select('metric','极值指标',{down:'跌幅最大',up:'涨幅最大',abs:'绝对涨跌最大',volume:'成交量最大',multiple:'放量倍数最大'},a.metric||'down')}</div></fieldset>
       <fieldset id="skillEvent"><legend>事件研究</legend>
       <div class="fine" id="chainHint">自动把筛选出的交易日和指数传给下游工具，数据截至所选区间末日。</div>
       <div class="param-grid">${input('event','事件日','date',a.event,cal)}
       ${select('control','主指数',symbols,a.control)}${select('treated','比较指数',symbols,a.treated)}
       ${select('outcome','指标',{volume:'成交量',return:'日收益率'},a.outcome)}
       ${select('stage','看到哪天收盘',Array.from({length:20},(_,i)=>i?'第 '+(i+1)+' 日':'事件日'),a.stage)}
       ${select('post','双差窗口',{5:'5 日',10:'10 日'},a.post)}
       ${select('bandwidth','断点带宽',{10:'10 日',15:'15 日',20:'20 日'},a.bandwidth)}
       ${select('cutoff','筛查排名',{3:'前 3 名',6:'前 6 名',12:'前 12 名'},a.cutoff)}
       ${select('direction','涨跌方向',{all:'全部',up:'上涨',down:'下跌'},a.direction)}</div>
       <div class="fine" id="cutoffHint">合并行情和事件检验时，以较早的观察时点为限。若窗口尚未收满，可延后日期或缩短窗口。</div></fieldset>
       <fieldset id="skillPaper"><legend>小组研究原表</legend><div class="param-grid">
       ${select('topic','论文方法',{compare:'比较估计方法',iv:'工具变量',did:'双差',rdit:'时间断点',check:'稳健性',event:'收盘回放',overview:'研究全貌'},a.topic||'compare')}
       ${select('case','事件',{all:'三个案例',...config.events},a.wide||!config.events[a.event]?'all':a.event)}
       ${select('paperOutcome','指标',{volume:'成交量',return:'收益率'},a.outcome)}</div>
       <small>固定为创业板指对沪深 300。原表含事后数据，请与历史回放、区间行情分开运行。</small></fieldset>
       <fieldset id="skillFund"><legend>同一期、同单位的财务数据</legend><div class="param-grid">
       ${input('profit','净利润','number',a.profit,'required step="any"')}${input('revenue','营业收入','number',a.revenue,amounts)}${input('equity','平均净资产','number',a.equity,amounts)}</div>
       <small>本地无财报库。提供净利润和至少一个分母。金额会保留在本轮记录和简报中，不自动带入下轮。</small></fieldset>
       <div class="line skill-save"><input id="planTitle" placeholder="方案名称（可选）" maxlength="28" aria-label="方案名称" value="${esc(recipe?.name||'')}"><button type="button" id="keepSkills" class="secondary">保存到本机</button></div>
       <div class="fine">仅保存工具和参数，不含对话、密钥或财务金额。最多保存 12 组。</div>
       <footer><span id="skillIssue" role="status"></span><button class="primary" id="runSkills">${icon('Play')}运行组合</button></footer>
      </form></div>`);
    const form=$('skillForm'),el=form.elements;
    const engine=$('chooseEngine'),review=$('askReview');
    engine.value=opts.mode;
    const mode=()=>{
      opts.mode=engine.value;review.disabled=opts.mode!=='auto';
      opts.review=review.checked&&!review.disabled;
      $('skillEngineState').textContent=review.disabled?'按已有规则分析，手填 API 本轮暂停。':modelSettings.leadName()?'已选择主模型 · '+modelSettings.leadName():config.local_chat?'使用本机千问。启用主 API 后会优先使用所选模型。':'当前无模型，使用离线规则。可从「API 设置」接入主模型。';
      onChange();
    };
    mode();engine.onchange=review.onchange=mode;
    const reload=r=>open(params,last,onRun,onChange,r);
    const base={...params,codes:['000300','399006'],end:config.dates.at(-1)};
    $('skillSheet').querySelectorAll('[data-recipe]').forEach(b=>b.onclick=()=>reload({
      range:{steps:['risk','correlation','chart'],args:{...base,days:60}},
      find:{steps:['extreme','did','placebo'],args:{...base,treated:'399006',outcome:'volume',stage:14,days:250,metric:'down'}},
      paper:{steps:['paper'],args:{...base,wide:true,topic:'iv',control:'000300',treated:'399006'}},recent:last
    }[b.dataset.recipe]));
    if(saved.length){
      $('useSkills').onclick=()=>reload(saved[+$('savedSkills').value]);
      $('deleteSkills').onclick=()=>{saved.splice(+$('savedSkills').value,1);if(save(saved))reload(read())};
    }
    const field=(key,show)=>{el[key].disabled=!show;el[key].parentElement.hidden=!show};
    const area=(id,show)=>{$(id).disabled=$(id).hidden=!show};
    function sync(){
      const did=form.querySelector('[value="did"]'),depends=form.querySelector('[value="placebo"]').checked;
      if(depends)did.checked=true;
      did.disabled=depends;
      const list=Array.from(form.querySelectorAll('input[name=steps]:checked'),node=>node.value);
      const has=k=>list.includes(k);
      area('skillInterval',list.some(k=>meta(k)?.runner==='quant'));
      area('skillEvent',list.some(k=>meta(k)?.runner==='member'));
      area('skillFund',has('fundamentals'));area('skillPaper',has('paper'));
      field('days',el.range.value==='days');field('start',el.range.value!=='days');
      for(const key of ['screen','metric'])field(key,has('extreme'));
      $('chainHint').hidden=!has('extreme');
      $('cutoffHint').hidden=has('extreme')||$('skillInterval').hidden;
      for(const key of ['event','control'])field(key,!has('extreme'));
      field('post',has('did')||has('baseline'));field('bandwidth',has('rdit'));field('cutoff',has('radar'));field('direction',has('radar'));
      field('stage',has('did')||has('baseline')||has('rdit'));
      field('treated',has('did')||has('baseline'));field('outcome',has('did')||has('rdit'));
      field('paperOutcome',$('skillEvent').hidden||el.outcome.disabled);
      field('case',$('skillEvent').hidden);
      $('orderPreview').textContent=(depends?'安慰剂检验会先计算双差。':'')+list.filter(k=>k!=='report').map(k=>meta(k).summary+'。').join('');
      $('skillIssue').textContent='';$('runSkills').disabled=list.length<2;
      return list.filter(k=>k!=='report');
    }
    function read(){
      const steps=sync(),data=new FormData(form),args={};
      for(const [k,v] of data)if(v!==''&&!['steps','range','codes','screen','paperOutcome','case'].includes(k))
        args[k]=['days','bandwidth','cutoff','post','stage','profit','revenue','equity'].includes(k)?Number(v):v;
      if(!$('skillInterval').disabled){
        args.codes=data.getAll('codes');
        if(steps.includes('extreme')){
          args.codes=[data.get('screen'),...args.codes.filter(k=>k!==data.get('screen'))];
          if(steps.filter(k=>meta(k)?.runner==='quant').length===1)args.codes=args.codes.slice(0,1);
          args.control=args.codes[0];
        }
      }
      if(steps.includes('paper')){
        if(data.has('case')){
          args.wide=data.get('case')==='all';args.event=args.wide?'2024-09-24':data.get('case');
          args.control='000300';args.treated='399006';
        }
        if(data.has('paperOutcome'))args.outcome=data.get('paperOutcome');
      }
      return {steps,args};
    }
    function submit(keep){
      const item=read(),a=item.args;
      let problem='';
      if(!item.steps.length)problem='请先选择工具。';
      else if(item.steps.includes('paper')&&item.steps.some(k=>['member','quant'].includes(meta(k).runner)))problem='原表含事后数据，请与行情回放分开运行。';
      else if(a.codes&&!a.codes.length)problem='至少选一个指数。';
      else if(item.steps.includes('correlation')&&a.codes.length<2)problem='相关性需要至少两个指数。';
      else if(a.start&&a.start>a.end)problem='请检查日期顺序。';
      else if(a.control&&a.control===a.treated)problem='请使用两个不同指数。';
      else if(item.steps.includes('fundamentals')&&!keep&&a.revenue==null&&a.equity==null)problem='请填写营业收入或平均净资产。';
      if(problem){$('skillIssue').textContent=problem;return}
      const title=item.steps.map(getTitle).join('、');
      if(keep){
        const titleBox=$('planTitle').value.trim()||title;
        if(saved.length>=12){$('skillIssue').textContent='请先删除一条旧方案。';return}
        if(saved.some(r=>r.name===titleBox)){$('skillIssue').textContent='方案名称已存在，请换一个名称。';return}
        if(item.steps.some(k=>meta(k).runner==='member')){
          for(const k of ['control','treated','event','stage','post','bandwidth','outcome','cutoff','direction'])if(!(k in a)&&k in params)a[k]=params[k];
        }
        for(const x of ['profit','equity','revenue'])delete a[x];
        const r={...item,name:titleBox};
        if(save([r,...saved])){reload(r);$('skillIssue').textContent='已保存在本机。'}
        return;
      }
      $('panel').close();onRun(item,title);
    }
    sync();form.onchange=sync;
    form.onsubmit=e=>{e.preventDefault();submit(false)};
    $('keepSkills').onclick=()=>submit(true);
  }

  function tableHTML(c){
    return `<div class="sk-table" tabindex="0"><table><thead><tr>${c.columns.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${c.rows.map(row=>`<tr>${row.map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  }
  function plot(s){
    const colors=['#9b2849','#00776f','#365a98','#aa681e'];
    const values=s.lines.flatMap(line=>line.values);
    const min=Math.min(0,...values),max=Math.max(0,...values);
    const w=515,h=133,y=v=>12+h*(max-v)/(max-min||1);
    const pts=(line)=>line.values.map((v,j)=>[48+w*j/Math.max(1,line.values.length-1),y(v)]);
    return `<div class="sk-chart"><div>${s.lines.map((l,i)=>`<span style="color:${colors[i]}">━ ${esc(l.name)} ${signed(l.values.at(-1))}%</span>`).join('')}</div>
      <svg viewBox="-26 -3 602 181" role="img" aria-label="区间累计涨跌趋势">
      ${[max,min,0].filter((v,i,a)=>a.indexOf(v)===i&&(v===0||Math.abs(y(v)-y(0))>14)).map(v=>`<path d="M48 ${y(v)}h515" stroke="${v===0?'#b8c2ce':'#e6ebf1'}"/><text x="43" y="${y(v)+4}" text-anchor="end">${v.toFixed(1)}%</text>`).join('')}
      ${s.lines.map((l,i)=>`<polyline fill="none" stroke="${colors[i]}" stroke-width="2" points="${pts(l).map(x=>x.join(',')).join(' ')}"/><circle fill="${colors[i]}" cx="${pts(l).at(-1)[0]}" cy="${y(l.values.at(-1))}" r="3"/>`).join('')}
      <text x="48" y="168">${esc(s.dates[0])}</text>${s.dates.length>1?`<text x="563" y="168" text-anchor="end">${esc(s.dates.at(-1))}</text>`:''}</svg></div>`
  }
  function card(c,i){
    const chart=c.series?plot(c.series):'';
    const more=c.reference?`<button class="link" data-team="paperskill:${i}">${icon('BookOpen')}核对原表</button>`:'';
    return `<section class="sk-output"><div class="line"><strong>${esc(c.title)}</strong>${more}</div>${chart}${c.series?'':tableHTML(c)}
      <details><summary>计算口径与数据${c.series?'表':''}</summary>${c.series?tableHTML(c):''}<div>${esc(c.note)}</div>${(c.sources||[]).map(f=>`<div>${esc(f)}</div>`).join('')}</details></section>`
  }
  function render(t,i){
    if(!t.plan.flow)return '';
    const a=t.answer;
    const cards=t.steps.filter(v=>v.card);
    const status=a.status==='partial'?'部分完成':a.status==='unavailable'?'条件不足':'已完成';
    const path=t.plan.tasks.map(getTitle);
    const info=`<details class="sk-trace"><summary>${status} · ${path.length} 项计算与查询</summary><p>${esc(path.join(' → '))} → 研究简报</p>${a.review?`<p>${a.review.status==='ok'?'主模型复核完成。'+(a.added?.length?'追加了'+a.added.map(getTitle).join('、')+'。':''):'模型复核未完成，保留本地结果。'}</p>`:''}<p>参数已由本机校验。点击右侧执行记录可核对输入和数值。</p></details>`;
    return `${info}${cards.sort((u,v)=>Number(!!v.card.series)-Number(!!u.card.series)).map(c=>card(c.card,i)).join('')}
      ${a.interpretation?`<div class="note">主模型复核 · ${esc(a.interpretation)}</div>`:''}`;
  }
  function limits(a){
    return a.limits?.length?`<div class="sk-limits"><strong>${a.status==='partial'?'本轮只完成了部分任务':'需要调整条件'}</strong>${a.limits.map(msg=>`<div>${esc(msg)}</div>`).join('')}</div>`:''
  }
  function context(t){
    const a=t.flow.args, range=t.tasks.some(k=>meta(k)?.runner==='quant')?a.codes?.map(name).join(' / ')||'':'';
    return [range,!range?'':a.start&&a.end?a.start+' 至 '+a.end:a.days?'截至 '+a.end+' · 近 '+a.days+' 个交易日':'',t.tasks.includes('paper')?'小组原表 · 事后估计':'',t.tasks.includes('fundamentals')?'自填财务数据':''].filter(Boolean).join(' · ');
  }
  function details(k,v){
    const spec=meta(k);
    panel(spec.title,`<p>${esc(spec.summary)}</p><p>${esc(v?.summary||'等待执行')}</p>${v?.card?`${v.card.series?plot(v.card.series):''}${tableHTML(v.card)}<p class="note">${esc(v.card.note)}</p>`:''}`)
  }
  function source(t){
    const tasks=t.plan.tasks, sources=[];
    if(tasks.some(k=>['member','quant'].includes(meta(k)?.runner)))sources.push('指数行情取自第 9 组日线缓存。');
    if(tasks.includes('paper'))sources.push('小组原表属于事后研究，出处列在原表记录下方。');
    if(tasks.includes('fundamentals'))sources.push('财务比率只使用本轮输入的金额，未核验公司财报。');
    return sources.join('');
  }
  function report(t,i){
    const a=t.answer, p=t.plan, x=p.params;
    const entries=t.steps.filter(v=>v.state==='done');
    const members=entries.filter(v=>v.evidence);
    const records=Object.fromEntries(members.map(v=>[v.key,v.evidence]));
    const dates=entries.find(v=>v.card?.start&&v.card?.end)?.card;
    const hasEvent=p.tasks.some(k=>meta(k)?.runner==='member');
    const title=p.tasks.map(getTitle).join('、');
    const status=a.status==='partial'?'部分完成':a.status==='unavailable'?'条件不足':'已完成';
    const header=[status];
    if(hasEvent&&(!p.tasks.includes('extreme')||p.selected)){
      header.push('事件日 '+x.event,'事件回放截至 '+a.as_of);
    }
    if(dates)header.push('行情区间 '+dates.start+' 至 '+dates.end+'（'+dates.count+' 个交易日）');
    if(p.tasks.includes('paper'))header.push('原表为事后研究');
    // Render both formats from the same completed steps, independent of the active turn.
    const text=['# '+title,'EventLens · 第 9 组　'+header.join('　·　')];
    const html=['<div class="brief-head"><div>EventLens　/　第 9 组</div><h2>'+esc(title)+'</h2><p>'+header.map(s=>'<span>'+esc(s)+'</span>').join('')+'</p></div>'];
    const heading=s=>{text.push('## '+s);html.push('<h3>'+esc(s)+'</h3>')};
    const para=(s,literal=false)=>{
      if(!s)return;
      const line=String(s).replace(/\s+/g,' ').trim();
      text.push(literal?'    '+line:line);
      html.push('<p'+(literal?' class="brief-question"':'')+'>'+esc(line)+'</p>');
    };
    heading('研究结果');
    para('研究问题　'+t.question,true);para(a.headline);
    for(const s of a.limits||[])para(s,true);
    const check=briefs.checks(x,records);
    if(check){
      heading('数字核对');
      text.push(check.markdown);html.push(check.html);
      para(check.basis);
    }
    if(a.paragraphs.length){
      heading('分析结果');
      for(const s of a.paragraphs)para(s);
    }
    for(const step of entries){
      const c=step.card;
      if(!c)continue;
      heading(c.title);
      if(c.series)html.push(plot(c.series));
      html.push(tableHTML(c));
      const cell=s=>String(s).replaceAll('|','\\|').replace(/\s+/g,' ');
      text.push([c.columns,c.columns.map(()=>'---'),...c.rows].map(arr=>'| '+arr.map(cell).join(' | ')+' |').join('\n'));
      para(c.note);
      for(const f of c.sources||[])para(f);
    }
    if(members.length){
      heading('事件研究证据');
      for(const v of members)para(getTitle(v.key)+'（数据截至 '+v.evidence.as_of+'）　'+v.evidence.conclusion);
    }
    heading('数据与限制');
    para(source(t));
    for(const risk of new Set([...a.risks,...members.flatMap(v=>v.evidence.risk||[])]))para(risk);
    para('仅供课程研究，不构成投资建议。');
    const warning=p.tasks.includes('fundamentals')?'<p class="note">简报和执行记录均含本轮输入的财务金额，请核对后分享。</p>':'';
    const actions='<div class="brief-actions"><button class="secondary" data-team="export:'+i+'">导出记录</button><button class="secondary" data-action="print-brief">打印 / 存 PDF</button><button class="primary" id="saveSkillReport">下载简报</button></div>';
    panel('研究简报','<article class="summary-sheet skill-brief">'+html.join('')+'</article>'+warning+actions);
    $('saveSkillReport').onclick=()=>download(text.join('\n\n'),'EventLens_'+(dates?.end|| (hasEvent?x.event:'研究'))+'_简报.md','text/markdown;charset=utf-8');
  }
  function mini(v){
    if(!v?.card)return v?.summary;
    const c=v.card, row=c.rows[0];
    if(v.key==='risk')return c.rows.length+' 个指数 · '+c.count+' 个交易日';
    if(v.key==='correlation')return c.rows.length===1?'日收益相关系数 '+row[2]:c.rows.length+' 组相关系数';
    if(v.key==='extreme')return row[1]+' · '+row[3];
    if(v.key==='chart'||v.key==='prices')return c.start+' 至 '+c.end;
    if(v.key==='paper')return c.sources.length+' 张原表 · '+c.reference.days.length+' 个事件';
    if(v.key==='fundamentals')return row[0]+' '+row[3];
    return v.summary
  }
  function preview(t){
    if(!t?.answer||!t.plan?.flow||t.plan.tasks.length>4)return '';
    const c=t.steps.find(v=>v.card?.series)?.card;
    if(c)return `<div class="skill-fig"><div class="line"><b>${esc(c.title)}</b><small>${c.count} 个交易日</small></div>${plot(c.series)}</div>`;
    const day=t.steps.find(v=>v.key==='extreme')?.key;
    const screen=t.steps.find(v=>v.key==='extreme'&&v.card)?.card;
    if(day&&screen)return `<div class="skill-fig"><b>本轮日期如何确定</b><p>${esc(screen.start)} 至 ${esc(screen.end)}，共 ${screen.count} 个交易日。</p><p>${esc(screen.summary)}${t.plan.tasks.some(k=>meta(k).runner==='member')?'后续检验使用这一天。':''}</p></div>`;
    return ''
  }
  return {opts,open,plot,render,limits,details,context,report,source,meta,getTitle,glyph,mini,preview};
})();

