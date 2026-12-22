'use strict';
const $ = id => document.getElementById(id);
const icon = name => `<svg class="ico" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.85" fill="none" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">${glyphs[name]}</svg>`;
document.querySelectorAll('[data-i]').forEach(n => n.innerHTML = icon(n.dataset.i));
const esc = x => String(x).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const fmt = (x, n = 2) => Number.isFinite(x) ? x.toFixed(n) : '—';
const signed = (x, n = 2) => (x > 0 ? '+' : '') + fmt(x, n);
const pct = (x, n = 1) => Number.isFinite(x) ? fmt(100 * x, n) + '%' : '—';
const change = x => Number.isFinite(x) ? `<span class="${x>=0?'positive':'negative'}">${signed(x)}%</span>` : '—';
const ci = m => `[${signed(m.ci_lo)}, ${signed(m.ci_hi)}]`;
const labels = {
  work: '研究工作台',
  radar: '异动雷达',
  predict: '预测实验室'
};
const agency = {
  radar: ['Radar', '异动筛查', '将主指数当日绝对涨跌幅和成交量分别与此前 120 个交易日比较。价格达标时启动复核，成交量也达标时追加执行核查。'],
  baseline: ['ChartLine', '市场基线', '在事件前 20 日至所选事后窗口末日，计算两组指数的累计收益、年化波动和最大回撤。数据未齐时只算已收盘部分。'],
  did: ['ArrowRightLeft', '风格分化 · DID', '用比较指数的事后均值减去事前 20 日均值，再扣掉主指数的同期变化。两个指数可能同时受影响，组间差异需要结合事前趋势解读。'],
  rdit: ['ChartScatter', '时间断点 · RDD', '在事件两侧对主指数分别做三角核加权局部线性回归，比较两条线在分界处的高度差。同期其他消息也可能造成跳跃。'],
  placebo: ['FlaskConical', '安慰剂检验', '把相同的双差计算移到事件前的多个假想日期，看类似大小的偏差在历史上有多常见。这些窗口有重叠，经验比例供参照。'],
  forecast: ['BrainCircuit', '走势预测', '用截至指定收盘的量价特征拟合逻辑回归，逐日往前滚动测试。五日区间使用历史波动率缩放后的经验分位数。']
};
let config, p, study, series = 'price',
  seq = 0,
  noticeTimer, chartObserver, discovery = null;
const name = code => config.names[code];
const label = () => config.events[p.event] || '自选交易日';
const unit = () => p.outcome === 'volume' ? '对数成交量点' : '日对数百分点';
const outcomeName = () => p.outcome === 'volume' ? '成交量' : '收益';
const button = (action, text, cls = 'secondary', glyph = '') => `<button class="${cls}" data-action="${action}">${glyph?icon(glyph):''}${text}</button>`;
const segment = (key, items, active, cls = '') => `<div class="seg ${cls}">${items.map(([v,t])=>`<button data-set="${key}" data-val="${v}" class="${v===active?'selected':''}" aria-pressed="${v===active}">${t}</button>`).join('')}</div>`;
const metrics = items => `<dl class="metrics">${items.map(([k,v])=>`<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>`;
const table = (headers, rows) => `<div class="scroll pad"><table><thead><tr>${headers.map(s=>`<th>${s}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(v=>`<td>${v}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const dataRow = (label, value) => `<div class="status-row"><span>${label}</span><strong>${value}</strong></div>`;

function notice(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => $('toast').hidden = true, 3000);
}

function panel(title, body) {
  $('panelTitle').textContent = title;
  if ($('explainPlot')) {
    chartObserver.unobserve($('explainPlot'));
    if (window.Plotly) Plotly.purge($('explainPlot'))
  }
  $('inside').innerHTML = body;
  $('panel').showModal();
  $('panel').scrollTop = 0;
}

function clearError() {
  $('boot').hidden = true;
  $('error').hidden = true;
  $('error').replaceChildren();
}

function fail(message, retry = null) {
  clearError();
  const banner = $('error');
  const text = document.createElement('span');
  text.textContent = message;
  if (study && !$('workspace').hidden) {
    const prev = document.createElement('small');
    prev.textContent = '下方仍是上次结果 · ' + labels[p.view] + ' · ' + name(p.control) + ' · ' + p.event + ' · 数据截至 ' + study.as_of;
    text.append(prev);
  }
  banner.append(text);
  if (retry) {
    const btn = document.createElement('button');
    btn.className = 'secondary';
    btn.id = 'retryLocal';
    btn.innerHTML = icon('RefreshCw') + '重新连接并重试';
    btn.onclick = () => {
      if (!btn.isConnected || btn.disabled) return;
      btn.disabled = true;
      retry();
    };
    banner.append(btn);
  }
  banner.hidden = false;
  banner.scrollIntoView({block:'nearest'});
}

class ConnectionError extends Error {}

async function requestData(action, options) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), action === 'note' ? 45000 : 20000);
  let resp, result;
  try {
    resp = await fetch('/api/' + action, {...options, signal:controller.signal});
    if (resp.status >= 500 || !resp.headers.get('content-type')?.includes('json')) throw Error();
    result = await resp.json();
    if (!result || typeof result !== 'object') throw Error();
    if (resp.ok && action === 'info' && (!result.defaults || !result.dates?.length || !result.names)) throw Error();
    if (resp.ok && ['parse','study'].includes(action) && !result.params) throw Error();
  } catch {
    const reason = controller.signal.aborted ? '本地服务响应超时。' : '未收到本地服务的完整回复。';
    throw new ConnectionError(reason + '请确认 EventLens 已启动，再重试。');
  } finally {
    clearTimeout(timer);
  }
  if (!resp.ok) throw Error(result.error || '请检查参数后重新运行。');
  return result;
}

function api(action, params, question, options = {}) {
  return requestData(action, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({params, question, ...options})
  });
}

function uid() {
  return globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,10);
}

function saved() {
  try {
    const runs = JSON.parse(localStorage.getItem('eventlens-runs-1') || '[]');
    if (!Array.isArray(runs)) return [];
    let changed = false;
    for (const r of runs) if (r && typeof r === 'object' && !r.id) { r.id = uid(); changed = true; }
    if (changed) {
      try { localStorage.setItem('eventlens-runs-1', JSON.stringify(runs)); } catch {}
    }
    return runs;
  } catch {
    return [];
  }
}

function remember() {
  const runs = saved().filter(r => JSON.stringify(r.params) !== JSON.stringify(p) || JSON.stringify(r.selection||null) !== JSON.stringify(discovery));
  runs.unshift({
    id: uid(),
    params: p,
    as_of: study.as_of,
    selection: discovery
  });
  try {
    localStorage.setItem('eventlens-runs-1', JSON.stringify(runs.slice(0, 24)))
  } catch {}
}

function routeParams(view) {
  if (view === 'radar') return {
    ...p,
    view,
    event: config.dates.at(-1),
    direction: 'all'
  };
  return {
    ...p,
    view
  };
}
// The visible example is also the value submitted from an empty form.
const examples = {
  work: '分析 2024-10-08 创业板和沪深300的成交量变化',
  radar: '扫描沪深300最近的大跌日',
  predict: '预测最新收盘后创业板次日涨跌'
};
let lastQuery = '', lastTask = null;
function syncQuestion() {
  const field = $('question'), query = field.value.trim();
  field.placeholder = (modelSettings.leadName()&&financeSkills.opts.mode==='auto'?'主 API 规划 · ':'示例：') + examples[p?.view || 'work'];
  if (!$('run').disabled) {
    $('run').innerHTML = icon('Play') + (query&&modelSettings.leadName()&&financeSkills.opts.mode==='auto'?'用 API 分析':!query ? '运行示例' : query === lastQuery ? '重新分析' : '运行分析');
  }
}

function resetQuestionBar() {
  $('run').disabled = $('settings').disabled = false;
  $('ask').removeAttribute('aria-busy');
  syncQuestion();
}
function showRunResult(repeat) {
  const answer = study.answer;
  if (!answer) throw new Error('未收到本次解读，请重新启动本地服务再运行。');
  const stamp = p.event + ' · ' + (p.view === 'work' ? name(p.treated) + ' / ' + name(p.control) : name(p.control));
  const detail = [...answer.paragraphs, ...answer.risks];
  const strip = $('queryResult');
  const meta = repeat ? '已重新计算' : '已运行';
  strip.innerHTML = `<div class="query-answer">
    <div class="query-meta">${icon('CircleCheck')}<strong>${meta}</strong> ${esc(stamp)}</div>
    <p>${esc(answer.headline)}</p>
    ${detail.length ? '<div id="queryDetail" hidden>'+detail.map(line=>'<p>'+esc(line)+'</p>').join('')+'</div>' : ''}
    </div><div class="row">
    ${detail.length ? '<button type="button" id="queryToggle" class="link" aria-expanded="false" aria-controls="queryDetail">展开依据</button>' : ''}
    ${button('ask-agent','转到 Agent 对话','secondary','BotMessageSquare')}</div>`;
  strip.hidden = false;
  const toggle = $('queryToggle');
  if (toggle) toggle.onclick = () => {
    const detail = $('queryDetail');
    detail.hidden = !detail.hidden;
    toggle.textContent = detail.hidden ? '展开依据' : '收起依据';
    toggle.setAttribute('aria-expanded',String(!detail.hidden));
  };
}

function guideAnswer(msg) {
  const controls = {
    work:['Layers','研究工作台','复盘事件、比较两组变化'],
    radar:['Radar','异动雷达','按涨跌和成交量找日期'],
    predict:['BrainCircuit','预测实验室','先猜涨跌，再揭晓结果'],
    book:['BookOpen','小组研究','核对原报告的方法和证据'],
    help:['CircleHelp','使用说明','查看步骤和演示自检'],
    api:['SlidersHorizontal','API 设置','选择服务商、模型和角色'],
    map:['Workflow','查看协作图','点成员看分工与证据'],
    history:['History','研究记录','恢复已保存的研究参数']
  };
  const actions=(msg.actions||[]).filter(k=>Object.hasOwn(controls,k));
  const parts=actions.map(k=>{
    const [glyph,title,desc]=controls[k];
    return `<button type="button" data-guide="${esc(k)}">${icon(glyph)}<span><b>${title}</b><small>${desc}</small></span>${icon('ChevronRight')}</button>`;
  });
  return (msg.answer?formatAssistantAnswer(msg.answer):'')+(parts.length?'<div class="help-choices">'+parts.join('')+'</div>':'');
}

