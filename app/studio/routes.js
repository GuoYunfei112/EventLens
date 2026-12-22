'use strict';

// Save research inputs in the fragment. No conversation, answer, key, guess or reveal is serialized.
const researchRoutes = (() => {
  const methods = ['跌幅最大','涨幅最大','绝对涨跌幅最大'];
  const charts = ['price','volume','return'];
  const allowed = {
    outcome:['volume','return'], post:[5,10], bandwidth:[10,15,20],
    stage:Array.from({length:20},(_,i)=>i), cutoff:[3,6,12], direction:['all','up','down']
  };
  function fragment(x, plot, source) {
    const q = new URLSearchParams();
    for (const key of Object.keys(config.defaults)) {
      if (key !== 'view') q.set(key, x[key]);
    }
    if (x.view === 'work') q.set('chart',plot);
    if (source) {
      const method = methods.indexOf(source.method);
      q.set('via',source.kind || 'extreme');
      q.set('market',source.code || x.control);
      q.set('until',source.end);
      if (source.kind) {
        q.set('rank',source.cutoff);
        q.set('side',source.direction);
      } else {
        q.set('method',method);
        q.set('days',source.count);
      }
    }
    return '#'+x.view+'?'+q;
  }

  function url(x, plot, source) {
    return location.origin + location.pathname + fragment(x,plot,source);
  }

  function check(value) {
    if (!value) throw Error('复现链接中的参数无效或不完整。请检查原始链接。');
  }

  async function decode(hash) {
    const [view, ...rest] = hash.slice(1).split('?');
    if (!view || view==='chat') return null;
    check(Object.hasOwn(labels,view));
    const x = {...config.defaults,view};
    if (!rest.length) {
      if (view==='radar') x.event=config.dates.at(-1);
      return {params:x,series:'price',selection:null};
    }
    check(rest.length===1 && hash.length<=800);
    const q=new URLSearchParams(rest[0]);
    const take=key=>{
      const vals=q.getAll(key);
      check(vals.length===1 && vals[0]);
      q.delete(key);
      return vals[0];
    };
    const pick=(key,choices)=>{
      const raw=take(key);
      const value=choices.find(v=>String(v)===raw);
      check(value!==undefined);
      return value;
    };
    const market=Object.keys(config.names);
    for(const key of Object.keys(config.defaults)){
      if(key==='view')continue;
      x[key]=pick(key,key==='event'?config.dates:['treated','control'].includes(key)?market:allowed[key]);
    }
    check(x.control!==x.treated);
    const plot=view==='work'?pick('chart',charts):'price';
    let selection=null;
    if(q.has('via')){
      const kind=pick('via',['alert','analog','chart','extreme']);
      const code=pick('market',market);
      const end=pick('until',config.dates);
      check(end>=x.event);
      if(kind==='extreme'){
        // Recompute the extreme instead of trusting a return or event supplied by a URL.
        const method=methods[pick('method',[0,1,2])];
        const days=take('days');
        check(/^[1-9]\d{0,3}$/.test(days) && +days<=config.dates.indexOf(end));
        const query='截至'+end+'近'+days+'个交易日'+name(code)+method+'的一天';
        const result=await api('parse',config.defaults,query);
        check(result.params.event===x.event && result.selection?.code===code && result.selection?.count===+days);
        selection=result.selection;
      }else{
        const cutoff=pick('rank',allowed.cutoff);
        const direction=pick('side',allowed.direction);
        selection={kind,code,end,cutoff,direction};
      }
    }
    check(![...q.keys()].length);
    return {params:x,series:plot,selection};
  }
  return {fragment,url,decode};
})();
