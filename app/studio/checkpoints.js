'use strict';

// Only the trading calendar is read past as_of. The workbench's data-set
// handler preserves the current discovery and requests a new vintage on click.
const checkpoints = (() => {
  function mark(state, title, detail) {
    const symbol = {now:'CalendarClock', ready:'CircleCheck', waiting:'Clock3', short:'Info'}[state];
    return `<li class="cp-${state}">${icon(symbol)}<div><strong>${title}</strong><small>${detail}</small></div></li>`;
  }

  function advance(days, title, style = 'primary') {
    return `<button type="button" class="${style}" data-set="stage" data-val="${days - 1}">${title}${icon('ChevronRight')}</button>`;
  }

  function render() {
    const research = study.research;
    if (!research || (research.analysis.did && research.analysis.rdit)) return '';

    const dates = config.dates;
    const start = dates.indexOf(p.event);
    const {pre_days: pre, post_days: seen} = research.data_info;
    const current = seen === 1 ? '事件日' : `回放第 ${seen} 日`;
    const marks = [mark('now', current, `${esc(study.as_of)} 收盘`)];
    const next = [];
    let needsHistory = false, beyondEnd = false;

    // Match explore_agent's calibration window and previous-close requirements.
    for (const [key, label, acronym, days, prior] of [
      ['did', '双差', 'DID', p.post, 21],
      ['rdit', '断点', 'RDiT', p.bandwidth, p.bandwidth + 1]
    ]) {
      const required = p.outcome === 'volume' ? 60 : prior;
      const date = dates[start + days - 1]; // T is the first post-event close.
      const title = `<span>${label} </span>${acronym} · 第 ${days} 日`;
      if (pre < required) {
        needsHistory = true;
        marks.push(mark('short', title, `事前还缺 ${required - pre} 日`));
      } else if (!date) {
        beyondEnd = true;
        marks.push(mark('short', title, `仅到 ${esc(dates.at(-1))}`));
      } else if (research.analysis[key]) {
        marks.push(mark('ready', title, `${esc(date)} 已完成`));
      } else if (days > seen) {
        next.push({days, label});
        marks.push(mark('waiting', title, `${esc(date)} 收盘`));
      } else {
        marks.push(mark('short', title, '请检查行情'));
      }
    }

    const actions = [];
    if (next.length) {
      const first = next[0];
      const together = next.length > 1 && next[1].days === first.days;
      actions.push(advance(first.days, together ? '复核双差和断点' : `下一步 · 看${first.label}`));
      if (next.length > 1 && !together) actions.push(advance(next[1].days, '补齐两个窗口', 'secondary'));
    }
    if (needsHistory && p.outcome === 'volume' && pre >= 21) {
      actions.push('<button class="primary" data-set="outcome" data-val="return">改看收益率</button>');
    }
    if (needsHistory || beyondEnd || !actions.length) {
      const title = needsHistory ? '改选更晚日期' : beyondEnd ? '改选更早日期' : '切换日期';
      actions.push(button('choose', title, actions.length ? 'secondary' : 'primary'));
    }
    return `<section class="checkpoints" aria-label="事件回放进度">
      <ol>${marks.join('')}</ol><div class="cp-actions">${actions.join('')}</div>
    </section>`;
  }

  return {render};
})();