function askWorkbench(text, fromExample = false) {
  if (!p || $('run').disabled) return;
  const query = text.trim() || examples[p.view];
  if(!fromExample&&text.trim()){
    return team.ask(p,discovery,query);
  }
  $('question').value = query;
  load(fromExample ? config.defaults : p, query, true, fromExample ? null : undefined);
}

async function load(params, query = '', top = false, selection = undefined, restoredSeries = null, focus = null, manual = null) {
  const token = ++seq;
  const cameFromChat = !$('conversation').hidden;
  const original = params, originalSelection = selection;
  const retry = () => load(original, query, top, originalSelection, restoredSeries, focus, manual);
  let intent = null;
  const previousQuery = lastQuery;
  $('queryResult').hidden = true;
  $('ask').setAttribute('aria-busy','true');
  $('settings').disabled = true;
  $('panel').close();
  clearError();
  $('boot').hidden = cameFromChat || !$('workspace').hidden;
  $('run').disabled = true;
  $('run').textContent = query ? '正在读题…' : '正在计算…';
  document.body.classList.add('busy');
  try {
    if (query) {
      const plan = await api('parse', params, query);
      if (token !== seq) return;
      if (plan.message) {
        panel(plan.message.title, guideAnswer(plan.message));
        return;
      }
      if (plan.report) {
        const {topic, day, outcome} = plan.report;
        await teamLibrary.open(topic, day, outcome);
        return;
      }
      params = plan.params;
      focus = plan.forecast_focus;
      intent = plan.intent;
      if (token === seq) $('run').textContent = '正在计算…';
      selection = plan.selection ?? selection;
    }
    if (token !== seq) return;
    if (manual) {
      intent = manual.task?.intent || ({work:'full',radar:'scan',predict:'future'})[params.view];
      focus = manual.task?.forecast_focus || null;
    }
    if (query && !intent) throw Error('本地服务版本较旧，请重启 EventLens 后刷新页面。');
    const result = await api('study', params, undefined, intent ? {intent,focus,oldGate:p?.cutoff} : {});
    if (token !== seq) return;
    if (restoredSeries) series = restoredSeries;
    else if (params.outcome !== p?.outcome || cameFromChat || query) series = params.view === 'work' ? params.outcome : 'price';
    // Same event, same provenance, even when the outcome, index or view changes.
    if (selection === undefined) selection = !cameFromChat && p?.event === result.params.event ? discovery : null;
    p = result.params;
    discovery = selection || null;
    study = discovery ? {...result, selection: discovery} : result;
    const typed = $('question').value.trim();
    lastQuery = query || (manual?.keepQuery ? manual.draft : '');
    lastTask = intent ? {intent, forecast_focus:focus} : null;
    if (!lastQuery && typed && (typed === previousQuery || typed === manual?.draft)) $('question').value = '';
    remember();
    eventLibrary.work(study,lastQuery);
    render();
    if (query || manual) showRunResult(!!query && query === previousQuery);
    if (p.view === 'predict' && study.forecast && focus) {
      if (focus === 'scores') $('scoreHelp').open = true;
      if (focus === 'range' || focus === 'accuracy') forecastAudit(focus === 'range' ? 'coverage' : 'accuracy');
      if (focus === 'scores') $('scoreHelp').scrollIntoView({block:'center'});
    }
    if (top && focus!=='scores') window.scrollTo({
      top: 0,
      behavior: 'smooth'
    });
  } catch (e) {
    if (token !== seq) return;
    if ($('control')) $('control').value = p.control;
    fail(e.message, e instanceof ConnectionError ? retry : null);
  } finally {
    if (token === seq) {
      document.body.classList.remove('busy');
      resetQuestionBar();
    }
  }
}

function suggestions() {
  const queries = ['找近一年沪深300跌幅最大的一天并分析', '扫描最近的大跌日', '预测九二四次日涨跌'];
  $('suggest').innerHTML = '<span>快速提问</span>' + queries.map(q => `<button data-ask="${q}">${q}</button>`).join('') +
    `<span class="end">${icon('Database')} 本地行情　${config.dates[0]} 至 ${config.dates.at(-1)}</span>`;
}

function calendarInput(id, value) {
  return `<input id="${id}" type="date" aria-label="交易日" min="${config.dates[0]}" max="${config.dates.at(-1)}" value="${value}" required>`;
}

function select(id, items, active) {
  return `<select id="${id}" aria-label="${id==='control'?'主指数':'选择参数'}">${Object.entries(items).map(([k,v])=>`<option value="${k}" ${String(active)===k?'selected':''}>${v}</option>`).join('')}</select>`;
}

function heading() {
  const work = p.view === 'work';
  const headline = work ? `<h1>${button('choose',label()+icon('ChevronDown'),'')}</h1>
    <button class="datebox" data-action="choose">${icon('CalendarDays')}${p.event}</button>` :
    `<h1>${labels[p.view]}</h1>${select('control',config.names,p.control)}
    <button class="datebox" data-action="choose">${icon('CalendarDays')}${p.view==='radar'?'截至 ':''}${p.event}${icon('ChevronDown')}</button>`;
  const available = config.dates.length - config.dates.indexOf(p.event);
  const days = [...new Set([1,5,10,15,20,p.stage+1].map(n => Math.min(n, available)))].sort((a,b) => a-b);
  const options = days.map(n => [n === available ? 19 : n - 1, n === 1 ? '事件日' : '第 ' + n + ' 日']);
  return `<div class="section-title"><div class="row">${headline}</div><div class="row">
    ${work?segment('stage',options,available<=p.stage+1?19:p.stage):button('latest','最新收盘','secondary','CalendarClock')}
    ${work?button('compare','对比设定','secondary','Scale'):''}
    ${p.view==='predict'?button('blind','随机盲测','primary','Dices'):''}
    ${button('report','研究简报','secondary','FileText')}</div></div>`;
}

function pickDate() {
  panel(p.view === 'work' ? '选择事件或自选交易日' : '切换观察日期', `
   <p class="muted">${config.dates[0]} 至 ${config.dates.at(-1)}，共 ${config.dates.length} 个交易日。自选日期仅作为比较分界。</p>
   <form id="dateForm" class="date-picker">${calendarInput('chosen',p.event)}<button class="primary">使用日期</button></form><div id="dateError" class="negative"></div>
   <div class="row">${button('random','随机交易日','secondary','Dices')}${button('latest','最新收盘','secondary','CalendarClock')}</div>
   <h3 class="subtle">研究案例</h3>${Object.entries(config.events).map(([d,v])=>`<button data-date="${d}" class="history">${v}<span class="muted">${d}　›</span></button>`).join('')}`);
  $('dateForm').onsubmit = e => {
    e.preventDefault();
    const day = $('chosen').value;
    if (!validateDate(day, 'dateError')) return;
    load({
      ...p,
      event: day,
      stage: 14
    });
  };
}

function validateDate(day, id) {
  if (config.dates.includes(day)) return true;
  const next = config.dates.find(d => d > day);
  $(id).innerHTML = `当天没有行情。${next?button('snap','改用下一交易日 '+next,'link'):''}`;
  if (next) $(id).querySelector('button').onclick = () => {
    ($('chosen') || $('event')).value = next;
    $(id).innerHTML = '';
  };
  return false;
}

function settings(base, draft, source, task = null, warning = '') {
  const field = (label, input) => `<label class="field">${label}${input}</label>`;
  panel('研究参数', `<form id="paramsForm">
    ${warning ? '<p class="note">'+esc(warning)+' 已保留上一组参数，可手动调整后运行。</p>' : draft && draft !== lastQuery ? '<p class="note">已从问题中识别参数，可在运行前修改。</p>' : ''}
    <div class="split">
    ${field('执行任务',select('task',labels,base.view))}
    ${field('事件日 / 预测起点',calendarInput('event',base.event))}
    ${field('主指数 · 断点与预测',select('mainCode',config.names,base.control))}
    ${field('比较指数 · 双差',select('treated',config.names,base.treated))}
    ${field('研究指标',select('outcome',{volume:'标准化对数成交量',return:'日对数收益'},base.outcome))}
    ${field('首日筛查门槛',select('cutoff',{3:'前 3 名',6:'前 6 名',12:'前 12 名'},base.cutoff))}
    ${field('DID 事后窗口',select('post',{5:'5 日',10:'10 日'},base.post))}
    ${field('RDD 单侧带宽',select('bandwidth',{10:'10 日',15:'15 日',20:'20 日'},base.bandwidth))}
    </div><p class="note">工作台按比较指数减主指数计算双差。雷达与预测只使用主指数截至所选日的行情。修改窗口后，工作台将推进至满足估计的收盘日。</p>
    <div class="negative" id="dateError"></div><button class="primary wide pad">应用并运行</button></form>`);
  const toggle = () => {
    ['treated', 'outcome', 'post', 'bandwidth'].forEach(k => $(k).disabled = $('task').value !== 'work');
    $('cutoff').disabled = $('task').value === 'predict';
  };
  $('task').onchange = toggle;
  toggle();
  $('paramsForm').onsubmit = e => {
    e.preventDefault();
    if (!validateDate($('event').value, 'dateError')) return;
    const t = {
      ...base,
      view: $('task').value,
      event: $('event').value,
      control: $('mainCode').value,
      treated: $('treated').value,
      outcome: $('outcome').value,
      post: +$('post').value,
      bandwidth: +$('bandwidth').value,
      cutoff: +$('cutoff').value
    };
    if (t.control === t.treated) {
      if (t.view === 'work') {
        $('dateError').textContent = '请选择不同的主指数和比较指数。';
        return
      }
      t.treated = t.control === '000300' ? '399006' : '000300';
    }
    if (t.event !== base.event) t.stage = t.bandwidth - 1;
    const keep = source && t.event === base.event ? source : null;
    const keepQuery = !!task && Object.keys(base).every(key => base[key] === t[key]);
    const manual = {draft, keepQuery, task:t.view === base.view ? task : null};
    load(t, '', true, keep, t.view === 'work' ? t.outcome : 'price', null, manual);
  };
}

