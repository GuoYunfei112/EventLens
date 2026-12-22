// Local presentation controls. Changing views never sends a research request.
(() => {
  const html = document.documentElement;
  const theme = $('themeSwap'), stage = $('stageMode');
  const glyph = d => '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.7" aria-hidden="true">'+d+'</svg>';
  const screen=glyph('<path d="M8 3H3v5M16 3h5v5M3 16v5h5M21 16v5h-5"/>');
  const exit=glyph('<path d="M3 8h5V3M21 8h-5V3M8 21v-5H3M16 21v-5h5"/>');
  const sun=glyph('<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19"/>');
  const moon=glyph('<path d="M21 13a9 9 0 1 1-10-10A8 8 0 0 0 21 13Z"/>');
  function reflect(){
    const night=html.dataset.scene==='night', active=html.classList.contains('presenting');
    theme.innerHTML=night?sun:moon;
    theme.setAttribute('aria-label',theme.title=night?'切换浅色界面':'切换深色界面');
    stage.innerHTML=(active?exit:screen)+'<span>'+(active?'退出演示':'演示')+'</span>';
    stage.setAttribute('aria-pressed',String(active));
    stage.setAttribute('aria-label',active?'退出演示':'进入演示模式');
    stage.title=active?'退出演示（Esc）':'全屏展示，多步分析完成后自动回放执行记录';
  }
  theme.onclick=()=>{
    html.dataset.scene=html.dataset.scene==='night'?'day':'night';
    try{localStorage.setItem('eventlens.appearance',html.dataset.scene)}catch{}
    const url=new URL(location.href);
    if(url.searchParams.has('theme')){
      url.searchParams.delete('theme');
      history.replaceState(history.state,'',url);
    }
    reflect();
    window.dispatchEvent(new CustomEvent('scenechange',{detail:{scene:html.dataset.scene}}));
  };
  const leave=()=>{
    if(!html.classList.contains('presenting'))return;
    html.classList.remove('presenting');
    window.dispatchEvent(new CustomEvent('presentationchange',{detail:{active:false}}));
    if(document.fullscreenElement===html)document.exitFullscreen?.().catch(()=>{});
    reflect();
  };
  stage.onclick=()=>{
    if(html.classList.contains('presenting'))return leave();
    html.classList.add('presenting');
    window.dispatchEvent(new CustomEvent('presentationchange',{detail:{active:true}}));
    reflect();
    if(document.fullscreenEnabled&&html.requestFullscreen)html.requestFullscreen().catch(()=>{});
    if(window.innerWidth>880)notice('演示模式已开启，多步分析完成后将自动回放任务分工。');
    else notice('演示模式已开启。');
  };
  document.addEventListener('fullscreenchange',()=>{if(!document.fullscreenElement)leave()});
  window.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&!$('panel').open&&!document.fullscreenElement&&html.classList.contains('presenting')&&!$('conversation').classList.contains('expanded'))leave();
  });
  reflect();
})();

