'use strict';

// Freeze this forecast's fitted parameters. Changing a feature to its training mean sets z to zero.
function sensitivityLab(record, explanation = record?.explanation) {
  const names = {day:'当日涨跌',week:'近 5 日涨跌',month:'近 20 日涨跌',sigma:'年化波动率',relative_volume:'相对成交量'};
  if (!record || !Array.isArray(explanation?.features) || explanation.features.length!==5 ||
      !explanation.features.every(f=>f && Object.hasOwn(names,f.key) && [f.z,f.coefficient,f.mean,f.value,f.neutral_probability].every(Number.isFinite))) {
    notice('旧记录未保存模型参数，请重新运行预测。');
    return;
  }
  const {features,intercept} = explanation;
  const original = record.metrics.up_probability;
  const effect = f => Math.abs(f.neutral_probability - original);
  const largest = features.reduce((a,b)=>effect(a)>=effect(b)?a:b);
  const show = (key,x) => key==='relative_volume' ? fmt(Math.exp(x),2)+' 倍' :
    key==='sigma' ? pct(x*Math.sqrt(252),2) : signed(Math.expm1(x)*100)+'%';
  const forecast = chosen => {
    const score = features.reduce((acc,f)=>acc+(chosen.has(f.key)?0:f.z*f.coefficient),intercept);
    return 1/(1+Math.exp(-score));
  };
  if (!Number.isFinite(forecast(new Set())) || Math.abs(forecast(new Set())-original)>1e-10) {
    notice('本条记录无法复算原概率，请重新运行预测。');
    return;
  }
  const asOf = esc(record.as_of);
  panel('哪些信号改变了上涨概率？',`<section id="sensitivity">
    <div class="sense-meta"><strong>${esc(name(record.universe[0]))} · ${asOf} 收盘</strong><span>预测下一交易日</span></div>
    <section class="sense-summary" aria-live="polite" aria-atomic="true">
      <div>原预测<strong>${pct(original,2)}</strong></div>
      <div>试算概率<strong id="senseValue"></strong></div>
      <div>变化 · 百分点<strong id="senseDiff"></strong></div>
    </section>
    <div id="senseReadout"></div>
    <div class="sense-controls"><b>勾选后用训练均值替换</b><div class="row">
      <button type="button" id="senseAll" class="link">全选</button>
      <button type="button" id="senseReset" class="link">还原</button></div></div>
    <div class="sense-head"><span>模型输入</span><span>当日值</span><span>训练均值</span></div>
    ${features.map(f=>`<label class="sense-row">
      <span><input type="checkbox" value="${f.key}" ${f===largest?'checked':''} aria-label="替换${names[f.key]}">${names[f.key]}</span>
      <span>${show(f.key,f.value)}</span><span>${show(f.key,f.mean)}</span>
    </label>`).join('')}
    <div class="sense-foot">单独替换<b>${names[largest.key]}</b>时，概率变化最大。差值按未四舍五入的概率计算。试算只解释模型打分，不能说明市场涨跌的原因。</div>
    <details><summary>怎么算的？</summary>
      <p>沿用当时的模型和 ${record.metrics.n_train} 个训练样本。勾选的输入变回训练均值，其他输入保持原值。全选时只剩模型截距，结果可能和训练期上涨比例 ${pct(record.metrics.base_probability,2)} 不同。多个输入可以相关，组合试算未必对应一个真实交易日。</p>
      <p>涨跌幅由对数收益换算为简单收益。相对成交量为当日量除以含当天的 20 日均量。表中均值由训练期对数收益和对数量比的均值换算得出。波动率来自 20 日对数收益，按 252 日年化。</p>
      <p>每项输入先减去训练均值，再除以训练标准差，超出 ±3 的部分截到边界。勾选后该项标准分为零。用截距加上各项标准分乘系数的总和，再通过逻辑函数换算成概率。</p>
      <button id="senseSave" class="secondary">${icon('Download')}下载试算记录</button>
    </details></section>`);
  const root = $('sensitivity');
  const boxes = [...root.querySelectorAll('input')];
  const selected = () => new Set(boxes.filter(box=>box.checked).map(box=>box.value));
  const refresh = () => {
    const chosen = selected();
    const updated = chosen.size ? forecast(chosen) : original;
    const delta = (updated-original)*100;
    $('senseValue').textContent = pct(updated,2);
    $('senseDiff').textContent = Math.abs(delta)<1e-10 ? '0.00' : Math.abs(delta)<0.005 ? '≈ 0.00' : signed(delta);
    const verdict = updated>=0.5 ? '上涨' : '持平或下跌';
    const changed = (original>=0.5)!==(updated>=0.5);
    $('senseReadout').textContent = chosen.size ?
      '替换 '+chosen.size+' 项，按 50% 门槛'+(changed?'改为':'仍为')+'「'+verdict+'」。' :
      '已还原当日输入。按 50% 门槛，模型判断为「'+verdict+'」。';
    $('senseReset').disabled = chosen.size===0;
    $('senseAll').disabled = chosen.size===features.length;
  };
  root.onchange = refresh;
  $('senseReset').onclick = () => { boxes.forEach(b=>b.checked=false); refresh() };
  $('senseAll').onclick = () => { boxes.forEach(b=>b.checked=true); refresh() };
  $('senseSave').onclick = () => {
    const chosen = selected();
    const result = {as_of:record.as_of,code:record.universe[0],params:record.params,
      method:'将所选项的标准分置零，保持其余输入和全部系数不变。只用于模型敏感性分析。',explanation,
      replaced:[...chosen],original_probability:original,scenario_probability:forecast(chosen)};
    download(JSON.stringify(result,null,2),'EventLens_'+record.as_of+'_概率试算.json','application/json');
  };
  refresh();
}