function researchLink(key,x=p){
  const method=config?.methods?.[key];
  if(!method)return '';
  const [topic,title]=method;
  const day=config.events[x.event]?x.event:'2024-09-24';
  return `<button class="book-link" data-book="${esc(topic)}" data-day="${esc(day)}" data-outcome="${esc(x.outcome)}">${icon('BookOpen')}<span>小组原研究 · ${esc(title)}<small>${config.events[x.event]?'核对该案例的事后证据':'查看三个原案例，和自选日分开'} · 方法与原表</small></span>${icon('ChevronRight')}</button>`;
}

function agentList() {
  const a = study.research?.analysis || {};
  const ids = p.view === 'work' ? Object.keys(agency) : [p.view === 'predict' ? 'forecast' : 'radar'];
  const count = ids.filter(k => agentData(k)).length;
  const m = study.radar?.metrics,
    f = study.forecast?.metrics;
  const summaries = {
    radar: m?.review_today == null ? '历史样本不足' : m.extra_execution_review_today ? '价格、成交量双触发' : m.review_today ? '触发价格复核' : '未触发价格复核',
    baseline: '区间收益 ' + signed(a.baseline?.metrics.control_return_pct) + '%',
    did: '相对' + outcomeName() + ' ' + signed(a.did?.metrics.coef),
    rdit: name(p.control) + ' ' + signed(a.rdit?.metrics.coef),
    placebo: '绝对值超过 ' + fmt(a.placebo?.metrics.percentile, 1) + '% 的伪事件',
    forecast: '事件次日上涨概率 ' + pct(f?.up_probability, 2)
  };
  return `<article class="card agents"><div class="line"><div class="row">${icon('Workflow')}<h2>Agent 工作流</h2></div><span class="tag">${count} / ${ids.length} 完成</span></div>
   ${ids.map(k=>`<button class="agent ${agentData(k)?'':'pending'}" data-agent="${k}"><span class="badge">${icon(agentData(k)?agency[k][0]:'LockKeyhole')}</span><span class="detail"><strong>${agency[k][1]}</strong><small>${esc(agentData(k)?summaries[k]:pending(k))}</small></span>${icon('ChevronRight')}</button>`).join('')}
   <button class="log-btn" data-action="discuss"><span class="row">${icon('BotMessageSquare')}带着本页参数追问主 Agent</span>${icon('ChevronRight')}</button>
   <button class="log-btn" data-action="event-report"><span class="row">${icon('FileText')}本次研究报告</span>${icon('ChevronRight')}</button><button class="log-btn" data-action="log"><span class="row">${icon('SquareTerminal')}运行日志与数据来源</span>${icon('ChevronRight')}</button></article>`;
}

function agentData(key) {
  return study.research?.analysis[key] || study[key]
}

function pending(key) {
  return study.research?.pending[key] || study.errors[key] || study.errors.research || '当前不可用'
}

function home() {
  const r = study.research,
    m = study.radar?.metrics;
  if (!r || !m) return `<div class="err">${esc(Object.values(study.errors).join(' '))}</div>`;
  const stages = config.dates.indexOf(study.as_of) - config.dates.indexOf(p.event) + 1;
  return `${checkpoints.render()}<div class="layout"><div class="stack">
    <article class="card"><div class="line charthead"><h2>${name(p.control)} · 事件日行情</h2>
    ${segment('series',[['price','走势'],['return','日收益'],['volume','成交量']],series)}</div>
    ${metrics([['收盘点位',fmt(m.close)],['当日涨跌幅',change(m.return_pct)],['成交量倍数',fmt(m.volume_multiple)+'<small>倍</small>'],['绝对涨跌幅排名',(m.price_rank??'—')+'<small>/ 121</small>']])}
    <div class="legend axis"><span><i style="background:#a52c4e"></i>${name(p.control)}</span><span><i style="background:#0b887e"></i>${name(p.treated)}</span><span class="fine">${{price:'相对事件前收盘的累计涨跌',volume:'日成交量 · 亿手',return:'日对数收益 · 百分点'}[series]}</span></div>
    <div id="mainChart" class="plot"></div>
    <div class="line cardfoot"><span class="row muted">${icon('CalendarClock')}截至 ${study.as_of} 收盘 · 第 ${stages} 个交易日</span>
    ${button('choose','切换日期','link','CalendarDays')}</div></article>
    ${researchPanel()}
    ${sensitivity()}
    </div><aside class="stack">${agentList()}${triage()}${forecastCard()}</aside></div>`;
}

function didText(m) {
  const direction = m.coef > 0 ? '高于' : m.coef < 0 ? '低于' : '等于';
  const bothUp = m.treated_post > m.treated_pre && m.control_post > m.control_pre;
  const bothDown = m.treated_post < m.treated_pre && m.control_post < m.control_pre;
  if (p.outcome === 'volume' && (bothUp || bothDown)) {
    const difference = (bothUp ? m.coef : -m.coef) > 0 ? '更大' : '更小';
    return '事件起 ' + p.post + ' 日，两组指数均' + (bothUp ? '放量' : '缩量') + '。' + name(p.treated) + '的变化幅度比' + name(p.control) + difference + '，双差为 ' + signed(m.coef) + ' 个对数成交量点。';
  }
  return `事件起 ${p.post} 日对比事前 20 日，${name(p.treated)}的日均${outcomeName()}指标变化${direction}${name(p.control)}，差值 ${signed(m.coef)} 个${unit()}。`;
}

function researchPanel() {
  const a = study.research.analysis,
    d = a.did?.metrics,
    rd = a.rdit?.metrics;
  return `<article class="card"><div class="line"><h2>事件影响分析</h2>${segment('outcome',[['volume','成交量'],['return','收益率']],p.outcome,'smallseg')}</div>
  ${d?`<p class="insight">${didText(d)}${d.ci_lo<=0&&d.ci_hi>=0?'本次区间包含零，差异方向仍不确定。':''}</p>`:`<p class="note">${pending('did')} 可先查看首日异常和当时的预测。</p>`}
  <div class="split pad">
    ${[['did','双重差分 · '+p.post+' 日',d],['rdit','主指数断点 · 单侧 '+p.bandwidth+' 日',rd]].map(([key,title,m])=>`<div class="note" style="margin:0"><div class="line">${title}<button class="link" data-agent="${key}">详情</button></div>${m?`<div class="big ${m.coef>0?'positive':'negative'}">${signed(m.coef)}</div>95% 区间 ${ci(m)}`:pending(key)}</div>`).join('')}
  </div>
  ${d&&d.pretrend_p<.05?'<p class="reason">两组事前趋势存在差异，双差的因果解释需要谨慎。</p>':''}
  <p class="fine pad">${unit()} · 双差看两组之差，断点看${name(p.control)}自身。${!config.events[p.event]?'自选日期仅定义比较分界，不能自动归因。':''}</p></article>`;
}

function sensitivity() {
  const r = study.research,
    pl = r.analysis.placebo;
  if (!pl) return '';
  const m = pl.metrics;
  return `<article class="card"><div class="line"><h2>这次变化在历史上常见吗？</h2>${button('placebo','检验详情','link','FlaskConical')}</div>
 <p class="insight">${pl.conclusion}</p><div id="distribution" class="plot small"></div>
 <p class="fine">同样本长度的历史窗口会相互重叠。图中竖线标记本次双差，尾部比例仅作历史参照。</p>
 <details><summary>比较不同窗口与同口径断点</summary>${windowsTable()}</details></article>`;
}

function windowsTable() {
  const r = study.research;
  const values = Object.entries(r.windows).flatMap(([k, arr]) => arr.map(m => [k === 'did' ? '双差' : '主指数断点', m.days + ' 日', signed(m.coef), ci(m)]));
  if (r.gap_rdit) values.push(['组差断点', r.gap_rdit.days + ' 日', signed(r.gap_rdit.coef), ci(r.gap_rdit)]);
  return table(['方法', '窗口', '估计', '95% 区间'], values) + '<p class="fine pad">只列出已获得完整窗口的估计。组差断点与双差使用相同的指数差，分别衡量边界跳跃与前后平均变化。</p>';
}

function triage() {
  const a = study.radar;
  if (!a) return '';
  const m = a.metrics;
  return `<article class="card"><div class="line"><h2>首日复核门槛</h2>${segment('cutoff',[3,6,12].map(n=>[n,'前 '+n]),p.cutoff,'smallseg')}</div>
 <p class="muted tight">${a.conclusion.split('。')[0]}。</p>
 ${a.thresholds.map(t=>`<div class="barlabels pad"><span class="${t.cutoff===p.cutoff?'selected-text':''}">前 ${t.cutoff} 名</span><strong>${t.price_review_days??'—'} 天</strong></div><div class="bar"><b style="width:${100*t.price_review_days/Math.max(1,...a.thresholds.map(z=>z.price_review_days))}%"></b></div>`).join('')}
 <p class="fine pad">事前 ${m.prior_days} 个有效交易日内触发的价格复核天数。所选门槛下，${m.price_and_volume_days??'—'} 天同时触发成交核查。</p></article>`;
}

function forecastCard() {
  const m = study.forecast?.metrics;
  return m ? `<article class="card"><h2>事件日收盘预测</h2><div class="big wine">${probLabel(m.up_probability)}</div><p class="muted">${name(p.control)}次日上涨概率</p><p class="fine tight">过去 ${m.n_test} 次样本外 AUC 为 ${fmt(m.auc,3)}。</p>${button('predict','验证这次预测','secondary wide pad','BrainCircuit')}</article>` : '';
}

// Only the selection rule is passed on. Never include a matched date's future returns.
function candidateContext(origin, day, kind) {
  const available = config.dates.indexOf(origin.event) - config.dates.indexOf(day);
  const stage = [14,9,4,0].find(v => v <= available) ?? 0;
  return {
    params: {...origin, event:day, stage, view:'work'},
    selection: {kind, code:origin.control, end:origin.event, cutoff:origin.cutoff, direction:origin.direction}
  };
}

