'use strict';

// Report tables are fetched only when this dialog opens, never during an as-of run.
const teamLibrary = (() => {
  const topics = ['compare','did','rdit','iv','check','event','overview'];
  const outcomes = {volume:'成交量', return:'收益'};
  const unit = outcome => outcome === 'volume' ? '对数成交量点' : '日对数百分点';
  const button = (key, value, active, text) =>
    `<button type="button" data-library-${key}="${esc(value)}" aria-pressed="${active === value}">${text}</button>`;

  function comparison(data, outcome) {
    const d = data.did.metrics, r = data.rdit.metrics;
    const rows = [
      ['单指数断点','沪深300 自身 · 两侧各 15 日',r.coef],
      ['组差断点','创业板指 − 沪深300 · 两侧各 15 日',r.gap_coef],
      ['双重差分 DID','创业板指 − 沪深300 · 前 20 日与事件起 5 日',d.coef]
    ];
    const max = Math.max(...rows.map(row=>Math.abs(row[2])), 0.001);
    const same = Math.sign(r.gap_coef) === Math.sign(d.coef);
    const both = outcome === 'volume' && Math.min(d.treated_change,d.control_change) > 0;
    const title = both ? `两组都放量，${d.coef < 0 ? '沪深300' : '创业板指'}增幅更大` :
      `相对${outcomes[outcome]}的两种估计${same ? '方向一致' : '方向不同'}`;
    return `<div class="tl-heading"><strong>${title}</strong><span>单位 · ${unit(outcome)}</span></div>
      <div class="tl-bars">
        ${rows.map(([name, desc, value]) => {
          const width = Math.abs(value)/max*49;
          return `<div class="tl-row">
            <div><b>${name}</b><small>${desc}</small></div>
            <div class="tl-track" aria-hidden="true"><i style="width:${width}%;left:${value<0 ? 50-width : 50}%"></i></div>
            <strong>${signed(value)}</strong></div>`;
        }).join('')}
      </div>
      <div class="tl-tip">${icon('Lightbulb')}<span>第一行只看沪深300。后两行都看两组的差距，分别估计分界处的跳跃和前后均值的变化。${both ? `五日窗口内，创业板指变化 ${signed(d.treated_change)}，沪深300 变化 ${signed(d.control_change)}。对数点不能直接读成百分比。` : '方向本身不能说明差异显著。'}</span></div>`;
  }

  function measures(entry) {
    return `<dl class="tl-values">${entry.values.map(([key,value]) =>
      `<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>`;
  }

  function focusView(topic,data,outcome,book,day) {
    if (topic === 'compare') return comparison(data,outcome);
    if (topic === 'overview') {
      return `<div class="tl-heading"><strong>${esc(book.notes[day])}</strong></div><div class="tl-overview">${book.topics.overview[1].map(role => {
        const entry = data[role];
        return `<button data-library-topic="${book.methods[role][0]}"><b>${esc(entry.title)} ${icon('ChevronRight')}</b><span>${esc(entry.summary)}</span></button>`;
      }).join('')}</div>`;
    }
    if (topic === 'event') {
      const [event, five, fifteen] = data.forecast.values;
      return `<div class="tl-heading"><strong>${esc(data.radar.summary)}</strong></div>
        ${measures(data.radar)}<div>${esc(data.radar.detail)}</div>
        <div class="tl-time">${[[event,'观察当日异动'],[five,'双差窗口完整'],[fifteen,'断点窗口完整']].map(([[label,date],text]) =>
          `<div><small>${esc(label)} · ${text}</small><b>${esc(date)}</b></div>`).join('')}</div>
        <div class="tl-tip">${icon('Info')}<span>${esc(data.forecast.risk)}</span></div>`;
    }
    const role = book.topics[topic][1][0], entry = data[role];
    const label = {did:'两组各自变化了多少？',rdit:'分界处跳了多少？',iv:'能把相对收益的变化归因于成交量吗？',check:'更换对照组后，结论还成立吗？'}[topic];
    const tag = topic === 'iv' ? '量价联合检验 · 原表' : (topic === 'check' ? outcomes[outcome] : `单位 · ${unit(outcome)}`);
    return `<div class="tl-heading"><strong>${label}</strong><span>${tag}</span></div>
      ${measures(entry)}<b>${esc(entry.summary)}</b>
      <div class="tl-detail">${esc(entry.detail)}</div>
      <div class="tl-tip">${icon('Info')}<span>${esc(entry.risk)}</span></div>`;
  }

  function comparisons(book,day,outcome) {
    return `<details><summary>三次事件并排看 · ${outcomes[outcome]}</summary>
      <div class="tl-table"><table><caption>单位 · ${unit(outcome)}，点击事件名切换</caption>
        <thead><tr><th>事件</th><th>单指数断点</th><th>组差断点</th><th>双差</th></tr></thead>
        <tbody>${Object.entries(book.events).map(([date,name]) => {
          const {did,rdit} = book.cases[date][outcome];
          return `<tr class="${day===date?'tl-current':''}"><th>${button('day',date,day,esc(name))}</th>
            <td>${signed(rdit.metrics.coef)}</td><td>${signed(rdit.metrics.gap_coef)}</td><td>${signed(did.metrics.coef)}</td></tr>`;
        }).join('')}</tbody></table></div></details>`;
  }

  function references(book,roles,data,topic) {
    const paths = [...new Set(roles.flatMap(role => data[role].sources))];
    return `<details><summary>怎么看这些结果 · 方法、局限与原表</summary>
      ${roles.map(role => {
        const [,title,how] = book.methods[role], entry = data[role];
        return `<div class="tl-source"><b>${esc(title)}</b> <small>截至 ${esc(entry.until)}</small>
          <div>${esc(how)}</div>
          ${['compare','overview'].includes(topic) && how !== entry.detail ? `<div>${esc(entry.detail)}</div>` : ''}
          <div class="tl-risk">${esc(entry.risk)}</div></div>`;
      }).join('')}
      <div class="tl-source"><b>项目内原始表格</b>${paths.map(path=>`<code>${esc(path)}</code>`).join('')}</div>
      </details>`;
  }

  async function open(topic='compare',day=p.event,outcome=p.outcome) {
    panel('小组研究','<div id="teamLibrary"><div role="status">正在读取小组的原始研究表格…</div></div>');
    const root = $('teamLibrary');
    const current = () => root.isConnected && $('panel').open;
    let book;
    try {
      book = await requestData('research');
      if (!current()) return;
      const days = Object.keys(book.events).sort();
      if (!days.includes(day)) day = days[days.length-1];
      if (!topics.includes(topic)) topic = 'compare';
      if (outcome !== 'return') outcome = 'volume';
      draw();
    } catch {
      if (current()) {
        root.innerHTML = '<div role="alert">暂时无法读取研究表格，请检查本地服务与项目数据。</div><button class="secondary">重新读取</button>';
        root.querySelector('button').onclick = () => open(topic,day,outcome);
      }
      return;
    }

    function draw() {
      const data = book.cases[day][outcome], roles = book.topics[topic][1];
      const joint = topic==='iv' || topic==='event';
      const until = roles.map(role=>data[role].until).sort().pop();
      const asOf = typeof study !== 'undefined' && study?.as_of;
      root.innerHTML = `<div class="tl-filters">
        <div class="tl-days" role="group" aria-label="原报告事件">${Object.entries(book.events).sort().map(([date,name]) =>
          button('day',date,day,`<b>${esc(name)}</b><small>${esc(date)}</small>`)).join('')}</div>
        ${joint ? '' : `<div class="tl-outcomes" role="group" aria-label="观察指标">${Object.entries(outcomes).map(([key,name])=>button('outcome',key,outcome,name)).join('')}</div>`}</div>
        <div class="tl-tabs" role="group" aria-label="研究模块">${topics.map(key=>button('topic',key,topic,esc(book.topics[key][0]))).join('')}</div>
        <div class="tl-meta"><b>${icon('BookOpen')} 原报告 · 事后研究</b><span>本节数据截至 ${esc(until)}</span>${asOf ? `<span>当前工作台截至 ${esc(asOf)}</span>` : ''}</div>
        <div class="tl-body">${focusView(topic,data,outcome,book,day)}</div>
        ${!joint ? comparisons(book,day,outcome) : ''}
        ${references(book,roles,data,topic)}
        <div class="tl-actions"><button class="secondary" data-library-op="export">${icon('Download')} 导出本节 JSON</button>
        <button class="primary" data-library-op="work">工作台复算${outcomes[outcome]}双差与断点 ${icon('ArrowUpRight')}</button></div>
        <div class="tl-footnote">复算会切换到${esc(book.events[day])}第 15 个交易日，恢复原报告的指数和窗口设定。${topic==='iv'?'工具变量仅展示原表结果。':''}</div>`;
    }

    root.onclick = e => {
      const target = e.target.closest('button');
      if (!target || !current()) return;
      const x = target.dataset;
      if (x.libraryOp === 'work') {
        $('panel').close();
        load({...config.defaults,event:day,outcome,stage:14},'',true,null,outcome);
        return;
      }
      if (x.libraryOp === 'export') {
        const [title,roles] = book.topics[topic];
        const entries = Object.fromEntries(roles.map(role=>[role,book.cases[day][outcome][role]]));
        const methods = Object.fromEntries(roles.map(role=>[role,book.methods[role]]));
        const measure = ['event','iv'].includes(topic) ? '量价' : outcomes[outcome];
        const report = {source:'小组原报告 · 事后研究',event:book.events[day],day,topic:title,measure,entries,methods};
        download(JSON.stringify(report,null,2),`小组研究-${day}-${title}-${measure}.json`,'application/json');
        return;
      }
      if (x.libraryTopic) topic = x.libraryTopic;
      if (x.libraryDay) day = x.libraryDay;
      if (x.libraryOutcome) outcome = x.libraryOutcome;
      draw();
      $('panel').scrollTop = 0;
      const selector = x.libraryDay ? '.tl-days' : x.libraryOutcome ? '.tl-outcomes' : '.tl-tabs';
      root.querySelector(selector+' [aria-pressed="true"]')?.focus({preventScroll:true});
    };
  }
  return {open};
})();
