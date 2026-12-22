'use strict';

// Extend the existing desk. A file belongs to the current tab and conversation only.
// The service, not the browser, owns research decisions and verified calculations.
const fusionChat = (() => {
  const hosted=!['localhost','127.0.0.1'].includes(location.hostname);
  const engines={rules:'离线规则',qoder:'Qoder CLI',deepseek:'DeepSeek',qwen:'通义千问',openai:'OpenAI'};
  const statuses={complete:'已完成',partial:'部分完成',unavailable:'条件不足',clarify:'需补充条件',
    unrelated:'服务范围',explain:'研究说明',chat:'通用对话',error:'未完成',cancelled:'已停止'};
  const states={start:'运行中',done:'完成',failed:'未完成',skipped:'已跳过',cancelled:'已中断'};
  const examples={did:'DID 双重差分',rd:'RDD 断点回归',iv:'IV 工具变量'};
  const fields={y:'结果变量',x:'内生变量',z:'工具变量',unit:'个体编号',treated:'处理组',post:'事后时期',running:'运行变量',cutoff:'阈值列'};
  const limit=3*1024*1024;
  const secret=q=>/(?:sk-[\w.-]{6,}|bearer\s+[\w.-]+|(?:api[_-]?key|token|password|密钥)\s*[:=：]\s*\S+)/i.test(q);
  const items=v=>Array.isArray(v)?v:[];
  const raw=(label,v)=>'<details><summary>'+esc(label)+'</summary><pre class="desk-json">'+esc(JSON.stringify(v,null,2))+'</pre></details>';
  const duration=n=>Number.isFinite(n)?(n>=1000?(n/1000).toFixed(2)+' 秒':n+' ms'):'未计时';
  let attachment=null, mode='auto', revision=0;
  function clear(){
    mode='auto'; attachment=null; revision++;
    $('fusionSelection')?.remove();
  }
  function settings(consume=false){
    const rules=financeSkills.opts.mode==='rules';
    const cfg=modelSettings.research?.(!rules && consume) || {payload:{engine:'rules',online:false,provider:'local'},label:engines.rules};
    return rules?{...cfg,label:engines.rules,payload:{engine:'rules',online:cfg.payload.online,provider:cfg.payload.provider}}:cfg;
  }
  function route(q,previous){
    if(mode!=='auto')return mode==='research';
    if(previous?.fusion || settings().preferred || settings().payload.engine!=='rules')return true;
    // Existing local examples, table lookups and custom Skill runs stay on the desk.
    if(/小组研究|原表|原报告|原论文|使用说明|介绍你的功能|三次事件的工具变量/.test(q))return false;
    const several=/20\d\d[-/.年]\d{1,2}[-/.月]\d{1,2}日?\s*(?:、|和|及|与|[,，])\s*20\d\d[-/.年]\d{1,2}[-/.月]\d{1,2}/.test(q);
    return /联网|研报|宏观|重大事件|多事件|财经新闻|网页|市场影响|影响.{0,8}(大盘|股市)|财报|估值|市盈率|市净率|因子|贝塔|beta|CAPM|组合|风险贡献|超额收益|异常收益|滚动|工具变量|\bIV\b|\bRDD\b|回归不连续|\bCSV\b|[A-Za-z]{0,2}\d{6}\.(?:SH|SZ)\b/i.test(q)
      || (several && /事件|复盘|冲击|反应|窗口|收益|涨跌|分别/.test(q));
  }
  function banner(running){
    $('fusionSelection')?.remove();
    if(mode==='auto')return;
    const label=mode==='study'?'原版协作':attachment?(attachment.demo?'模拟样本 · ':'附件 · ')+attachment.name:'自主研究';
    $('chatForm').insertAdjacentHTML('afterbegin',`<div class="fusion-selection" id="fusionSelection">
      <button type="button" data-team="fusion-settings" ${running?'disabled':''}>${icon('SlidersHorizontal')}${esc(label)}</button>
      <button type="button" data-team="fusion-clear" ${running?'disabled':''} aria-label="清除研究设置和附件">恢复自动 ${icon('X')}</button></div>`);
  }
  function offer(){
    const sheet=$('skillSheet');
    if(!sheet||$('fusionOffer'))return;
    sheet.insertAdjacentHTML('afterbegin',`<div id="fusionOffer" class="skill-settings">
      <div class="line"><b>自主研究</b><button class="secondary" type="button" data-team="fusion-settings">${icon('SlidersHorizontal')}研究方式与 CSV</button></div>
      <div class="fine">输入多个事件日期，比较不同窗口的收益。也可以上传表格做 DID、RDD 或 IV 检验。</div></div>`);
  }
  function columnsOf(csv){
    const values=[]; let col='',quoted=false;
    for(let i=0;i<Math.min(csv.length,8192);i++){
      const c=csv[i];
      if(c==='"'){
        if(quoted && csv[i+1]==='"'){col+='"';i++}
        else quoted=!quoted;
      }else if(!quoted && c===','){values.push(col.trim());col=''}
      else if(!quoted && /[\r\n]/.test(c))break;
      else col+=c;
    }
    values.push(col.trim());
    return values;
  }
  function configure(apply){
    let data=attachment;
    const cfg=settings();
    panel('自主研究与数据',`<div class="fusion-setup" id="fusionSetup">
      <label class="field">对话中的研究方式
        <select id="fusionRoute">
          <option value="research">自主研究</option><option value="auto">自动选择</option><option value="study">原版协作</option>
        </select></label>
      <p id="fusionMethod" class="note"></p>
      <section id="fusionFiles">
        <div class="line"><b>本地 CSV · 可选</b><button type="button" id="fusionRemove" class="link">移除</button></div>
        <label class="fusion-drop" id="fusionDrop">
          <span>选择或拖入 CSV</span><input type="file" id="fusionFile" accept=".csv,text/csv">
          <small>UTF-8 或 GB18030，最大 3 MB</small>
        </label>
        <div class="fine" id="fusionFileInfo"></div>
        <div class="skill-presets"><small>模拟教学数据</small>${Object.entries(examples).map(([key,title])=>
          `<span><button type="button" data-sample="${key}">${title}</button> <a download href="/examples/${key}.csv" title="下载 ${key}.csv" aria-label="下载 ${key}.csv">${icon('Download')}</a></span>`).join('')}</div>
        <details id="fusionMapping"><summary>手动指定变量与断点（默认自动识别）</summary>
          <div class="param-grid">${Object.entries(fields).map(([key,label])=>`<label class="field">${label}<select id="fusionCol-${key}"></select></label>`).join('')}
            <label class="field">阈值<input type="number" id="fusionCut" step="any"></label>
            <label class="field">带宽<input type="number" id="fusionWidth" step="any"></label>
          </div></details>
        <p class="fine">附件会关闭联网取数，但${hosted?'表格内容仍会发送到本站服务器处理':'表格由本机处理'}；外部模型仍可能接收问题。切换对话或刷新后需重新选择文件。对话记录会保留分析结果。</p>
      </section>
      <div role="alert" id="fusionIssue"></div>
      <div class="brief-actions"><button type="button" class="secondary" data-team="cancel">取消</button><button class="primary" id="fusionApply">应用到对话</button></div>
    </div>`);
    const select=$('fusionRoute'), zone=$('fusionDrop'), commit=$('fusionApply');
    select.value='research';
    const fail=message=>{$('fusionIssue').textContent=message};
    function update(){
      const research=select.value==='research';
      $('fusionFiles').hidden=!research;
      $('fusionMethod').textContent=research
        ?cfg.label+' · '+(data?'仅使用所选文件。':cfg.payload.online?'允许检索公开资料与获取行情。':'只使用本地行情。')+
          (cfg.payload.engine==='rules'?'使用本地规则选择分析工具。':'模型可分轮安排检索和计算。使用附件时仅进行一次规划。')
        :select.value==='auto'?'根据当前模型、任务和上轮研究选择路径。清除附件。':'沿用原有角色协作与手动工具组合。清除附件。';
      $('fusionRemove').hidden=$('fusionMapping').hidden=!data;
      $('fusionFileInfo').textContent=data?(data.demo?'模拟样本 · ':'')+data.name+' · '+data.columns.join('、'):'';
    }
    function replace(file){
      data=file;fail('');update();
      $('fusionCut').value=file?.options.cutoff??'';
      $('fusionWidth').value=file?.options.bandwidth??'';
      for(const k of Object.keys(fields)){
        const s=$('fusionCol-'+k);
        s.innerHTML='<option value="">自动识别</option>'+(file?.columns||[]).map(c=>'<option value="'+esc(c)+'">'+esc(c)+'</option>').join('');
        s.value=file?.options.columns?.[k]||'';
      }
    }
    async function read(file,sample){
      const token=++revision;
      commit.disabled=true; fail('');
      try{
        if(sample){
          const r=await fetch('/examples/'+sample+'.csv',{redirect:'error'});
          if(!r.ok)throw Error('无法读取样例，请确认本地服务已启动。');
          file=new File([await r.blob()],sample+'.csv');
        }
        if(!file?.name.toLowerCase().endsWith('.csv'))throw Error('请上传 CSV 文件。');
        if(file.size>limit)throw Error('文件大小超过 3 MB。');
        const bytes=await file.arrayBuffer();
        let csv;
        try{csv=new TextDecoder('utf-8',{fatal:true}).decode(bytes)}
        catch{csv=new TextDecoder('gb18030',{fatal:true}).decode(bytes)}
        const columns=columnsOf(csv);
        if(csv.includes('\0')||columns.length<2||!/[\r\n]/.test(csv.trim()))throw Error('请检查表头和数据行，字段需用逗号分隔。');
        if(new TextEncoder().encode(csv).length>limit)throw Error('文件转为 UTF-8 后超过 3 MB。');
        if(token===revision)replace({name:file.name,csv,demo:sample,columns,options:{}});
      }catch(e){
        if(token===revision){replace(null);fail(e instanceof TypeError?'读取失败，请核对文件编码。':e.message)}
      }finally{if(token===revision)commit.disabled=false}
    }
    select.onchange=update;
    $('fusionFile').onchange=e=>{if(e.target.files.length)read(e.target.files[0]);e.target.value=''};
    $('fusionRemove').onclick=()=>{revision++;commit.disabled=false;replace(null)};
    zone.ondragover=e=>e.preventDefault();
    zone.ondrop=e=>{e.preventDefault();read(e.dataTransfer.files[0])};
    $('fusionFiles').querySelectorAll('[data-sample]').forEach(b=>b.onclick=()=>read(null,b.dataset.sample));
    replace(data);
    $('panel').addEventListener('close',()=>{if(!$('panel').open){revision++;$('fusionSetup')?.remove()}},{once:true});
    commit.onclick=()=>{
      if(select.value==='research' && data){
        const options={columns:{}};
        for(const k of Object.keys(fields)){
          const value=$('fusionCol-'+k).value;
          if(value)options.columns[k]=value;
        }
        for(const [key,input] of [['cutoff',$('fusionCut')],['bandwidth',$('fusionWidth')]]){
          if(input.validity.badInput)return fail('请填写有效数值。');
          if(input.value)options[key]=input.valueAsNumber;
        }
        if(options.bandwidth<=0)return fail('带宽必须大于零。');
        data={...data,options};
      }
      const previous=attachment;
      mode=select.value;
      attachment=mode==='research'?data:null;
      $('panel').close();
      apply(attachment?.demo && attachment.csv!==previous?.csv?'用上传的模拟教学数据做 '+examples[attachment.demo]:'');
    };
  }

  // Store only result fields. Inputs, attachment contents and connection details never enter a turn.
  function publicReport(value){
    const keep='headline paragraphs risks suggestions plan cards meta design engine incomplete study project_evidence markdown memory question status notices warnings engine_notice model_note pending desk trace workflow model_label workbench'.split(' ');
    const publicFields=Object.fromEntries(keep.filter(k=>Object.hasOwn(value,k)).map(k=>[k,value[k]]));
    const cards=new Set(items(value.cards));
    return JSON.parse(JSON.stringify(publicFields,function(k,v){
      if(k==='key' && cards.has(this) && /^[a-z][a-z0-9_]{0,35}$/.test(v))return v;
      if(/^(csv|csv_text|input_csv|key|secret|api_?key|authorization|token|password|credentials|base_url)$/i.test(k))return undefined;
      return v;
    }));
  }
  function updateStep(t,row){
    if(!row || !/^[mt][1-9]\d{0,3}$/.test(row.id))return;
    const state=row.state==='running'?'start':row.state;
    if(!Object.hasOwn(states,state))return;
    const key=row.id;
    const before=t.steps.findLast(v=>v.key===key);
    if(before && (before.state===state || before.state!=='start'))return;
    if(!before)t.plan.tasks.push(key);
    const at=Number.isFinite(row.start_ms)?row.start_ms+(row.duration_ms||0):null;
    t.steps.push({key,state,at,summary:row.detail||row.purpose||'',title:row.title||row.name,operation:row});
  }
  function reportError(t,status,headline){
    const message=status==='cancelled'?'已停止等待，尚未收到该步骤的结果。':'连接中断，未能确认完成状态。';
    for(const step of latestSteps(t)){
      if(step.state==='start')updateStep(t,{...step.operation,state:'cancelled',detail:message});
    }
    t.answer={status,headline,workflow:latestSteps(t).map(s=>s.operation),paragraphs:[],risks:[],suggestions:[]};
  }
  async function request(t,previous,controller,progress,context=''){
    let timeout=false;
    const {payload,label}=settings(true);
    const body={...payload,question:context?`当前沿用工作台带入的条件：${context}。\n用户问题：${t.question}`:t.question};
    t.plan.title='自主研究 · '+label;
    if(attachment){
      Object.assign(body,{csv:attachment.csv,filename:attachment.name,options:attachment.options,provider:'local',online:false});
      t.upload=true;
      t.demo=!!attachment.demo;
    }
    const memory=previous?.fusion && previous.answer?.memory;
    if(memory && (!t.upload||previous.upload) && Object.keys(memory).length)body.memory=memory;
    else if(previous?.fusion&&!t.upload&&!previous.upload&&['clarify','unavailable'].includes(previous.answer?.status))body.previousQuestion=previous.question;
    const timer=setTimeout(()=>{timeout=true;controller.abort()},((payload.limits?.seconds||265)+90)*1000);
    try{
      const response=await fetch('/api/agent/stream',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body),signal:controller.signal,redirect:'error'});
      if(!response.ok){
        const msg=(await response.json().catch(()=>null))?.error;
        reportError(t,'error',msg&&!secret(msg)?msg:'研究请求未通过检查，请核对数据或 API 设置。');return;
      }
      const reader=response.body.getReader(), decoder=new TextDecoder();
      let buffer='';
      while(true){
        const {value,done}=await reader.read();
        buffer+=decoder.decode(value,{stream:!done});
        const lines=buffer.split('\n'); buffer=done?'':lines.pop();
        for(const line of lines){
          if(!line.trim())continue;
          const event=JSON.parse(line);
          if(event.type==='progress' && event.workflow){
            updateStep(t,event.workflow);
            progress(event.detail||event.title);
          }
          if(event.type==='result' && event.report?.headline){
            const report=publicReport(event.report);
            if(report.meta?.source?.startsWith('内置模拟数据'))t.demo=true;
            for(const row of items(report.workflow))updateStep(t,row);
            if(report.status==='error')reportError(t,'error',report.headline);
            else t.answer=report;
            return;
          }
        }
        if(done)break;
      }
      throw Error();
    }catch{
      const cancelled=controller.signal.aborted&&!timeout;
      const reason=timeout?'等待研究结果超时。':cancelled?'已停止本轮研究。':'未收到完整结果，请检查本地服务。';
      const notice=body.engine!=='rules'?'已发出的模型请求可能仍会计费。':'';
      reportError(t,cancelled?'cancelled':'error',reason+notice);
    }finally{clearTimeout(timer)}
  }
  function latestSteps(t){
    const steps=new Map();
    for(const s of t.steps)steps.set(s.key,s);
    return [...steps.values()];
  }
  function log(t,selected,visible=t.steps){
    const steps=latestSteps({steps:visible}).filter(s=>!selected||s.key===selected);
    const entries=steps.map(s=>{
      const row=s.operation;
      const role=row.kind==='model'?'模型':'工具';
      const args=Object.keys(row.params||{}).length?raw('调用参数',row.params):'';
      return `<section class="sk-output">
        <div class="line"><strong>${esc(s.key)} · ${esc(s.title)}</strong><small>${esc(states[s.state])}</small></div>
        <div class="fine">${role} · 第 ${esc(row.round)} 轮 · 耗时 ${duration(row.duration_ms)}</div>
        <p>${esc(s.summary)}</p>${args}</section>`;
    }).join('');
    panel(selected?'步骤详情':'本轮执行日志',`<div class="fusion-log"><p>${esc(t.question)}</p>${entries||'<p>尚未收到工具或模型记录。</p>'}
      ${!selected&&t.answer?.plan?.length?raw('核验记录',t.answer.plan):''}
      <p class="fine">仅列出服务端返回的公开执行信息。回看不会调用模型或重复取数。</p></div>`);
  }
  function map(t,currentSteps,step,replay){
    const groups=[
      ['研究调度','BotMessageSquare',[]],['数据与证据','Database',[]],['分析与核验','ChartSpline',[]]
    ];
    for(const s of Object.values(currentSteps)){
      const {name,kind}=s.operation;
      const idx=kind==='model'||name==='rules'?0:
        ['market','search','web_search','read','upload','valuation','statements','prices'].includes(name)?1:2;
      groups[idx][2].push(s);
    }
    const blocks=groups.map(([title,glyph,rows])=>{
      const count=rows.filter(v=>v.state==='done').length;
      const css=rows.some(v=>v.state==='start')?'start':count<rows.length?'pending':count?'done':'idle';
      const nodes=rows.map(s=>{
        const label=s.operation.kind==='model'?'模型 · 第 '+s.operation.round+' 轮':s.title;
        const state=['failed','cancelled'].includes(s.state)?'pending':s.state;
        return `<button class="desk-node ${state} ${step?.key===s.key?'live':''}" data-fusion-step="${esc(s.key)}" title="${esc(s.summary)}">
          <span>${esc(label)}</span><small>${esc(states[s.state])}</small><i></i></button>`;
      }).join('');
      return `<section class="desk-block ${css}"><div class="desk-node desk-parent">${icon(glyph)}<span>${title}</span>
        <small>${rows.length?count+' / '+rows.length+' 完成':replay?'暂无记录':t.answer?'未调用':'按需调用'}</small></div>
        ${nodes?'<div class="desk-leaves">'+nodes+'</div>':''}</section>`;
    }).join('');
    return `<div class="desk-board fusion-board"><button class="desk-chief" data-team="log">${icon('BotMessageSquare')}
       <b>自主研究</b><small>${replay?'回放中':t.answer?esc(statuses[t.answer.status]||'未完成'):'执行中'}</small></button>
       <div class="desk-chain">${blocks}</div><div class="desk-key">点选步骤查看参数和执行结果</div></div>`;
  }

  function safeSource(ref){
    if(!ref||typeof ref.url!=='string'||secret(ref.url)||/[\s\\<>\u202a-\u202e\u2066-\u2069]/.test(ref.url))return null;
    try{
      const url=new URL(ref.url);
      if(!['https:','http:'].includes(url.protocol)||url.username||url.password)return null;
      return {href:url.href,label:ref.title||url.host,id:/^S\d+$/.test(ref.id)?ref.id:''};
    }catch{return null}
  }
  function link(v,label){
    return '<a target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer" href="'+esc(v.href)+'" title="'+esc(v.label)+'">'+esc(label)+'</a>';
  }
  function answer(report,index,buttons){
    const cards=items(report.cards);
    const refs=new Map();
    for(const card of cards){
      for(const source of items(card.sources).map(safeSource).filter(Boolean)){
        if(source.id&&!refs.has(source.id))refs.set(source.id,source);
      }
    }
    const cite=value=>esc(value??'—').replace(/\[(S\d+)\]/g,(text,id)=>refs.has(id)?link(refs.get(id),text):text);
    const outstanding=new Set(items(report.incomplete));
    const notes=new Set([report,report.meta,...cards].flatMap(x=>['gaps','warnings','risks','notices','engine_notice','model_note']
      .flatMap(k=>x?.[k]||[])).filter(v=>v&&!outstanding.has(v)));
    const shown=new Set([report.headline]);
    const modeled=report.memory?.kind==='research' || (report.status==='explain' && report.engine!=='rules');
    let html=modeled?'<div class="turn-context">模型解读'+(cards.length?' · 数据和计算见下方记录':'')+'</div>':'';
    html+='<p class="main-answer"><span>'+cite(report.headline)+'</span></p>';
    for(const p of items(report.paragraphs)){
      if(!shown.has(p)){html+='<p>'+cite(p)+'</p>';shown.add(p)}
    }
    if(outstanding.size)html+='<div class="sk-limits"><strong>尚未完成</strong>'+[...outstanding].map(s=>'<div>'+cite(s)+'</div>').join('')+'</div>';
    const study=report.study;
    if(study)html+='<p class="note">'+[study.method,study.title,study.source_id?'['+study.source_id+']':'',study.publication?'披露日 '+study.publication:'',
      study.event?'观察日 '+study.event:'',study.window].filter(Boolean).map(cite).join(' · ')+'</p>';
    const design=report.design;
    if(design?.method||design?.claim||design?.reason){
      html+='<details class="sk-trace"><summary>研究设计 · '+cite(design.method||design.claim)+'</summary>'+
        [design.claim,design.reason,...items(design.assumptions)].filter(Boolean).map(p=>'<p>'+cite(p)+'</p>').join('')+'</details>';
    }
    const evidence=report.project_evidence;
    for(const card of evidence?[evidence,...cards]:cards){
      const source=card===evidence?'项目方法':card.key==='sources'?'公开资料':card.key==='paper'?'小组原表':'工具结果';
      html+='<section class="sk-output"><div class="line"><strong>'+esc(card.title||'分析结果')+'</strong><small class="fine">'+source+'</small></div>';
      if(card.summary&&!shown.has(card.summary)){html+='<p>'+cite(card.summary)+'</p>';shown.add(card.summary)}
      if(card.series?.lines?.length&&card.series.dates?.length)html+=financeSkills.plot(card.series);
      if(card.columns?.length&&card.rows?.length){
        const cell=v=>'<td'+(String(v).length>12?' class="fusion-copy"':'')+'>'+cite(v)+'</td>';
        const rows=card.rows.map(row=>'<tr>'+row.map(cell).join('')+'</tr>').join('');
        const table='<div class="sk-table" tabindex="0"><table><thead><tr>'+card.columns.map(v=>'<th>'+esc(v)+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table></div>';
        html+=card.series||card.rows.length>18?'<details><summary>查看数据表 · '+card.rows.length+' 行</summary>'+table+'</details>':table;
      }
      if(card.note)html+='<p class="fine">'+cite(card.note)+'</p>';
      const sources=items(card.sources).map(safeSource).filter(Boolean);
      if(sources.length)html+='<div class="fusion-links">'+sources.map(s=>link(s,s.label)).join('')+'</div>';
      if(card===evidence&&card.sources?.length)html+=raw('项目资料',card.sources);
      const values=Object.fromEntries(['key','universe','params','reference','as_of','snapshot_id','metrics'].filter(k=>card[k]!=null).map(k=>[k,card[k]]));
      if(Object.keys(values).length)html+=raw('查看工具与原始指标',values);
      html+='</section>';
    }
    const meta=report.meta;
    if(meta&&Object.keys(meta).length){
      html+='<p class="fine">'+[meta.source,[meta.start,meta.end].filter(Boolean).join(' 至 '),meta.basis].filter(Boolean).map(cite).join(' · ')+'</p>'+raw('查看数据与口径',meta);
    }
    if(notes.size)html+='<p class="caution">'+icon('Info')+'<span>'+[...notes].map(cite).join('<br>')+'</span></p>';
    const work=window.fusionWorkbench?.canOpen(report);
    if(report.workbench?.note)html+='<p class="fine">'+cite(report.workbench.note)+'</p>';
    return html+`<div class="answer-tools">
      ${work?buttons('fusion-work:'+index,'工作台复核','ChartSpline','secondary'):''}
      ${report.workflow?.length?buttons('review:'+index,'逐步回看','Workflow','link'):''}
      ${buttons('fusion-log:'+index,'执行日志','ListChecks','link')}
      ${report.markdown?buttons('fusion-download:'+index,'下载报告','Download','link'):''}
      ${buttons('fusion-export:'+index,'导出记录','FileText','link')}
      ${['cancelled','error'].includes(report.status)?buttons('edit:'+index,'重新编辑','RefreshCw','link'):''}
    </div>`;
  }
  function transcript(t,i,buttons){
    const report=t.answer;
    const label=report?report.model_label||engines[report.engine]||report.engine||'':t.plan.title;
    const status=report?statuses[report.status]||'未完成':'研究中';
    return `<article class="turn fusion-turn" data-turn="${i}">
      ${t.workbench?`<div class="context-line">来源：工作台 · ${esc(t.workbench)}</div>`:''}
      <div class="user-q"><button type="button" title="把问题放回输入框修改" data-team="edit:${i}">修改</button><span>${esc(t.question)}</span></div>
      <div class="reply-label"><span class="lead-icon">${icon('Bot')}</span><b>主 Agent</b>
        <small>${esc([status,label,t.demo?'模拟样本':t.upload?'上传数据':''].filter(Boolean).join(' · '))}</small>
        ${report?buttons('focus:'+i,t.plan.tasks.length+' 项调用','Network'):''}</div>
      <div class="answer-body">${report?answer(report,i,buttons):'<p class="live-msg" id="fusionProgress" role="status">正在准备研究任务…</p>'}</div>
    </article>`;
  }
  function save(report,markdown){
    const suffix=String(report.meta?.end||report.question||'研究').replace(/[^A-Za-z0-9一-龥-]/g,'').slice(0,24);
    const body=markdown?report.markdown:JSON.stringify(report,null,2);
    download(body,'EventLens_'+suffix+(markdown?'.md':'.json'),markdown?'text/markdown;charset=utf-8':'application/json');
  }
  return {settings,secret,route,clear,offer,configure,banner,request,transcript,map,log,save,states,statuses,
    hasFile:()=>!!attachment,forced:()=>mode==='research'};
})();