function candidateButtons(day, kind) {
  return `<span class="candidate-actions"><button class="link" data-study="${day}" data-origin="${kind}">研究此日</button><button class="link" data-study="${day}" data-origin="${kind}" data-forecast-day>预测</button></span>`;
}

function radarPage() {
  const a = study.radar;
  if (!a) return `<p class="err">${esc(pending('radar'))}</p>`;
  const m = a.metrics;
  return `<div class="layout"><div class="stack">
 <article class="card"><div class="line"><h2>${name(p.control)} · 波动扫描</h2>
 ${segment('direction',[['all','全部'],['up','上涨'],['down','下跌']],p.direction,'smallseg')}</div>
 <p class="muted tight">标记近 121 日中，滚动绝对涨跌幅排名进入前 ${p.cutoff} 的交易日。点选异动查看研究，也可在表中按当日收盘做预测。</p>
 <div class="plot" id="scanChart"></div>
 <div class="line cardfoot"><span class="muted">截至所选日 · 最近 ${a.alerts.length} 条</span>${button('latest','回到最新','link','RefreshCw')}</div>
 <div style="max-height:340px;overflow:auto">${a.alerts.length?table(['交易日','涨跌幅','量比¹','价格排名','成交量排名','分析'],a.alerts.map(x=>[x.date,change(x.return_pct),fmt(x.volume_multiple),x.price_rank,x.volume_rank,candidateButtons(x.date, 'alert')])):'<p class="note">这段历史内没有满足当前门槛的日期。可放宽门槛或选择较晚的截止日。</p>'}</div>
 <p class="fine tight">¹ 当日成交量与此前第 60 至 21 个交易日几何均量之比。排名包含当日。</p></article>
 <article class="card"><h2>和 ${p.event} 相似的交易日</h2>
 ${a.analogs.length?`<p class="narrative">最接近的 ${m.analog_count} 个同向样本，随后 5 日平均收益 ${change(m.analog_mean_5d_pct)}，上涨比例 ${fmt(m.analog_up_pct,1)}%。同期全部 ${m.baseline_count} 个可比较窗口的上涨比例为 ${fmt(m.baseline_up_pct,1)}%。</p><div class="plot small" id="analogChart"></div>
 ${table(['日期','当天涨跌','随后 5 日','截至',''],a.analogs.map(x=>[x.date,change(x.return_pct),change(x.forward_5d_pct),x.end_date,candidateButtons(x.date, 'analog')]))}`:'<p class="note">暂无已完成的同向历史窗口。</p>'}
 <p class="fine pad">${a.method}</p></article>
 </div><aside class="stack">${triage()}<article class="card"><h2>${p.event} 的收盘信号</h2>
 ${dataRow('当日涨跌',change(m.return_pct))}${dataRow('绝对涨跌排名',m.price_rank??'—')}${dataRow('成交量排名',m.volume_rank??'—')}
 ${button('work','以这一天发起研究','primary wide pad','ScanSearch')}${button('predict','在此时点预测','secondary wide tight','BrainCircuit')}</article>
 ${agentList()}</aside></div>`;
}

function probLabel(probability) {
  if(probability!==.5 && pct(probability,2)==='50.00%')return probability<.5?'略低于 50%':'略高于 50%';
  return pct(probability,2);
}
function accuracyPanel(a) {
  const m = a.metrics;
  const delta=m.model_only-m.base_only, wins=m.both_right+m.model_only;
  const baseWins=m.both_right+m.base_only;
  const versus=delta===0?'与历史基准持平':(delta>0?'比历史基准多判对 ':'比历史基准少判对 ')+Math.abs(delta)+' 天';
  const difference=100*(m.accuracy-.5);
  const random=difference===0?'与随机猜测的期望相同':(difference>0?'高于':'低于')+'抛硬币期望 '+fmt(Math.abs(difference),2)+' 个百分点';
  return `<div class="direction-report">
    <div class="line"><h2>过去 ${m.n_test} 次，模型判对 ${wins} 次</h2>${button('audit-direction','核对逐日结果','secondary','ListChecks')}</div>
    <p class="fine tight">${a.validation.start} 至 ${a.validation.end} · 样本外方向准确率</p>
    <div class="rate-strip">
      <div><small>逻辑回归</small><strong>${pct(m.accuracy,2)}</strong><span>${wins} / ${m.n_test} 次</span></div>
      <div><small>历史频率基准</small><strong>${pct(m.base_accuracy,2)}</strong><span>${baseWins} / ${m.n_test} 次</span></div>
      <div><small>随机猜测期望</small><strong>50%</strong><span>正反各半的硬币</span></div>
    </div>
    <div class="verdict">这段时间${versus}，${random}。单个窗口的成绩不能证明长期优势。</div>
  </div>`;
}

function predictPage() {
  const a = study.forecast;
  if (!a) return `<article class="card"><h2>无法进行本次预测</h2><p class="note">${esc(pending('forecast'))}</p>${button('latest','使用最新收盘','primary pad')}</article>`;
  const m = a.metrics;
  const comparison = m.brier < m.base_brier ? '低于' : '不低于';
  return `<div class="layout prediction-grid"><div class="stack">
 <article class="card"><div class="line"><h2>${name(p.control)} · 收盘后预测</h2><span class="tag">仅使用截至 ${p.event} 的行情</span></div>
 <div class="split pad"><div class="note" style="margin:0">下一交易日上涨概率<div class="big wine">${probLabel(m.up_probability)}</div>
 <div class="bar forecast-meter"><b style="width:${pct(m.up_probability)}"></b></div>
 <p class="signal-text">${m.up_probability>=.5?'判涨':'判为持平或下跌'}，距 50% 判定线 ${fmt(Math.abs(m.up_probability-.5)*100,2)} 个百分点。</p><div class="line"><span>训练期上涨比例 ${pct(m.base_probability,2)}</span>
 ${a.explanation?button('sensitivity','拆解概率','link','SlidersHorizontal'):''}</div></div>
 <div class="note" style="margin:0">未来 5 日累计收益 · 80% 经验区间<div class="big" style="font-size:clamp(21px,1.8vw,29px)">${signed(m.return_5d_lo_pct)}% 至 ${signed(m.return_5d_hi_pct)}%</div>
 <div class="line tight"><span>历史覆盖 ${m.inside_5d} / ${m.n_test_5d} 个窗口（${pct(m.coverage_5d)}）</span>
 ${button('audit-range','核对区间','link','ListChecks')}</div></div></div>
 <div id="revealBlock" class="subtle"><div class="line"><div><h3>回到 ${p.event} 收盘，你判断次日会涨吗？</h3><p class="fine tight">先做判断，再与模型一起核对真实行情。</p></div>
 ${p.event===config.dates.at(-1)?'<span class="tag gray">缓存尚无后续行情</span>':`<div class="row">${button('guess-up','会上涨','secondary','TrendingUp')}${button('guess-down','持平或下跌','secondary','TrendingDown')}${button('reveal','揭晓结果','primary','Eye')}</div>`}</div></div></article>
 <article class="card">${accuracyPanel(a)}
 <p class="fine pad">两者有 ${m.model_only+m.base_only} 天判断不同。模型单独判对 ${m.model_only} 天，基准单独判对 ${m.base_only} 天。</p>
 <div class="legend"><span><i style="background:#a52c4e"></i>模型预测的上涨概率</span><span><i style="background:#0b887e"></i>滚动历史上涨频率</span></div><div id="validation" class="plot small"></div>
 <p class="note">AUC 为 ${fmt(m.auc,3)}。样本外概率误差（Brier）为 ${fmt(m.brier,4)}，${comparison}历史频率基准 ${fmt(m.base_brier,4)}，越小越好。${Math.abs(m.auc-.5)<.055?'AUC 接近 0.5，区分涨跌的能力接近随机。':'AUC 的随机参照值为 0.5。'} 极端消息可能令历史区间失效。</p>
 <details id="scoreHelp"><summary>准确率、AUC 和 Brier 分别看什么？</summary>
 <p class="note">方向准确率看猜对多少天。基准只用每次训练时的历史上涨比例，和模型一样，达到 50% 才判涨。实际有 ${m.up_days} 天上涨，模型判涨 ${m.model_up} 天，基准判涨 ${m.base_up} 天。</p>
 <p class="note">AUC 看排序。从上涨日和未涨日各取一天，模型给上涨日更高概率的比例约为 ${pct(m.auc)}，并列算半次。Brier 看概率误差，上涨记 1，其他记 0，预测值离真实结果越远，得分越高。</p></details></article></div>
 <aside class="stack"><article class="card"><h2>方向模型</h2><h3 class="model-name">逻辑回归 · L2 正则化</h3>
 <p class="fine">走势预测 Agent 在每个收盘日重新拟合模型。其余成员负责研究和核验，切换对话 API 不会改变预测值。</p>
 ${dataRow('本次训练',m.n_train+' 个已知结果')}${dataRow('滚动样本上限','504 个')}
 ${dataRow('输入','量价特征 · 5 项')}${dataRow('判涨阈值','50%')}${dataRow('20 日年化波动',fmt(m.ann_vol_pct,1)+'%')}<p class="fine pad">输入为 1、5、20 日对数收益，20 日波动率及相对成交量。次日收盘价更高记为上涨。五日区间另用历史收益分位数估计。</p>
 ${button('random','随机换一个交易日','secondary wide pad','Dices')}${button('work','复盘这一天','secondary wide tight','CalendarDays')}</article>${agentList()}</aside></div>`;
}
async function reveal(guess) {
  if (document.body.classList.contains('busy')) return;
  const current = study, token = ++seq;
  clearError();
  let result;
  try {
    result = await api('reveal', p);
  } catch (err) {
    if (token === seq && current === study) fail(err.message, err instanceof ConnectionError ? () => reveal(guess) : null);
    return;
  }
  if (token !== seq || current !== study || !$('revealBlock')) return;
  const m = study.forecast.metrics,
    tomorrow = result[1],
    week = result[5];
  if (!tomorrow) {
    notice('尚无后续行情');
    return
  }
  const up = tomorrow.value > 0;

  $('revealBlock').innerHTML = `<div class="line"><h3>${tomorrow.date} 实际收盘　${change(tomorrow.value)}</h3>${button('hide','收起结果','link')}</div>
 <p class="tight">${guess==='reveal'?'':('你的判断'+((guess==='guess-up')===up?'正确':'有误')+'。')}按 50% 阈值，模型方向${(m.up_probability>=.5)===up?'正确':'有误'}。${week?`至 ${week.date}，累计涨跌 ${change(week.value)}，${week.value>=m.return_5d_lo_pct&&week.value<=m.return_5d_hi_pct?'落在':'超出'}本次五日区间。`:'五日结果尚未收齐。'}</p><p class="fine">以上为事后验证，不进入本次模型训练。</p>`;
}