// Each frame is one observed close. No interpolation of market values.
const eventStage=(()=>{
  const codes=['000300','399006'];
  let stop=()=>{};
  const W=820, L=8, R=752, Y=14, B=188;
  const x=i=>L+i*(R-L)/20;
  function markup(day,cases){
    const series=config.charts?.[day];
    if(!series)return '';
    const curves=codes.map(code=>series[code].map(v=>100*(v/series[code][0]-1)));
    const lo=Math.floor(Math.min(...curves.flat())),hi=Math.ceil(Math.max(...curves.flat()));
    const y=v=>Y+(B-Y)*(hi-v)/(hi-lo||1);
    const points=curves.map(v=>v.map((a,i)=>x(i)+','+y(a)).join(' '));
    const n=series.dates.length-1;
    return `<section class="event-chart">
      <div class="event-head"><div><small class="history-tag">历史事件回放</small><h1>${cases[day]}<time datetime="${day}">${day.replaceAll('-','.')}</time></h1></div>
      <div class="event-tabs" role="group" aria-label="选择历史事件">${Object.entries(cases).map(([d,label])=>`<button data-team="preset:${d}" aria-pressed="${d===day}">${label}</button>`).join('')}</div></div>
      <div class="event-key">${codes.map((code,k)=>`<span style="--k:var(--curve${k})">${esc(name(code))} <b id="quote${k}">${signed(100*(series[code][n]/series[code][n-1]-1))}%</b></span>`).join('')}<small id="quoteDate">${day} 当日涨跌</small></div>
      <div class="trace-box">
      <svg class="event-spark" role="img" viewBox="0 0 ${W} 218" preserveAspectRatio="none" aria-label="至${day}的累计涨跌，使用左右方向键逐日查看" tabindex="0">
        <defs><clipPath id="traceWindow"><rect x="0" width="${R+3}" height="200"/></clipPath>
        ${curves.map((_,i)=>`<linearGradient id="shade${i}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="var(--curve${i})" stop-opacity=".24"/><stop offset="1" stop-color="var(--curve${i})" stop-opacity=".015"/></linearGradient>`).join('')}</defs>
        ${[0,.25,.5,.75,1].map(t=>{const value=hi-(hi-lo)*t;return `<path d="M${L} ${y(value)}H${R}" class="tape-grid"/><text x="816" y="${y(value)+5}" text-anchor="end">${+value.toFixed(2)}%</text>`}).join('')}
        ${[0,5,10,15,20].map(i=>`<path d="M${x(i)} ${Y}V${B}" stroke-dasharray="3 5" class="tape-grid"/><text x="${x(i)}" y="214" text-anchor="${i===20?'end':i?'middle':'start'}">${series.dates[i].slice(5)}</text>`).join('')}
        <path d="M${L} ${y(0)}H${R}" class="tape-zero" stroke-dasharray="5 6"/>
        <g clip-path="url(#traceWindow)">${points.map((line,i)=>`<polygon fill="url(#shade${i})" points="${L},${B} ${line} ${R},${B}"/>`).join('')}
        ${points.map((line,i)=>`<polyline points="${line}" stroke="var(--curve${i})" vector-effect="non-scaling-stroke" stroke-width="2.5" fill="none" stroke-linejoin="round"/>`).join('')}</g>
        <path id="chartCursor" d="M${R} 6V${B}" stroke-dasharray="3 5"/>
        ${curves.map((a,k)=>`<g transform="translate(${R} ${y(a[n])})" id="dot${k}" fill="var(--curve${k})"><circle r="10" opacity=".16"/><circle r="5" stroke="var(--frame)" stroke-width="2"/></g>`).join('')}
      </svg>
      <div class="trace-tip" hidden></div></div>
      <div class="event-caption"><button type="button" id="tapePlay" title="逐日回放至事件日">${icon('Play')}行情回放</button>
      <span>累计涨跌幅 · 首日为 0%</span>
      <button class="take-study" data-prompt="完整复盘 ${day} 创业板和沪深300的成交量">复盘这一天 ${icon('ArrowUpRight')}</button></div>
    </section>`;
  }
  function bind(day){
    stop();
    const chart=document.querySelector('#turns .event-spark');
    if(!chart)return;
    const source=config.charts[day],tip=chart.parentNode.querySelector('.trace-tip');
    const clip=chart.querySelector('#traceWindow rect'),btn=$('tapePlay');
    const lines=[...chart.querySelectorAll('polyline')];
    let at=20,timer=null,paused=false;
    function inspect(i,hover=false){
      at=Math.min(20,Math.max(0,i));
      $('chartCursor').setAttribute('d','M'+x(at)+' 6V'+B);
      codes.forEach((code,k)=>{
        const point=lines[k].points.getItem(at);
        $('dot'+k).setAttribute('transform','translate('+point.x+' '+point.y+')');
        $('quote'+k).textContent=at?signed(100*(source[code][at]/source[code][at-1]-1))+'%':fmt(source[code][at]);
      });
      $('quoteDate').textContent=source.dates[at]+(at?' 当日涨跌':' 收盘点位');
      tip.hidden=!hover;
      if(hover){
        tip.style.left=Math.min(chart.clientWidth-157,Math.max(0,chart.clientWidth*x(at)/W+(at>10?-158:16)))+'px';
        tip.innerHTML='<b>'+source.dates[at]+' · 累计</b>'+codes.map((code,k)=>`<div>${esc(name(code))}<strong style="color:var(--curve${k})">${signed(100*(source[code][at]/source[code][0]-1))}%</strong></div>`).join('');
      }
    }
    const end=()=>{clearInterval(timer);timer=null;paused=false;clip.setAttribute('width',R+3);btn.innerHTML=icon('Play')+'行情回放';btn.setAttribute('aria-label','播放行情回放')};
    stop=end;
    btn.onclick=()=>{
      if(timer){clearInterval(timer);timer=null;paused=true;btn.innerHTML=icon('Play')+'继续回放';btn.setAttribute('aria-label','继续回放');return}
      btn.innerHTML=icon('Pause')+'暂停回放';btn.setAttribute('aria-label','暂停回放');
      function show(i){inspect(i);clip.setAttribute('width',x(i)+1)}
      if(!paused)show(0);
      timer=setInterval(()=>{
        if(!chart.isConnected||$('conversation').hidden){end();return}
        show(at+1);if(at===20)end();
      },320);
    };
    chart.onpointermove=e=>{
      if(timer||paused)return;
      const rect=chart.getBoundingClientRect();
      inspect(Math.round(((e.clientX-rect.left)*W/rect.width-L)*20/(R-L)),true);
    };
    chart.onkeydown=e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();end();inspect(at+(e.key==='ArrowLeft'?-1:1),true)}};
    chart.onpointerleave=chart.onblur=()=>{if(!timer&&!paused)inspect(20)};
  }
  return {markup,bind};
})();

