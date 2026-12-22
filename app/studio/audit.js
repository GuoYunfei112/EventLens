'use strict';

// Keep the record on which the dialog was opened, including during export.
function forecastAudit(initial = 'accuracy') {
  const record = study?.forecast;
  if (!record) {
    notice('请先运行一次预测。');
    return;
  }

  const directionLabels = {
    model_only: '仅模型对', base_only: '仅基准对', both_right: '都对', both_wrong: '都错'
  };
  const intervalLabels = {below: '低于下界', inside: '落入区间', above: '超过上界'};
  function direction(row) {
    const up = row.actual_return_pct > 0;
    const model = (row.up_probability >= 0.5) === up;
    const base = (row.base_probability >= 0.5) === up;
    if (model && base) return 'both_right';
    if (model) return 'model_only';
    return base ? 'base_only' : 'both_wrong';
  }
  function interval(row) {
    if (row.return_pct < row.low_pct) return 'below';
    if (row.return_pct > row.high_pct) return 'above';
    return 'inside';
  }

  const code = record.universe[0];
  panel('预测结果核对', `<section id="forecastAudit">
    <div class="line audit-head">
      <div><strong>${esc(name(code))}</strong> <small>截至 ${esc(record.as_of)} 收盘</small></div>
      <div class="seg" role="group" aria-label="核对内容">
        <button type="button" data-audit-tab="accuracy">次日方向</button>
        <button type="button" data-audit-tab="coverage">五日区间</button>
      </div>
    </div>
    <div id="auditSummary" aria-live="polite"></div>
    <div id="auditFilters" role="group" aria-label="按结果筛选"></div>
    <div id="auditRule"></div>
    <div class="line audit-tools">
      <div class="row">
        <button type="button" data-audit-filter="all">全部</button>
        <span id="auditCount" aria-live="polite"></span>
      </div>
      <button type="button" class="secondary" id="auditExport">${icon('Download')}导出 JSON</button>
    </div>
    <div class="audit-scroll" tabindex="0" role="region" aria-label="预测核对明细">
      <table><thead id="auditHead"></thead><tbody id="auditRows"></tbody></table>
      <div id="auditEmpty" hidden></div>
    </div>
  </section>`);

  const root = $('forecastAudit');
  const tabs = root.querySelectorAll('[data-audit-tab]');
  let page, labels, rows, filtered, selected;

  function renderPage(key) {
    page = key;
    const isDay = page === 'accuracy';
    labels = isDay ? directionLabels : intervalLabels;
    const records = isDay ? record.history : record.windows;
    rows = (records || []).map(row => ({
      ...row, category: isDay ? direction(row) : interval(row)
    })).reverse();
    const counts = Object.fromEntries(Object.keys(labels).map(k => [k, 0]));
    for (const row of rows) counts[row.category]++;
    for (const tab of tabs) {
      const active = tab.dataset.auditTab === page;
      tab.classList.toggle('selected', active);
      tab.setAttribute('aria-pressed', String(active));
    }

    const n = rows.length;
    if (!n) {
      $('auditSummary').textContent = '暂无可核对的样本';
    } else if (isDay) {
      const modelHits = counts.model_only + counts.both_right;
      const baseHits = counts.base_only + counts.both_right;
      $('auditSummary').innerHTML = `
        <div>模型判对 <strong>${modelHits} / ${n}</strong> 天 <b>${pct(modelHits/n)}</b></div>
        <div>基准判对 <strong>${baseHits} / ${n}</strong> 天 <b>${pct(baseHits/n)}</b></div>`;
    } else {
      $('auditSummary').innerHTML = `
        <div>实际覆盖率 <strong>${pct(counts.inside/n)}</strong></div>
        <div>${n} 个互不重叠的五日窗口中，${counts.inside} 个落在预测区间内</div>`;
    }
    $('auditFilters').innerHTML = Object.entries(labels).map(([id, label]) =>
      `<button type="button" data-audit-filter="${id}">${label}<strong>${counts[id]}</strong></button>`
    ).join('');
    $('auditRule').textContent = isDay
      ? '上涨概率达到 50% 就判涨，持平算未涨。基准取训练期上涨比例。判定使用未取整的数值。'
      : '从预测起点收盘算到第 5 个交易日收盘。按未取整的累计收益核对，等于边界也算落入区间。';
    const heads = isDay
      ? ['收盘日', '模型上涨概率', '基准上涨概率', '实际涨跌', '核对']
      : ['预测起点', '第 5 日', '预测区间', '实际收益', '核对'];
    $('auditHead').innerHTML = `<tr>${heads.map(t=>`<th scope="col">${t}</th>`).join('')}</tr>`;
    root.dataset.page = page;
    filter('all');
  }

  function renderRow(row) {
    const cells = page === 'accuracy'
      ? [esc(row.date), pct(row.up_probability, 2), pct(row.base_probability, 2),
         change(row.actual_return_pct)]
      : [esc(row.origin), esc(row.date), `<span>${signed(row.low_pct)}%</span> 至 <span>${signed(row.high_pct)}%</span>`,
         change(row.return_pct)];
    return `<tr>${cells.map(cell => `<td>${cell}</td>`).join('')}<td>${labels[row.category]}</td></tr>`;
  }

  function filter(key) {
    selected = key;
    filtered = key === 'all' ? rows : rows.filter(row => row.category === key);
    for (const button of root.querySelectorAll('[data-audit-filter]')) {
      button.setAttribute('aria-pressed', String(button.dataset.auditFilter === key));
    }
    $('auditCount').textContent = `${labels[key] || '样本'} · ${filtered.length} 条`;
    $('auditRows').innerHTML = filtered.map(renderRow).join('');
    $('auditEmpty').hidden = filtered.length > 0;
    $('auditEmpty').textContent = rows.length ? '这个分类没有记录。' : '请重新运行预测，获取完整明细。';
    $('auditExport').disabled = filtered.length === 0;
    root.querySelector('.audit-scroll').scrollTop = 0;
  }

  root.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.dataset.auditTab) renderPage(button.dataset.auditTab);
    if (button.dataset.auditFilter) filter(button.dataset.auditFilter);
  });
  $('auditExport').onclick = () => {
    const result = {
      code, as_of: record.as_of, metric: page, filter: selected,
      label: labels[selected] || '全部', rule: $('auditRule').textContent,
      total_count: rows.length, count: filtered.length, rows: filtered
    };
    download(JSON.stringify(result, null, 2),
      `EventLens_${code}_${record.as_of}_${page}_${selected}.json`, 'application/json');
  };
  renderPage(initial === 'accuracy' ? 'accuracy' : 'coverage');
}