const PLOTLY_URL = '/studio/plotly.min.js';
let plotlyLoad = null;
function loadPlotly() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  if (!plotlyLoad) {
    plotlyLoad = new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = PLOTLY_URL;
      el.onload = () => window.Plotly ? resolve(window.Plotly) : reject(new Error('图表组件未初始化'));
      el.onerror = () => {
        plotlyLoad = null;
        reject(new Error('图表组件加载失败'));
      };
      document.head.appendChild(el);
    });
  }
  return plotlyLoad;
}
function chart(id, traces, overrides = {}) {
  const el = $(id);
  if (!el) return;
  const axes = {
    fixedrange: true,
    showgrid: false,
    zeroline: false,
    tickfont: {
      size: 12,
      color: '#717c8f'
    },
    automargin: true
  };
  const layout = {
    margin: {
      l: 20,
      r: 20,
      t: 16,
      b: 26
    },
    showlegend: false,
    hovermode: 'x unified',
    font: {
      family: 'Arial, PingFang SC, sans-serif',
      size: 13,
      color: '#344054'
    },
    paper_bgcolor: 'transparent',
    plot_bgcolor: 'transparent',
    hoverlabel: {
      bgcolor: '#fff',
      bordercolor: '#e0e4eb',
      font: {
        size: 13,
        color: '#212a39'
      }
    },
    xaxis: {
      ...axes,
      ...overrides.xaxis
    },
    yaxis: {
      ...axes,
      showgrid: true,
      gridcolor: '#ebeef2',
      nticks: 6,
      ...overrides.yaxis
    },
    shapes: overrides.shapes || [],
    annotations: overrides.annotations || []
  };
  const draw = () => {
    el.querySelector('.chart-wait')?.remove();
    return (window.renderEventPlot || Plotly.newPlot)(el, traces, layout, {
      displayModeBar: false,
      responsive: true,
      scrollZoom: false
    });
  };
  if (window.Plotly) {
    draw();
  } else {
    el.innerHTML = '<p class="fine chart-wait">图表组件加载中…</p>';
    loadPlotly().then(() => {
      if (el.isConnected) draw();
    }).catch(() => {
      if (el.isConnected) el.innerHTML = '<p class="fine chart-wait">图表组件没能加载，请刷新页面再试。</p>';
    });
  }
  chartObserver.observe(el);
}
const wine = '#a52c4e',
  teal = '#0b887e';

function trace(x, y, name, color, suffix = '%', width = 2.4) {
  return {
    x,
    y,
    name,
    type: 'scatter',
    mode: 'lines',
    line: {
      width,
      color
    },
    hovertemplate: '%{y:.2f}' + suffix + '<extra>' + name + '</extra>'
  };
}

function timeTicks(days, n = 6) {
  const ticks = days.filter((d, i) => i % Math.max(1, Math.ceil(days.length / n)) === 0);
  return {
    type: 'category',
    tickmode: 'array',
    tickvals: ticks,
    ticktext: ticks.map(x => x.slice(5)),
    tickangle: 0
  };
}

function plots() {
  if ($('mainChart')) {
    const path = study.research.path,
      days = path.map(x => x.date),
      base = path.find(v => v.t === -1) || path[0];
    const values = ['control', 'treated'].map((k, i) => {
      const y = path.map(v => series === 'price' ? (v[k + '_close'] / base[k + '_close'] - 1) * 100 : series === 'volume' ? v[k + '_volume_raw'] / 1e8 : v[k + '_return']);
      const line = trace(days, y, name(p[k]), i ? teal : wine, series === 'price' ? '%' : series === 'volume' ? ' 亿手' : '');
      if (series === 'volume') return {
        ...line,
        type: 'bar',
        marker: {
          color: i ? teal : wine
        },
        opacity: .86
      };
      return {
        ...line,
        mode: 'lines+markers',
        marker: {
          size: path.map(v => v.t === 0 ? 9 : 3),
          color: i ? teal : wine
        },
        fill: series === 'price' ? 'tozeroy' : 'none',
        fillcolor: i ? 'rgba(14,134,128,.055)' : 'rgba(169,44,79,.045)'
      };
    });
    const eventIndex = days.indexOf(p.event);
    chart('mainChart', values, {
      xaxis: timeTicks(days, 7),
      yaxis: {
        ticksuffix: series === 'price' ? '%' : '',
        zeroline: true,
        zerolinecolor: '#c6ced9'
      },
      shapes: [{
        type: 'line',
        x0: eventIndex,
        x1: eventIndex,
        yref: 'paper',
        y0: 0,
        y1: 1,
        line: {
          dash: 'dot',
          width: 1.4,
          color: '#a66677'
        }
      }],
      annotations: [{
        x: eventIndex,
        y: 1,
        yref: 'paper',
        text: '事件日 ' + p.event.slice(5),
        showarrow: false,
        xanchor: 'right',
        xshift: -3,
        bgcolor: '#fcf0f4',
        font: {
          size: 12,
          color: wine
        },
        borderpad: 4
      }]
    });
    if ($('distribution')) {
      const a = study.research.analysis.placebo;
      const v = a.metrics.observed;
      chart('distribution', [{
        x: a.distribution.map(d => d.coef),
        type: 'histogram',
        name: '伪事件数',
        marker: {
          color: '#7296a9',
          line: {
            color: 'white',
            width: 1
          }
        }
      }], {
        xaxis: {
          type: 'linear'
        },
        shapes: [{
          type: 'line',
          x0: v,
          x1: v,
          y0: 0,
          y1: 1,
          yref: 'paper',
          line: {
            color: wine,
            width: 2
          }
        }],
        annotations: [{
          x: v,
          y: 1,
          yref: 'paper',
          text: signed(v),
          showarrow: false,
          bgcolor: '#fff',
          font: {
            color: wine
          }
        }]
      });
    }
  }
  if ($('scanChart')) {
    const history = study.radar.history,
      hits = history.filter(v => v.price_rank != null && v.price_rank <= p.cutoff && (p.direction === 'all' || (p.direction === 'up' ? v.return_pct > 0 : v.return_pct < 0)));
    const days = history.map(x => x.date);
    chart('scanChart', [trace(days, history.map(x => x.close), name(p.control), '#526586', ''), {
      x: hits.map(x => x.date),
      y: hits.map(x => x.close),
      text: hits.map(x => signed(x.return_pct) + '%'),
      type: 'scatter',
      mode: 'markers',
      name: '异动',
      marker: {
        color: hits.map(x => x.return_pct > 0 ? wine : teal),
        size: 11,
        line: {
          width: 1,
          color: '#fff'
        }
      },
      hovertemplate: '%{text}<extra>查看研究</extra>'
    }], {
      xaxis: timeTicks(days, 7)
    });
    $('scanChart').on('plotly_click', ev => {
      const day = ev.points[0]?.x;
      if (!config.dates.includes(day)) return;
      const picked = candidateContext(p, day, hits.some(hit => hit.date===day) ? 'alert' : 'chart');
      load(picked.params, '', true, picked.selection);
    });
    if ($('analogChart')) chart('analogChart', study.radar.analogs.map(v => trace([0, 1, 2, 3, 4, 5], v.path, v.date, v.forward_5d_pct > 0 ? wine : teal, '%', 1.6)), {
      xaxis: {
        tickprefix: 'T+',
        dtick: 1
      },
      yaxis: {
        ticksuffix: '%'
      }
    });
  }
  if ($('validation')) {
    const list = study.forecast.history,
      days = list.map(x => x.date);
    chart('validation', [trace(days, list.map(x => 100 * x.up_probability), '模型', wine, '%', 1.7), trace(days, list.map(x => 100 * x.base_probability), '基准', teal, '%', 1.8)], {
      xaxis: timeTicks(days, 7),
      yaxis: {
        ticksuffix: '%'
      }
    });
  }
}

function selectionText(s, x) {
  if (!s) return '';
  const market = name(s.code || x.control);
  const warning = '这是事后选样，不能用这一次的结果评价预测能力。';
  if (s.kind==='analog') return `以 ${s.end} 的${market}行情为参照，按涨跌、量比和事前走势选出相似日 ${x.event}。${warning}`;
  if (s.kind==='alert') {
    const side = {up:'上涨',down:'下跌',all:'全部'}[s.direction];
    return `截至 ${s.end}，从${market}的${side}异动中选出 ${x.event}，当天绝对涨跌幅进入滚动 121 日前 ${s.cutoff} 名。${warning}`;
  }
  if (s.kind==='chart') return `从截至 ${s.end} 的${market}走势图中手动选取 ${x.event}。${warning}`;
  return `截至 ${s.end}，搜索了 ${s.count} 个交易日。${market}${s.method}的日期为 ${x.event}（${signed(s.value)}%）。${warning}`;
}

function discoverySummary() {
  return selectionText(discovery, p);
}

function selectionBanner() {
  if (!discovery) return '';
  const back = discovery.kind ? button('restore-radar','返回筛选结果','link','Radar') : '';
  return `<div class="status origin-banner"><span>${esc(discoverySummary())}</span>${back}</div>`;
}

