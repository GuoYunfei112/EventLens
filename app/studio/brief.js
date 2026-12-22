'use strict';

// Both dialogs, the print view and the Markdown file share the same frozen evidence.
const briefs = (() => {
  const hosted=!['localhost','127.0.0.1'].includes(location.hostname);
  const columns=['指标','估计或实测值','数据截至'];
  function evidence(x, records) {
    const unit=x.outcome==='volume'?'对数成交量点':'日对数百分点';
    const outcome=x.outcome==='volume'?'成交量':'收益率';
    const main=name(x.control);
    const pair=name(x.treated);
    const data=[];
    const add=(key,label,value)=>data.push([label,value,records[key].as_of]);
    const radar=records.radar?.metrics;
    const baseline=records.baseline?.metrics;
    const diff=records.did?.metrics;
    const jump=records.rdit?.metrics;
    const placebo=records.placebo?.metrics;
    const forecast=records.forecast?.metrics;
    if(radar && Number.isFinite(radar.return_pct))
      add('radar',main+' · 当日涨跌',signed(radar.return_pct)+'%');
    if(baseline) add('baseline',main+' · 窗口累计收益',signed(baseline.control_return_pct)+'%');
    if(diff) add('did',outcome+'双差 · '+x.post+' 日',signed(diff.coef)+' '+unit+'\n95% 区间 '+ci(diff));
    if(jump) add('rdit',main+' · '+outcome+'断点',signed(jump.coef)+' '+unit+'\n95% 区间 '+ci(jump));
    if(placebo) add('placebo','历史双差绝对值 ≥ 本次',placebo.n_ge+' / '+placebo.n+' 个伪事件');
    if(forecast) add('forecast',main+' · 次日上涨概率',pct(forecast.up_probability,2));
    const basis=[];
    if(diff) basis.push('双差按'+pair+'减'+main+'计算，比较事前 20 日与事件起 '+x.post+' 日。');
    if(jump) basis.push('断点单侧带宽为 '+x.bandwidth+' 日。');
    if(forecast) basis.push('预测只用事件日收盘及此前数据，未来五日从次日算起。');
    return {data,basis:basis.join('')};
  }
  function markdownTable(section) {
    if(!section.data.length)return '';
    const line=row=>'| '+row.map(v=>String(v).replaceAll('\n',' · ')).join(' | ')+' |';
    return [line(columns),'| :--- | :--- | ---: |',...section.data.map(line)].join('\n');
  }
  function viewTable(section) {
    return `<table class="brief-table"><thead><tr>${columns.map(c=>'<th>'+c+'</th>').join('')}</tr></thead>
      <tbody>${section.data.map(row=>'<tr>'+row.map((v,i)=>`<td data-label="${columns[i]}">${esc(v)}</td>`).join('')+'</tr>').join('')}</tbody></table>`;
  }
  function checks(x,records){
    const section=evidence(x,records);
    if(!section.data.length)return null;
    return {html:viewTable(section),markdown:markdownTable(section),basis:section.basis};
  }
  function build({x,asOf,title,mode,records,summary,source,findings,risks,reproduce,url,question}) {
    const section=evidence(x,records);
    const metaFields=['事件日 '+x.event,'观察截至 '+asOf,mode];
    const meta=metaFields.join('　·　');
    const safeQuestion=question ? '研究问题　'+question.replace(/\s+/g,' ').trim() : '';
    const sections=[
      ['摘要',[safeQuestion,summary]],
      ['数字核对',[section.data.length?section:null,section.basis]],
      ['数据说明',source],
      ['分析结果',findings],
      ['风险提示',risks],
      ['复现说明',[reproduce,url]]
    ];
    const html=[`<div class="brief-head"><div>EventLens　/　第 9 组</div><h2>${esc(title)}</h2><p>${metaFields.map(v=>'<span>'+esc(v)+'</span>').join('')}</p></div>`];
    const md=['# '+title,'EventLens · 第 9 组　'+meta];
    for(const [heading,raw] of sections) {
      const items=raw.filter(Boolean);
      if(!items.length)continue;
      html.push('<h3>'+heading+'</h3>');
      md.push('## '+heading);
      for(const text of items){
        if(text===section){
          html.push(viewTable(section));
          md.push(markdownTable(section));
        } else if(text===url){
          html.push(`<p class="study-link"><a class="link" href="${esc(url)}" target="_blank" rel="noopener">${icon('Link2')}${hosted?'按原参数打开本站分析':'按原参数打开本地分析'}</a>${hosted?'':' <small>需在本机启动 EventLens</small>'}</p>`);
          md.push('['+(hosted?'按原参数打开本站分析':'按原参数打开本地分析')+']('+url+')');
        } else {
          html.push(`<p${text===safeQuestion?' class="brief-question"':''}>${esc(text)}</p>`);
          // Keep user-entered markup literal in exported Markdown as well as HTML.
          md.push(text===safeQuestion?'    '+text:text);
        }
      }
    }
    return {html:'<article class="summary-sheet">'+html.join('')+'</article>',markdown:md.join('\n\n')};
  }
  function preparePrint() {
    const page=document.querySelector('#panel[open] .summary-sheet');
    if(!page)return;
    cleanup();
    const sheet=page.cloneNode(true);
    sheet.classList.add('print-sheet');
    document.body.append(sheet);
  }
  function cleanup(){document.querySelector('.print-sheet')?.remove()}
  function printBrief(){
    preparePrint();
    if(!document.querySelector('.print-sheet'))return;
    try{window.print()}catch{
      cleanup();
      notice('当前浏览器不支持打印，请先下载简报。');
    }
  }
  window.addEventListener('beforeprint',preparePrint);
  window.addEventListener('afterprint',cleanup);
  document.getElementById('panel').addEventListener('close',cleanup);
  return {build,printBrief,checks};
})();
