'use strict';

// Interpret only this view's completed estimates. Navigation uses the existing workspace handlers.
const viewGuide = (() => {
  const action = (key,label) => [`data-action="${key}"`,label];
  const choose = action('choose','另选交易日');
  const movement = v => v===0 ? '收平' : (v>0?'上涨 ':'下跌 ')+fmt(Math.abs(v))+'%';

  function work(main) {
    const other=name(p.treated);
    const r=study.research;
    const did=r?.analysis?.did;
    const m=did?.as_of<=study.as_of ? did.metrics : null;
    const volume=p.outcome==='volume';
    const metric=volume?'成交量':'日均收益';
    const info=r?.data_info;
    const today=study.radar?.metrics;
    let hint, next;
    if (m && Number.isFinite(m.coef)) {
      const spansZero=m.ci_lo<=0 && m.ci_hi>=0;
      const sign=m.coef>0?'走强':'走弱';
      const diffA=m.treated_post-m.treated_pre, diffB=m.control_post-m.control_pre;
      let direction=`${other}的${metric}相对${main}${sign}`;
      if (volume && diffA*diffB>0) {
        const larger=Math.abs(diffA)>Math.abs(diffB)?other:main;
        direction=`两组均${diffA>0?'放量':'缩量'}，${larger}的变化幅度更大`;
      }
      if (spansZero) direction='95% 区间包含零，分化方向仍不确定';
      hint=`${p.post} 日双差 ${signed(m.coef)}，${direction}。`;
      next=action('compare','换个条件比较');
    } else if (!info || info.pre_days<(volume?60:21)) {
      hint=`需要事件前 ${volume?60:21} 日的行情才能比较${metric}变化，请选更晚的事件日。`;
      next=choose;
    } else {
      const move=Number.isFinite(today?.return_pct)?`${main}事件日${movement(today.return_pct)}。`:'';
      hint=`${move}双差需要 ${p.post} 日，已收盘 ${info.post_days} 日。`;
      next=Number.isFinite(today?.price_rank)?['data-agent="radar"','看事件日排名']:action('compare','比较两组窗口');
    }
    return {
      glyph:'ArrowRightLeft', title:'事件后，两只指数分化了吗？',hint,next,
      facts:[
        ['先看双差',`比较事件起 ${p.post} 日和事前 20 日的均值变化。用${other}减${main}，正数表示前者相对走强，单位为${unit()}。`],
        ['再看断点',`只看${main}。用事件两侧各 ${p.bandwidth} 个交易日的走势，估计分界处的跳跃。事件日计作右侧第 1 日。`],
        ['如何归因',`复盘截至 ${study.as_of} 收盘。${m?.pretrend_p<0.05?'两组事前趋势已有差异。':''}同期其他消息也可能改变走势，不能把全部差异归因于这次事件。`]
      ]
    };
  }

  function radar(main) {
    const scan=study.radar;
    const windowSize=scan?.params?.rank_window || 121;
    const recent=scan?.alerts?.find(row=>row.date<=p.event && Number.isFinite(row.return_pct) && Number.isFinite(row.price_rank));
    let hint, next;
    if (recent) {
      hint=`${main}最近一次异动${movement(recent.return_pct)}，绝对涨跌幅在当时的 ${windowSize} 日中排第 ${recent.price_rank}。`;
      next=[`data-study="${esc(recent.date)}" data-origin="alert"`,`研究 ${recent.date}`];
    } else if (!Number.isFinite(scan?.metrics?.price_rank)) {
      hint=`${main}的日收益样本还不足 ${windowSize} 个，请选更晚的截止日。`;
      next=choose;
    } else {
      hint=`当前没有符合条件的交易日。筛查门槛为近 ${windowSize} 日绝对涨跌幅前 ${p.cutoff} 名。`;
      next=p.direction==='all'?choose:['data-set="direction" data-val="all"','查看全部方向'];
    }
    return {
      glyph:'ScanSearch', title:'哪些交易日值得复盘？',hint,next,
      facts:[
        ['看排名',`每天与此前 ${windowSize-1} 日比较，绝对涨跌幅排前 ${p.cutoff} 名才入选。名次越靠前，波动越大。按涨跌方向筛选不改变排名。`],
        ['看量比','当日成交量除以此前第 60 至 21 日的几何均量。大于 1 表示成交比这段基准期更活跃。'],
        ['看相似日',`以 ${p.event} 的涨跌、量比和前期走势找同向样本。只列在该日前已走完后续 5 日的样本，供历史对照。`]
      ]
    };
  }

  function predict(main) {
    const m=study.forecast?.metrics;
    const ready=study.forecast?.as_of===p.event && Number.isFinite(m?.up_probability);
    const hint=ready ?
      `${main}次日上涨概率 ${probLabel(m.up_probability)}，按 50% 门槛判为${m.up_probability>=.5?'上涨':'持平或下跌'}。` :
      `所选日无法生成${main}的预测，可换一个更晚的日期。`;
    return {
      glyph:'Target', title:'单日预测',hint,
      next:ready?action('audit-direction','核对历史成绩'):choose,
      facts:[
        ['读概率',`仅用截至 ${p.event} 收盘的量价信息。上涨概率描述可能性，不能当成预计涨幅。盲测时先独立判断，再看模型和实际结果。`],
        ['读区间',`五日区间看接下来 5 个交易日的累计收益。${ready && m.n_test_5d?`以往 ${m.n_test_5d} 次验证中，有 ${m.inside_5d} 次落在当时的预测区间内。`:'80% 是历史分位区间的目标覆盖率。'}`],
        ['比基准','基准只按训练期的上涨比例判断方向。比较同一批历史日期的准确率，比只看某天猜对与否更有参考价值。']
      ]
    };
  }

  function render() {
    const describe={work,radar,predict}[p?.view];
    if (!study || !describe) return '';
    const {glyph,title,hint,next,facts}=describe(name(p.control));
    return `<section id="viewGuide" aria-label="当前研究提示">
      <div class="vg-lead">
        <strong>${icon(glyph)}${title}</strong>
        <span>${esc(hint)}</span>
        <button type="button" id="guideNext" ${next[0]}>${esc(next[1])}${icon('ChevronRight')}</button>
      </div>
      <details id="guideRead"><summary>怎么读${icon('ChevronDown')}</summary>
        <dl>${facts.map(([title,detail])=>`<div><dt>${title}</dt><dd>${esc(detail)}</dd></div>`).join('')}</dl>
      </details>
    </section>`;
  }

  return {render};
})();