function render() {
  clearError();
  $('conversation').hidden = true;
  $('workspace').hidden = false;
  document.body.classList.remove('in-chat');
  history.replaceState(null,'',researchRoutes.fragment(p,series,discovery));
  if (chartObserver) chartObserver.disconnect();
  chartObserver = new ResizeObserver(entries => {
    for (const {
        target
      }
      of entries)
      if (window.Plotly && target.isConnected && target.clientWidth) Plotly.Plots.resize(target)
  });
  if (window.Plotly) document.querySelectorAll('.js-plotly-plot').forEach(el => Plotly.purge(el));
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('active', b.dataset.view === p.view));
  $('layer').innerHTML = selectionBanner() + viewGuide.render() + heading() + ({
    work: home,
    radar: radarPage,
    predict: predictPage
  } [p.view])();
  if ($('control')) $('control').onchange = e => load({
    ...p,
    control: e.target.value,
    treated: e.target.value === p.treated ? p.control : p.treated
  });
  plots();
}

function download(content, title, type) {
  const blob = new Blob([content], {
    type
  });
  const url = URL.createObjectURL(blob),
    a = document.createElement('a');
  a.href = url;
  a.download = title;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
}

function inspect(key) {
  const a = agentData(key);
  const [glyph, title, description] = agency[key];
  if (!a) {
    panel(title, `<p>${description}</p><div class="note">${esc(pending(key))}</div>${researchLink(key)}${button('choose','更换观察日期','secondary pad','CalendarDays')}`);
    return;
  }
  const m = a.metrics;
  let body = '';
  if (key === 'baseline') {
    body = table(['指数', '累计收益', '年化波动', '最大回撤'], ['control', 'treated'].map(s => [name(p[s]), change(m[s + '_return_pct']), fmt(m[s + '_ann_vol_pct']) + '%', fmt(m[s + '_drawdown_pct']) + '%']));
  }
  if (key === 'radar') {
    body = dataRow('价格排名', m.price_rank ?? '样本不足') + dataRow('成交量排名', m.volume_rank ?? '样本不足') +
      dataRow('复核量', m.prior_days ? m.price_review_days + ' / ' + m.prior_days + ' 天' : '样本不足') + button('radar', '查看同向历史样本', 'secondary pad', 'Radar');
  }
  if (key === 'did' || key === 'rdit') {
    const legend = key === 'did' ?
      '<span><i style="background:#a52c4e"></i>' + name(p.control) + '</span><span><i style="background:#0b887e"></i>' + name(p.treated) + '</span><span>┄ 等幅变化参照</span>' :
      '<span><i style="background:#0b887e"></i>事件前拟合</span><span><i style="background:#a52c4e"></i>事件后拟合</span>';
    const explanation = key === 'did' ?
      '如果两组变化幅度相同，' + name(p.treated) + '的事后均值应为 ' + signed(m.treated_pre + m.control_post - m.control_pre) + '。实测 ' + signed(m.treated_post) + '，两者相差 ' + signed(m.coef) + ' 个' + unit() + '。' :
      '灰点是' + name(p.control) + '的实际观测。分界处右边拟合值减左边拟合值，得到 ' + signed(m.coef) + ' 个' + unit() + '。靠近事件的交易日权重更高。';
    body = '<div class="legend pad">' + legend + '</div><div class="plot small" id="explainPlot"></div><p class="note">' + explanation + '</p>';
    body += dataRow('估计值 · ' + unit(), signed(m.coef, 3)) + dataRow('95% 区间', ci(m)) + dataRow('HAC 标准误', fmt(m.se, 3)) + dataRow('未校正 p 值', m.p.toPrecision(3));
    if (key === 'did') {
      body += table(['指数', '事前 20 日', '事后 ' + p.post + ' 日', '变化'], ['treated', 'control'].map(s => [name(p[s]), signed(m[s + '_pre']), signed(m[s + '_post']), signed(m[s + '_post'] - m[s + '_pre'])])) +
        `<p>${didText(m)}</p><p class="note">事前趋势联合检验 p = ${m.pretrend_p.toPrecision(3)}。${m.pretrend_p<.05?'事前差异显著，平行趋势假设存疑。':'尚未发现显著事前差异，短样本的检验力有限。'}</p>`;
    }
    body += '<h3>不同窗口估计</h3>' + windowsTable();
  }
  if (key === 'placebo') body = dataRow('绝对值低于本次的比例', fmt(m.percentile, 1) + '%') + dataRow('加一修正的经验尾部比例', pct(m.tail_p, 2)) + '<p>尾部比例 =（达到或超过本次的窗口数 + 1）/（历史窗口数 + 1）。</p>';
  if (key === 'forecast') body = dataRow('样本外 AUC', fmt(m.auc, 3)) + dataRow('五日区间历史覆盖', pct(m.coverage_5d)) + '<div class="row">' + button('predict', '验证当时的预测', 'secondary pad', 'BrainCircuit') + (a.explanation ? button('sensitivity','拆解概率','secondary pad','SlidersHorizontal') : '') + '</div>';
  const simplified = Object.fromEntries(['agent', 'as_of', 'universe', 'params', 'metrics', 'conclusion', 'risk'].map(k => [k, a[k]]));
  panel(title + ' Agent', `<div class="row"><span class="tag">${icon('CircleCheck')} 已完成</span><span class="muted">${a.universe.map(name).join(' / ')} · 截至 ${a.as_of}</span></div>
 <h3>计算逻辑</h3><p>${description}</p>${body}<p class="note">${esc(a.conclusion)}</p><h3>解释边界</h3><p>${esc(a.risk.join(' '))}</p>
 ${researchLink(key)}<details><summary>查看标准 JSON 输出</summary><pre>${esc(JSON.stringify(simplified,null,2))}</pre></details>
 ${button('json-'+key,'导出本次 Agent 结果','secondary','Download')}`);
  if (key === 'did' || key === 'rdit') explanationChart(key, m);
}

function logPanel() {
  const src = study.research?.data_info;
  panel('运行日志与数据来源', `<p>本地规则调度 · ${labels[p.view]} · ${p.event} · ${name(p.control)}</p>
 ` + study.log.map(x => dataRow(x.name, esc(x.status) + ' · ' + x.ms + ' ms')).join('') +
    Object.entries(study.research?.pending || {}).map(([k, v]) => dataRow(agency[k][1], esc(v))).join('') +
    `<h3>行情来源</h3><p>腾讯日线与新浪核验记录，课程小组缓存。${config.dates[0]} 至 ${config.dates.at(-1)}。异动与预测读取本地 CSV，事件分析通过 DuckDB 按截止日取数。</p>
 ${src?`<p>${esc(src.event_name)} · ${esc(src.source)}。${src.news_source.startsWith('https://')?`<a class="link" href="${esc(src.news_source)}" target="_blank" rel="noopener">查看事件来源</a>`:''}</p>`:''}
 <p>异动与预测以 ${p.event} 收盘为准；当前页面的最晚观测日为 ${study.as_of}。相同参数的雷达和预测结果会复用本地缓存。</p>
 <details><summary>查看执行参数</summary><pre>${esc(JSON.stringify(p,null,2))}</pre></details>${button('json-all','下载完整分析结果','secondary pad','Download')}`);
}

function replayLink(x, plot, origin) {
  return researchRoutes.url(x,plot,origin);
}

function workBrief(note = '') {
  const r = study.research,
    a = r?.analysis,
    b = a?.baseline?.metrics,
    d = a?.did?.metrics,
    t = a?.rdit?.metrics,
    s = study.radar?.metrics,
    f = study.forecast?.metrics;
  const findings = [];
  if (s) {
    findings.push(study.radar.conclusion);
    if (s.prior_days) findings.push(`按前 ${p.cutoff} 名筛查，事前 ${s.prior_days} 日有 ${s.price_review_days} 天触发价格复核，其中 ${s.price_and_volume_days} 天还需核查执行。`);
  }
  if (b) findings.push(`${r.start} 至 ${r.end}，${name(p.control)}累计收益 ${signed(b.control_return_pct)}%，年化波动 ${fmt(b.control_ann_vol_pct)}%，最大回撤 ${fmt(b.control_drawdown_pct)}%。`);
  if (d) findings.push(`${didText(d)}95% 区间 ${ci(d)}，标准误 ${fmt(d.se,3)}，事前趋势 p = ${d.pretrend_p.toPrecision(3)}。${d.pretrend_p<.05?'事前趋势存在差异，因果解释受限。':''}`);
  if (t) findings.push(`${name(p.control)}的${outcomeName()}局部跳跃为 ${signed(t.coef)} 个${unit()}，95% 区间 ${ci(t)}。`);
  if (a?.placebo) findings.push(a.placebo.conclusion);
  if (f) findings.push(`次日上涨概率为 ${probLabel(f.up_probability)}，未来五日累计收益的 80% 经验区间为 [${signed(f.return_5d_lo_pct)}%, ${signed(f.return_5d_hi_pct)}%]。最近 ${f.n_test} 次样本外方向准确率 ${pct(f.accuracy)}，历史频率基准 ${pct(f.base_accuracy)}，AUC 为 ${fmt(f.auc,3)}。五日区间历史覆盖率为 ${pct(f.coverage_5d)}。`);
  if (r)
    for (const [k, v] of Object.entries(r.pending)) findings.push(agency[k][1] + ' 暂不可用。' + v);
  for (const v of Object.values(study.errors)) findings.push(v);
  const subject=labels[p.view]+' · '+name(p.control);
  const mode=note?'LLM 辅助风险解读':'本地模板（Fallback）';
  const source=[discoverySummary(),`${label()}。第 9 组真实指数日线缓存，腾讯行情与新浪核验记录。`];
  if (r) source.push(`主指数为${name(p.control)}，比较指数为${name(p.treated)}。事件前可用 ${r.data_info.pre_days} 日，事件起已收盘 ${r.data_info.post_days} 日。`);
  if (s) source.push(`首日收盘 ${fmt(s.close)} 点。`+(Number.isFinite(s.volume_multiple)?`成交量为事前基准的 ${fmt(s.volume_multiple)} 倍。`:''));
  const summary = d?didText(d):f&&p.view==='predict'?
    `${name(p.control)}下一交易日的估计上涨概率为 ${probLabel(f.up_probability)}。`:
    s&&Number.isFinite(s.return_pct)?`${name(p.control)}当日涨跌 ${signed(s.return_pct)}%。${study.radar.conclusion.split('。')[0]}。`:findings[0];
  const risks=[note];
  if (r) risks.push('指数可能受到共同冲击，短窗估计对同期信息敏感。组间差异不能单独证明因果。');
  if (a?.placebo) risks.push('伪事件窗口相互重叠，出现次数仅作历史参照。');
  if (s) risks.push('历史筛查次数衡量复核工作量。');
  if (f) risks.push('量价模型可能遗漏突发消息，历史预测不代表未来业绩。');
  risks.push('仅供课程研究，不构成投资建议。');
  return briefs.build({x:p,asOf:study.as_of,title:subject,mode,
    records:{...a,radar:study.radar,forecast:study.forecast},summary,source,findings,risks:[risks.filter(Boolean).join('')],
    reproduce:`在 EventLens 中选择${labels[p.view]}、${p.event}、${name(p.control)}。${r?`比较${name(p.treated)}的${outcomeName()}，回放至第 ${r.data_info.post_days} 个收盘。`:''}${s?'首日筛查前 '+p.cutoff+' 名。':''}${f?'预测使用逐日重拟合的正则逻辑回归。':''}`,
    url:replayLink(p,series,discovery)});
}
let report = '';

