'use strict';

// Each opening owns its own DOM node and scorecard. Leave the workspace untouched.
function blindStart() {
  if (!config || !p) return;
  const params = {...p, view: 'predict'};
  const indexName = esc(config.names[params.control]);
  // The predictor needs 187 closes. Reserve the last close as a possible target.
  const pool = config.dates.slice(186, -1).filter(date => date !== p.event);
  const results = [];
  const direction = up => up ? '上涨' : '持平或下跌';
  const action = (key, text, cls = 'secondary') =>
    `<button type="button" data-blind="${key}" class="${cls}">${text}</button>`;
  const end = action('end', '结束盲测', 'plain');
  panel('随机盲测', '<div id="blindLab" aria-live="polite"></div>');
  const root = $('blindLab');
  let version = 0;
  let active;

  function current(ticket) {
    return root.isConnected && $('panel').open && version === ticket;
  }

  function score() {
    const count = results.length;
    const hits = key => results.filter(r => r[key] === r.up).length;
    return `<div class="blind-score">
      <strong>${indexName}</strong>
      ${count ? `<div class="blind-tally">
        <span>答对轮数</span>
        <span>你 <b>${hits('user')}/${count}</b></span>
        <span>模型 <b>${hits('model')}/${count}</b></span>
        <span>历史基准 <b>${hits('base')}/${count}</b></span>
      </div>` : '<span>历史行情 · 随机抽取</span>'}
    </div>`;
  }

  function show(body) {
    root.innerHTML = score() + body;
    $('panel').scrollTop = 0;
  }

  function trend(history, actual) {
    const tail = history.slice(-40);
    // Reconstruct relative closes from realized returns only. Anchor at the first close.
    const values = [100];
    for (const row of tail.slice(1)) {
      values.push(values.at(-1) * (1 + row.actual_return_pct / 100));
    }
    const last = values.at(-1);
    const next = last * (1 + (actual?.value || 0) / 100);
    const low = Math.min(...values, next);
    const high = Math.max(...values, next);
    const y = value => 152 - 140 * (value - low) / (high - low || 1);
    const points = values.map((value, i) => `${i * 12},${y(value)}`).join(' ');
    const color = actual?.value < 0 ? 'var(--teal)' : 'var(--wine)';
    const extension = actual
      ? `<path d="M468,${y(last)} L500,${y(next)}" stroke="${color}" stroke-width="3"/>
         <circle cx="500" cy="${y(next)}" r="4" fill="${color}"/>`
      : `<circle cx="468" cy="${y(last)}" r="4" fill="var(--ink)"/>`;
    return `<div class="blind-chart${actual ? ' blind-revealed' : ''}">
      <div><strong>${tail.at(-1).date} 收盘</strong><span>近 40 个交易日 · 起点 100</span></div>
      <svg role="img" aria-label="${indexName}区间起点 100，截止日 ${fmt(last)}" viewBox="-6 0 515 164" preserveAspectRatio="none">
        <path d="M0,${y(100)} H500 M468,0 V164" stroke="#bbc2cc" stroke-dasharray="4 4"/>
        <polyline fill="none" stroke="#374b69" stroke-width="2.4" stroke-linejoin="round" points="${points}"/>
        ${extension}
      </svg>
      <div><span>${tail[0].date}</span><span>截止日 ${fmt(last)}${actual ? '　次日 ' + fmt(next) : ''}</span></div>
    </div>`;
  }

  function review(row, metrics) {
    // Keep the side of the threshold visible if rounding masks the difference.
    const displayProbability = value => {
      const formatted = pct(value, 2);
      if (formatted !== '50.00%' || value === .5) return formatted;
      return value < .5 ? '&lt;50.00%' : '&gt;50.00%';
    };
    const line = (name, choice, probability) => `<tr>
      <th scope="row">${name}</th><td>${displayProbability(probability)}</td>
      <td>${direction(choice)}</td>
      <td>${choice === row.up ? '<b class="blind-hit">正确</b>' : '有误'}</td>
    </tr>`;
    return `<div class="blind-outcome">
        <strong>${row.date} 实际涨跌</strong><b>${change(row.value)}</b>
      </div>
      <table class="blind-picks" aria-label="本轮判断">
        <thead><tr><th>本轮</th><th>上涨概率</th><th>方向判断</th><th>结果</th></tr></thead>
        <tbody>
          ${line('你', row.user)}
          ${line('模型', row.model, metrics.up_probability)}
          ${line('历史基准', row.base, metrics.base_probability)}
        </tbody>
      </table>
      <div class="fine">历史基准取训练期 ${metrics.n_train} 个交易日的上涨频率。模型和基准各自按原值判断，达到 50% 就判涨。</div>
      <div class="blind-validation">
        <div class="blind-subhead"><strong>样本外方向准确率</strong>
          <span class="fine">截至 ${active.as_of} · 过去 ${metrics.n_test} 次</span>
        </div>
        <dl class="blind-rates">
          <div><dt>模型</dt><dd>${pct(metrics.accuracy, 2)}</dd></div>
          <div><dt>历史基准</dt><dd>${pct(metrics.base_accuracy, 2)}</dd></div>
          <div><dt>抛硬币期望</dt><dd>50%</dd></div>
        </dl>
        <div class="fine">准确率统计此前逐日预测中猜对的比例，不含本轮。单轮对错不能说明长期表现。</div>
      </div>`;
  }

  function finish() {
    version++;
    if (!results.length) {
      $('panel').close();
      return;
    }
    const rows = results.map(r => [r.date, change(r.value), direction(r.user), direction(r.model), direction(r.base)]);
    show(`<h3>本次共完成 ${results.length} 轮</h3>
      <div class="fine">以上只统计本次盲测。评估长期表现，请回预测实验室查看逐日样本外验证。</div>
      <div class="blind-log">${table(['实际收盘日', '当日涨跌', '你的判断', '模型判断', '历史基准'], rows)}</div>
      <div class="blind-footer">${action('close', '返回实验室')}${action('restart', '重新开始', 'primary')}</div>`);
  }

  async function draw(retry = false) {
    if (!retry) {
      if (!pool.length) return finish();
      const position = Math.floor(Math.random() * pool.length);
      params.event = pool.splice(position, 1)[0];
    }
    const ticket = ++version;
    show('<div class="blind-wait">正在读取当时的行情…</div>');
    try {
      const data = await api('study', {...params});
      if (!current(ticket)) return;
      const model = data.forecast;
      if (!model || model.as_of !== params.event || model.history.at(-1)?.date !== params.event) {
        throw Error(data.errors?.forecast || '该日的历史行情不完整。');
      }
      active = model;
      show(`${trend(active.history)}
        <strong>第 ${results.length + 1} 轮 · 下一个交易日收盘，${indexName}会怎样？</strong>
        <div class="blind-choices">
          ${action('up', icon('TrendingUp') + '上涨')}
          ${action('down', icon('TrendingDown') + '持平或下跌')}
        </div>
        <div class="blind-footer"><span class="fine">提交后揭晓次日涨跌、模型与历史基准的判断。</span>${end}</div>`);
    } catch (err) {
      if (current(ticket)) show(`<div role="alert">${esc(err.message)}</div>
        <div class="blind-footer">${end}${action('retry', '重试本轮', 'primary')}</div>`);
    }
  }

  async function revealGuess(user) {
    const ticket = ++version;
    show(`${trend(active.history)}<div class="blind-wait">已选择${direction(user)}，正在核对次日收盘…</div>`);
    try {
      const actual = (await api('reveal', {...params}))[1];
      if (!current(ticket)) return;
      if (!Number.isFinite(actual?.value) || actual.date <= params.event) throw Error('缺少次日行情。');
      const probability = active.metrics.up_probability;
      const model = probability >= .5;
      const base = active.metrics.base_probability >= .5;
      const up = actual.value > 0;
      const row = {...actual, user, model, base, up};
      const details = review(row, active.metrics);
      results.push(row);
      show(`${trend(active.history, actual)}${details}
        <div class="blind-footer">${end}${pool.length ? action('next', '下一轮' + icon('ChevronRight'), 'primary') : ''}</div>`);
    } catch (err) {
      if (current(ticket)) show(`<div role="alert">${esc(err.message)} 已保留你的判断，本轮尚未计分。</div>
        <div class="blind-footer">${end}${action(user ? 'up' : 'down', '重新核对', 'primary')}</div>`);
    }
  }

  root.addEventListener('click', event => {
    const button = event.target.closest('[data-blind]');
    if (!button || !root.contains(button)) return;
    const key = button.dataset.blind;
    if (key === 'up' || key === 'down') revealGuess(key === 'up');
    if (key === 'next' || key === 'retry') draw(key === 'retry');
    if (key === 'end') finish();
    if (key === 'close') $('panel').close();
    if (key === 'restart') blindStart();
  });
  draw();
}