function reportPanel(note = '', status = '') {
  const brief=workBrief(note);
  report=brief.markdown;
  panel('研究简报', `<div class="line"><span class="tag">${note?'LLM 风险解读':'本地模板 · Fallback'}</span>${button('llm','用 Qwen 补充风险解读','link','Sparkles')}</div><p class="fine">${esc(status||'可选功能，配置密钥后仅发送事件名称与指数名称。')}</p>
  ${brief.html}
  <div class="brief-actions">${button('json-all','导出数据','secondary','Download')}${button('print-brief','确认打印 / 存 PDF','secondary','FileText')}${button('save','确认下载简报','primary','FileDown')}</div>`);
}

function historyPanel() {
  const list = saved();
  const rows = list.map(({id,params:t,as_of,selection:origin},i) => {
    let description;
    if(t.view==='work'){
      const bits=[name(t.treated)+' / '+(t.outcome==='volume'?'成交量':'收益率')];
      if(t.post!=null)bits.push('双差 '+t.post+' 日');
      if(t.bandwidth!=null)bits.push('带宽 '+t.bandwidth+' 日');
      description=bits.join(' · ')+' · 截至 '+as_of;
    } else if(t.view==='radar'){
      const direction={up:'上涨',down:'下跌',all:'全部'}[t.direction]||'全部';
      description=`${direction} · 前 ${t.cutoff} 名 · 截至 ${as_of}`;
    } else {
      description='次日方向与五日区间';
    }
    return `<button class="history" data-history="${esc(id||i)}"><span>${esc(t.event)}　${esc(name(t.control))} · ${esc(labels[t.view])}<small>${esc(description)}${origin?' · 事后选样 · 筛选截至 '+esc(origin.end):''}</small></span>${icon('RefreshCw')}</button>`;
  }).join('');
  panel('研究记录', `<p class="muted">本机最近 24 组工作台参数，点选后重新运行。</p>${rows||'<p class="note">暂无记录。打开工作台或实验室后，会自动保存本次参数。</p>'}`);
}

  function help() {
    panel('如何使用 EventLens', `<section id="preflight" aria-labelledby="checkTitle">
      <div class="line"><strong id="checkTitle">演示前自检</strong>
        <button type="button" id="checkLocal" class="secondary">${icon('ListChecks')}开始检查</button></div>
      <div id="checkReply" role="status">用本地行情试跑九二四案例，检查图表、对话和原版复盘。不会调用外部模型或改动当前研究。</div>
    </section><h3>第一次用，从哪里开始？</h3>
    <p>选择下面一个任务，或在「Agent 对话」直接点「发送示例」。点击答案里的成员名称可以核对每一步。输入「用人话解释」或「改成收益率」可以继续同一项研究。</p>
    ${guideAnswer({answer:'',actions:['work','radar','predict','book']})}
    <h3>保存研究现场</h3><p>工作台、雷达和预测实验室的网址会随参数更新。刷新页面或收藏网址后重新打开，会按这些条件重新计算。简报末尾也有本地复现链接。链接不会记录聊天原文、猜涨跌的选择或已揭晓的结果。</p><h3>与主 Agent 对话</h3><p>用一句话说明想查什么，例如“比较沪深300和创业板指近60天的回撤和相关性，再画图”。主模型先把问题翻译成工具和参数，程序按依赖顺序调用工具。也可点「金融 Skill」直接选取工具，本地运行并保存方案。点击协作图中的成员可查证据。“逐步回看”按真实记录重放，空心节点表示这轮未分配任务。下一轮沿用最近一次成功分析的参数。</p><h3>历史对话与演示</h3><p>点「新对话」会保留之前的记录。在左侧「历史对话」可按问题或回答搜索，点对话旁的「…」置顶、重命名或删除。小屏上点对话区左上角的侧栏图标展开。对话、结果和协作记录保存在当前浏览器内，换设备、浏览器或网址端口后不会自动同步。API 设置中的密钥按所选方式保存，不写入对话记录；选择“保存在此浏览器（明文）”后刷新仍保留，请勿在共用电脑上使用。请勿在对话中输入密钥。</p><p>课堂演示时，点右上角「演示」，再点「发送示例」复盘九二四政策。电脑上会自动回放多步任务。点「Agent 协作」右侧的放大图标，暂停或逐步查看执行记录。回放不重复请求模型。演示时历史栏会自动收起，当前对话仍然可见。</p><h3>核对原研究</h3><p>点顶部「小组研究」或问「三次事件的工具变量有效吗」。原报告按三个固定事件展示事后估计。当前回放只用所选收盘日以前及当日的行情。两组窗口未满时，点「对比设定」可先预览推进后的同日比较，再决定是否应用。</p><h3>选择 API</h3><p>在「API 设置」中分别选择模型和金融数据来源。自主研究可用一个模型多轮调用工具，原版分工可按角色配置。用「金融 Skill → 研究方式与 CSV」上传表格。联网与模型调用分别设置，测试连接会发起实际请求。</p><h3>从一句研究问题开始</h3><p>直接点「运行示例」即可体验。输入自己的问题，按回车或点「运行分析」。也可以在提交前点「研究参数」核对日期和指数。结果下的「转到 Agent 对话」会带入研究条件，你可以修改问题后再发送。可输入“分析 2024-10-08 创业板和沪深300 的收益”。两个指数按输入顺序相减，第二个是主指数。未说明的参数沿用当前选择。</p>
 <h3>寻找新事件</h3><p>打开异动雷达，筛选上涨、下跌和排名范围。点击异动点，系统用这一天作为分界重新取数。切换日期也可以直接用自选交易日。</p>
 <h3>分阶段查看研究</h3><p>事件日记作第 1 个收盘。市场基线、异动筛查与走势预测可以先运行。事件后的数据足够时，工作流自动调用双差、断点和安慰剂检验。点击各 Agent 可核对输入、方法与数字。</p>
 <h3>检验预测</h3><p>选择任一有足够历史的收盘日，模型只看当时已知的行情。点击揭晓后才读取未来真实收益。选择最新收盘时，后续验证需要等待数据更新。</p>
 <p class="note">本地历史研究，覆盖四只 A 股权益指数。也可以让系统先找日期再分析，例如“找近 60 个交易日中证500涨幅最大的一天并分析”。原版 Dash 复盘位于页脚。第 9 组，金融数据分析导论。</p>`);
    const check = $('checkLocal'), reply = $('checkReply');
    check.onclick = async () => {
      check.disabled = true;
      check.textContent = '检查中…';
      reply.textContent = '正在核对行情并试跑主 Agent 和分析成员…';
      try {
        const result = await requestData('preflight');
        try { await loadPlotly(); } catch (err) { notice(err.message) }
        if (!check.isConnected) return;
        if (!Array.isArray(result.checks) || !result.checks.length) throw Error('服务版本不匹配。请重启 EventLens 并刷新网页。');
        const ready = typeof Plotly!=='undefined' && typeof Plotly.newPlot==='function'
          && typeof team!=='undefined' && typeof team.open==='function'
          && typeof viewGuide!=='undefined' && typeof viewGuide.render==='function'
          && typeof teamLibrary!=='undefined' && typeof teamLibrary.open==='function'
          && typeof checkpoints!=='undefined' && typeof checkpoints.render==='function'
          && typeof modelSettings!=='undefined' && typeof modelSettings.open==='function' && config.providers?.length>0
          && typeof briefs!=='undefined' && typeof briefs.build==='function'
          && typeof blindStart==='function' && typeof forecastAudit==='function'
          && typeof compareStudy==='function' && typeof sensitivityLab==='function';
        const checks = [...result.checks, {name:'浏览器功能',ok:ready,
          detail:ready?'图表、对话、盲测、对比和简报功能已加载。':'页面功能加载不全，请刷新网页后重试。'}];
        const count = checks.filter(item=>item.ok).length;
        $('checkTitle').textContent = '演示前自检 · '+count+' / '+checks.length+' 通过';
        reply.innerHTML = checks.map(item=>`<div class="check-row ${item.ok?'':'needs-fix'}">
          <b>${icon(item.ok?'CircleCheck':'Info')}${esc(item.name)}</b>
          <span>${item.ok?'':'未通过 · '}${esc(item.detail)}</span></div>`).join('');
      } catch (err) {
        if (!check.isConnected) return;
        $('checkTitle').textContent = '演示前自检 · 未完成';
        reply.textContent = err.message;
      } finally {
        check.disabled = false;
        check.innerHTML = icon('RefreshCw')+'重新检查';
      }
    };
  }
  const actions = {
    'event-report':()=>eventLibrary.showWork(study,lastQuery),
    blind: () => blindStart(),
    compare: () => compareStudy(),
    sensitivity: () => sensitivityLab(study.forecast),
    'audit-direction': () => forecastAudit('accuracy'),
    'audit-range': () => forecastAudit('coverage'),
    discuss: () => team.open(p,discovery),
    'ask-agent': () => team.open(p,discovery,lastQuery),
    'restore-radar': () => {
      if (!discovery?.kind) return;
      const s = discovery;
      load({...p, view:'radar', event:s.end, control:s.code, treated:p.treated===s.code?p.control:p.treated, cutoff:s.cutoff, direction:s.direction}, '', true, null);
    },
    choose: pickDate,
    latest: () => load({
      ...p,
      event: config.dates.at(-1)
    }),
    random: () => load({
      ...p,
      event: config.dates[380 + Math.floor(Math.random() * (config.dates.length - 400))]
    }),
    predict: () => load({
      ...p,
      view: 'predict'
    }, '', true),
    work: () => load({
      ...p,
      view: 'work'
    }, '', true),
    radar: () => load({
      ...p,
      view: 'radar'
    }, '', true),
    hide: render,
    log: logPanel,
    report: () => reportPanel(),
    'print-brief': () => briefs.printBrief(),
    placebo: () => inspect('placebo'),
    save: () => {
      download(report, 'EventLens_' + p.event + '_' + p.view + '.md', 'text/markdown;charset=utf-8');
      $('panel').close();
      notice('已确认，简报已生成')
    },
    llm: async () => {
      const previous = study;
      const btn = document.querySelector('[data-action=llm]');
      btn.disabled = true;
      btn.textContent = '正在请求解读…';
      try {
        const result = await api('note', p);
        if (study === previous && btn.isConnected && $('panel').open) reportPanel(result.note || '', result.status);
      } catch (e) {
        if (btn.isConnected && $('panel').open) reportPanel('', e.message)
      }
    }
  };
  document.addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b || !p) return;
    const d = b.dataset;
    if (d.guide) {
      $('panel').close();
      const key=d.guide;
      if (Object.hasOwn(labels,key)) {
        document.querySelector('nav [data-view="'+key+'"]').click();
      } else if(key==='api'||key==='map'){
        if ($('conversation').hidden) team.open(p,discovery);
        if(key==='api') $('chatMode').click();
        else { $('teamMap').scrollIntoView({block:'nearest'}); document.querySelector('.root-node')?.focus({preventScroll:true}); }
      } else if(key==='help') help();
      else if(key==='book') $('openResearch').click();
      else if(key==='history') historyPanel();
      return;
    }
    if (d.goChat !== undefined) {
      team.open();
      return
    }
    if (d.view) {
      const conversationRoute = !$('conversation').hidden && team.route(d.view);
      if (conversationRoute) load(conversationRoute.params, '', true, conversationRoute.selection);
      else load(routeParams(d.view), '', true, d.view === 'radar' ? null : discovery);
      return
    }
    if (d.ask) {
      askWorkbench(d.ask, true);
      return
    }
    if (d.agent) {
      inspect(d.agent);
      return
    }
    if (d.study) {
      const picked = candidateContext(p, d.study, d.origin);
      if (d.forecastDay !== undefined) picked.params.view='predict';
      load(picked.params, '', true, picked.selection);
      return
    }
    if (d.date) {
      load({
        ...p,
        event: d.date,
        stage: 14
      });
      return
    }
    if (d.history != null) {
      const list = saved();
      const r = list.find(x => String(x.id) === String(d.history)) || list[+d.history];
      if (r) load(r.params, '', true, r.selection || null);
      return
    }
    if (d.set) {
      if (d.set === 'series') {
        series = d.val;
        render();
        return
      }
      load({
        ...p,
        [d.set]: typeof p[d.set] === 'number' ? Number(d.val) : d.val
      }, '', false, discovery);
      return;
    }
    const action = d.action;
    if (!action) return;
    if (action.startsWith('json-')) {
      const key = action.slice(5);
      download(JSON.stringify(key === 'all' ? study : agentData(key), null, 2), 'EventLens_' + p.event + '_' + key + '.json', 'application/json');
      return;
    }
    if (['guess-up', 'guess-down', 'reveal'].includes(action)) {
      try {
        await reveal(action)
      } catch (err) {
        fail(err.message)
      }
      return;
    }
    actions[action]?.();
  });
  $('close').onclick = () => $('panel').close();
  $('panel').addEventListener('click', e => {
    if (e.target !== $('panel')) return;
    const r = $('panel').getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) $('panel').close();
  });
  $('ask').onsubmit = e => {
    e.preventDefault();
    askWorkbench($('question').value);
  };
  $('question').addEventListener('input', syncQuestion);
  $('question').addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      if (!e.repeat) $('ask').requestSubmit();
    }
  });
  $('settings').onclick = async () => {
    if (!p || $('settings').disabled) return;
    const draft = $('question').value.trim();
    if (!draft || draft === lastQuery) { settings(p, draft, discovery, draft ? lastTask : null); return; }
    const token = ++seq;
    clearError();
    $('settings').disabled = true;
    try {
      const plan = await api('parse', p, draft);
      if (token !== seq || draft !== $('question').value.trim()) return;
      if (plan.report) {
        const {topic,day,outcome}=plan.report;
        await teamLibrary.open(topic,day,outcome);
        return;
      }
      if(plan.message){settings(p,draft,discovery,null,'这是一条使用提问。按「运行分析」可查看说明。');return}
      settings(plan.params, draft, plan.selection || (plan.params.event === p.event ? discovery : null), plan);
    } catch (err) {
      if (token !== seq) return;
      settings(p, draft, discovery, null, err.message);
    } finally {
      if (token === seq) $('settings').disabled = false;
    }
  };
  $('help').onclick = help;
  $('openResearch').onclick = () => {
    if (!config) return;
    const x=(!$('conversation').hidden && team.route('work')?.params)||p;
    teamLibrary.open('compare',x.event,x.outcome);
  };
  document.addEventListener('click', e=>{
    const button = e.target.closest('[data-book]');
    if (!button || !config) return;
    teamLibrary.open(button.dataset.book,button.dataset.day,button.dataset.outcome);
  });
  $('eventBook').onclick=()=>eventLibrary.open();
  $('records').onclick = () => {
    if (p) historyPanel()
  };
  async function restorePage() {
    const token=++seq;
    clearError();
    $('boot').hidden = !$('conversation').hidden || !$('workspace').hidden;
    clearTimeout(noticeTimer);
    $('toast').hidden=true;
    $('panel').close();
    resetQuestionBar();
    document.body.classList.remove('busy');
    try {
      const page=await researchRoutes.decode(location.hash);
      if (token!==seq) return;
      if (!page) {
        team.open();
        return;
      }
      await load(page.params,'',false,page.selection,page.series);
    } catch (e) {
      if (token!==seq) return;
      if (e instanceof ConnectionError) {
        fail(e.message, restorePage);
        return;
      }
      team.open();
      history.replaceState(null,'','#chat');
      notice(e.message);
    }
  }

  async function start() {
    clearError();
    $('boot').hidden=false;
    try {
      config = await requestData('info');
      suggestions();
      p = {...config.defaults};
    } catch (e) {
      fail(e.message, start);
      return;
    }
    window.addEventListener('hashchange',restorePage);
    await restorePage();
  }
  window.addEventListener('DOMContentLoaded', start);
  window.addEventListener('load', () => {
    if (!window.Plotly) loadPlotly().catch(() => {});
  }, {once: true});

  function explanationChart(key, m) {
    const el = $('explainPlot');
    if (!el) return;
    const title = {
      text: unit(),
      font: {
        size: 12
      }
    };
    if (key === 'did') {
      const comparison = name(p.treated),
        control = name(p.control);
      const x = ['事前 20 日均值', '事后 ' + p.post + ' 日均值'];
      const hypothetical = m.treated_pre + m.control_post - m.control_pre;
      const lines = [{
        name: control,
        y: [m.control_pre, m.control_post],
        color: wine
      }, {
        name: comparison,
        y: [m.treated_pre, m.treated_post],
        color: teal
      }, {
        name: '等幅变化参照',
        y: [m.treated_pre, hypothetical],
        color: '#838d9c',
        dash: 'dot'
      }];
      chart('explainPlot', lines.map(v => ({
        ...trace(x, v.y, v.name, v.color, ''),
        mode: 'lines+markers',
        marker: {
          size: 8
        },
        line: {
          width: 2.5,
          color: v.color,
          dash: v.dash || 'solid'
        }
      })), {
        xaxis: {
          type: 'category',
          range: [-.12, 1.12]
        },
        yaxis: {
          title
        }
      });
      return;
    }
    const points = study.research.path.filter(v => v.t >= -p.bandwidth && v.t < p.bandwidth);
    const metric = 'control_' + p.outcome;
    const dots = {
      type: 'scatter',
      mode: 'markers',
      x: points.map(v => v.t),
      y: points.map(v => v[metric]),
      text: points.map(v => v.date),
      name: name(p.control),
      marker: {
        size: 6,
        color: '#8596ab'
      },
      hovertemplate: '%{text} · %{y:.2f}<extra></extra>'
    };
    // Reconstruct the two triangular-kernel fitted lines on the same centered time axis.
    function fitSide(after) {
      const subset = points.filter(v => (v.t >= 0) === after);
      let w = 0,
        x = 0,
        y = 0,
        xx = 0,
        xy = 0;
      for (const v of subset) {
        const t = v.t + .5,
          weight = 1 - Math.abs(t) / p.bandwidth;
        w += weight;
        x += weight * t;
        y += weight * v[metric];
        xx += weight * t * t;
        xy += weight * t * v[metric];
      }
      const slope = (w * xy - x * y) / (w * xx - x * x);
      const intercept = (y - slope * x) / w;
      const edge = after ? p.bandwidth - 1 : -p.bandwidth;
      return trace([-.5, edge], [intercept, intercept + slope * (edge + .5)], after ? '事件后' : '事件前', after ? wine : teal, '', 3);
    }
    const left = fitSide(false),
      right = fitSide(true);
    if (Math.abs(right.y[0] - left.y[0] - m.coef) > 1e-7) {
      el.textContent = '拟合线与估计未能对齐，请以统计表为准。';
      return
    }
    chart('explainPlot', [dots, left, right], {
      xaxis: {
        title: {
          text: '相对交易日（事件日为 0）',
          font: {
            size: 12
          }
        }
      },
      yaxis: {
        title
      },
      shapes: [{
        type: 'line',
        x0: -.5,
        x1: -.5,
        yref: 'paper',
        y0: 0,
        y1: 1,
        line: {
          width: 1.2,
          color: '#817b85',
          dash: 'dot'
        }
      }]
    });
  }
