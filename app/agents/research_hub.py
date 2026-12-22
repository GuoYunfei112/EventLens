"""Request-scoped research desk. The lead routes work; each desk owns its dependencies."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from collections import defaultdict

from studio_api import calendar, CODES, DEFAULT
from . import market_lab, quote_source, discovery_intent

DESKS = {
    "collect": ("news", "quotes", "align"),
    "study": ("signal", "breadth", "match"),
    "check": ("history5", "audit5"),
}

def moved(d,n):
    return (date.fromisoformat(d)+timedelta(days=n)).isoformat()

def fmt(x, spec="+.2f", suffix="%"):
    return format(x,spec)+suffix if x is not None else "暂无"

def parallel(items, fn):
    if not items:return {}
    with ThreadPoolExecutor(max_workers=min(len(items),4)) as pool:
        return dict(zip(items,pool.map(fn,items)))

class Lead:
    def __init__(self, scope, elapsed):
        self.spec = scope
        self.elapsed = elapsed
        self.gaps=[]
        self.notes=[]
        self.times={}
        self.sources=[]
        self.method=""
        self.series=[]
        self.events=[]
        self.headline=""
        self.args={}
        self.bound=None
        self.params=DEFAULT.copy()
        self.quotes={}
        self.linked=False

    def step(self,key,text,state="done",detail=None):
        now=self.elapsed()
        if state=="start":self.times[key]=now
        return dict(type="step", key=key, state=state, summary=text, at=now,
                    ms=round(now-self.times.get(key,now),1), detail=detail or {})

    def batch(self, jobs):
        # Emit the actual starts and completions, including failures, without fake timers.
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures={}
            for key,(message,fn) in jobs.items():
                yield self.step(key,message,"start")
                futures[pool.submit(fn)]=key
            for task in as_completed(futures):
                key=futures[task]
                try:
                    message,detail,ok=task.result()
                except (ValueError,KeyError,TimeoutError,OSError,ArithmeticError):
                    message,detail,ok="数据源或输入不可用，本项未完成。",{},False
                    self.gaps.append(message)
                yield self.step(key,message,"done" if ok else "pending",detail)

    def run(self,agent):
        s=self.spec
        tasks=[k for key,children in DESKS.items() for k in (key,*children)]
        yield dict(type="plan",tasks=tasks,title="事件研究" if s['query'] or s['start']==s['end'] else "区间异动扫描",
                   desk=s.copy(), intent="investigate",params=self.params.copy(),lead_api=agent,
                   selected=False,at=self.elapsed(),as_of=s['end'])
        yield from DataDesk(self).run()
        if self.quotes:
            yield from AnalysisDesk(self).run()
            yield from ValidationDesk(self).run()
            self.compile()
        else:
            self.headline=self.headline or '没有可核验的交易数据，已暂停分析和回测。'
        status="unavailable" if not self.series else "partial" if self.gaps else "complete"
        if self.series:
            self.notes.append("消息日期与行情同时出现，只能作为调查线索。仅凭价格和成交量无法确认原因。")
        hints=[]
        if self.series:
            if self.events and len(self.events)>1:
                hints.append('分析第一个异常日')
            if len(self.series)>1:hints.append('只看'+self.series[0]['name'])
            if not s['named'] and s['start']!=s['end']:
                hints.extend(['只看放量异常' if s['metric']!='volume' else '改为只看价格异动','改成前3名' if s['cutoff']!=3 else '改成前6名'])
            if self.bound and self.bound in calendar() and self.params['control'] in s['codes']:
                hints.append('完整复盘 '+self.bound+' '+CODES[self.params['control']]+' 的成交量')
        else:
            hints=["2025年7月有没有异常事件","2025年4月7日发生了什么"]
        d=dict(**s,events=self.events,series=self.series,method=self.method,sources=self.sources,
               gaps=list(dict.fromkeys(self.gaps)),notes=self.notes,source_note=getattr(self,'source_note',''),
               origin=getattr(self,'origin',''),peak=self.bound)
        yield dict(type="answer",status=status,headline=self.headline,desk=d,
                   paragraphs=self.notes,risks=d['gaps'],suggestions=hints[:4],
                   params=self.params,as_of=s['end'],points=[],at=self.elapsed())

    def compile(self):
        s=self.spec
        for code,stat in self.stats.items():
            q=self.quotes[code]
            test=self.tests.get(code,{})
            returns=self.returns.get(code,{})
            total=stat['total']
            hits=stat['hits']
            self.method=stat['method']
            self.series.append(dict(code=code,name=q['name'],source=q['source'],url=q['url'],basis=q['basis'],
                    total=total,eligible=stat['eligible'],first=stat['days'][0]['date'],last=stat['days'][-1]['date'],
                    count=len(hits),peak=stat['peak'],backtest=test,summary=q['name']+'在有效样本中触发 '+str(len(hits))+' 次。',**returns))
        for e in self.events:
            for r in e['signals']:
                f=next((v for v in self.tests.get(r['code'],{}).get('results',[]) if v['date']==r['date']),{})
                r.update({k:f.get(k) for k in ['forward_5d_pct','end_date','included']})
        if not self.series:
            self.headline="所选日期没有可分析的交易记录。"
            return
        single=s['start']==s['end']
        total=len({x['date'] for v in self.stats.values() for x in v['days']})
        n=sum(v['count'] for v in self.series)
        valid=sum(v['eligible'] for v in self.series)
        label='、'.join(x['name'] for x in self.series) if len(self.series)<3 else f"{len(self.series)} 个标的"
        if single:
            self.headline=f"{s['start']} · {label}，"+(f"{n} 个触发异常标准。" if valid else "历史样本不足，暂不能判断是否异常。")
        elif not valid:self.headline=f"{total} 个交易日有数据，但缺少完整历史窗口，无法判定异常。"
        elif n:
            self.headline=f"有。{label}共覆盖 {total} 个交易日，其中 {len(self.events)} 天触发异常，共 {n} 条信号。"
        else:self.headline=f"{label}在 {total} 个交易日的可评估样本中，未发现达到门槛的异常。"
        if self.events:
            # Select the broadest signal, using ranks and calendar order to break ties.
            best=min(self.events,key=lambda x:(-sum(v["hit"] for v in x["signals"]),min(v["rank"] or 999 for v in x["signals"]),x["date"]))
            self.bound=best['date']
            if not single:
                self.notes.insert(0,f"覆盖最广的异动日为 {self.bound}（并列时取排名靠前、日期较早者）。{best['summary']}")
        else:self.bound=max(x["last"] for x in self.series)
        if self.bound in calendar():
            k=next((x['code'] for x in self.series if x['code'] in CODES),None)
            if k:
                second=next((x for x in s['codes']+list(CODES) if x!=k and x in CODES),None)
                self.params.update(event=self.bound,control=k,treated=second,stage=0)
        comparisons=[x for x in self.series if x.get('period_return') is not None]
        if len(comparisons)>1:
            hi=max(comparisons,key=lambda x:x['period_return']);lo=min(comparisons,key=lambda x:x['period_return'])
            if hi['first']==lo['first'] and hi['last']==lo['last'] and hi is not lo:
                self.notes.append(f"从首日前收盘到末日收盘，{hi['name']} {fmt(hi['period_return'])}，{lo['name']} {fmt(lo['period_return'])}，相差 {hi['period_return']-lo['period_return']:.2f} 个百分点。")
        self.notes.append('历史回测只比较同一量价规则触发后的表现，不能据此预测本次事件的方向。')

class DataDesk:
    def __init__(self,r):self.r=r;self.s=r.spec

    def news(self):
        from . import event_sources
        s=self.s
        tool=event_sources.search_events if s['online'] else event_sources.local_events
        data=tool(s["query"],s['start'] or None,s['end'] or None,limit=8)
        self.r.sources=data["items"][:8]
        self.r.source_note=data.get("note","")
        return (f"查到 {len(self.r.sources)} 条候选来源。" if self.r.sources else '未找到匹配的公开消息。'),dict(items=self.r.sources,note=self.r.source_note),bool(self.r.sources) or not s['named']

    def prices(self):
        s=self.s
        r=self.r
        dates=calendar()
        extra={}
        if s['symbol']:
            symbol=quote_source.resolve_symbol(s['symbol']) if s['online'] else None
            if not symbol:
                msg="未能唯一定位「"+s['symbol']+"」。"+("请提供证券代码。" if s["online"] else "当前使用本地指数数据，请开启联网后重试或改用四个内置指数。")
                r.gaps.append(msg)
                return msg,{},False
            key=symbol["code"]
            if key=='000001' and symbol["kind"]=='stock':key='sz000001'
            s["codes"]=[key]
            extra[key]=symbol

        def fetch(k):
            cached=k in CODES
            local=dict(rows=market_lab.load_series(k),name=CODES[k],source='小组日线 · index_daily.csv',url='',basis='指数原始点位',note='') if cached else None
            if cached and dates[0]<=s["start"] and dates[-1]>=s["end"]:return local
            if s['online']:
                kind=extra[k]['kind'] if k in extra else 'index' if cached else 'stock'
                external=quote_source.fetch_series(k,moved(s['start'],-1500),s['end'],kind)
                if external['rows'] and external['rows'][-1]['date']>=s['start']:return external
                if not local:return external
                local['gap']=external['note'] or "没有补充到缓存以外的行情。"
            return local or dict(rows=[],note='需要开启联网数据并提供有效的沪深证券代码。')
        packs=parallel(s["codes"],fetch)
        meta=[]
        for k,pack in packs.items():
            if not pack['rows']:
                r.gaps.append(k+' · '+pack['note'])
                continue
            if pack.get('gap'):r.gaps.append(pack['gap'])
            first=pack["rows"][0]["date"]
            last=pack["rows"][-1]["date"]
            if pack['source'].startswith('小组') and (s['start']<first or s['end']>last):
                r.gaps.append(f"本地日线只覆盖 {first} 至 {last}，区间外不参与分析。可开启联网补充。")
            pack['rows']=[x for x in pack['rows'] if x['date']<=s['end']]
            if not pack['rows'] or pack['rows'][-1]['date']<s['start']:
                r.gaps.append(k+' 在这段时间内没有收盘数据。')
                continue
            r.quotes[k]=pack
            meta.append(dict(code=k,name=pack['name'],source=pack['source'],url=pack['url'],first=first,last=pack['rows'][-1]['date'],n=len(pack['rows']),basis=pack["basis"]))
        return f"取得 {len(meta)} 组价量日线。",dict(series=meta,gaps=r.gaps.copy()),bool(meta)

    def resolve(self):
        # A publication date or an LLM's remembered date cannot establish the event date.
        r,s=self.r,self.s
        verified=[v for v in r.sources if v.get("date_kind")=="event" and v.get('date')]
        if len({v["date"] for v in verified})!=1 or any(v.get("ambiguous") for v in verified):
            r.headline="找到了多个可能日期，请从下方选择观察日。" if r.sources else "还不能确定这个事件发生在哪一天。"
            if r.sources and not verified:r.headline="检索到的是报道日期，请先选择要分析的观察日。"
            r.gaps.append("请提供事件日期或更具体的名称。未确认日期前，不会套用示例行情。" if s['online'] else "离线资料有限。可开启联网查找公开消息，或直接补充日期。")
            return False
        event=verified[0]
        r.origin=event['date']
        anchor=event.get('reaction_date') or r.origin
        days=calendar()
        if days[0]<=anchor<=days[-1]:anchor=next(d for d in days if d>=anchor)
        s.update(start=anchor,end=anchor)
        r.notes.append(f"资料记载日期为 {r.origin}，观察 {anchor} 收盘。休市或收盘后公布的消息移至下一交易日；该观察日不代表已证实因果关系。")
        return True

    def run(self):
        r,s=self.r,self.s
        yield r.step('collect','确定事件、时间和所需行情。','start')
        news=('核对公开信息和日期。',self.news)
        quotes=('读取标的历史和观察区间。',self.prices)
        if not s['start']:
            yield from r.batch({'news':news})
            if not self.resolve():
                yield r.step('collect',r.headline,'pending')
                return
            yield from r.batch({'quotes':quotes})
        else:
            yield from r.batch({'news':news,'quotes':quotes})
            if s['query'] and not r.sources:r.gaps.append('没有找到能验证该名称的资料，仅按指定区间分析行情。')
        yield r.step('align','核查交易日、价格与成交量字段。','start')
        for k in list(r.quotes):
            rows=r.quotes[k]['rows']
            if len({v['date'] for v in rows})!=len(rows) or any(v['close']<=0 or v['volume']<0 for v in rows):
                del r.quotes[k];r.gaps.append(k+' 的日期重复或价量不合法，已排除。')
        msg=(s['start']+' 至 '+s['end']) if r.quotes else '缺少该区间的可用收盘数据。'
        yield r.step('align',msg,'done' if r.quotes else 'pending',dict(codes=list(r.quotes)))
        yield r.step('collect',f"可研究 {len(r.quotes)} 个标的。",'done' if r.quotes else 'pending')

class AnalysisDesk:
    def __init__(self,r):self.r=r;self.s=r.spec

    def signals(self):
        r,s=self.r,self.s
        r.stats=parallel(list(r.quotes),lambda k:market_lab.screen(r.quotes[k]['rows'],s['start'],s['end'],s['cutoff'],s['metric']))
        counts={k:len(v['hits']) for k,v in r.stats.items()}
        return f"识别 {sum(counts.values())} 条信号。",dict(counts=counts),True

    def breadth(self):
        r,s=self.r,self.s
        for k,v in r.quotes.items():
            rows=v['rows']
            window=[x for x in rows if x['date']>=s['start']]
            prior=len(rows)-len(window)
            ret=(window[-1]['close']/rows[prior-1]['close']-1)*100 if prior else None
            r.returns[k]=dict(period_return=ret,close=window[-1]['close'])
        return "按各标的首日前收盘计算区间涨跌。",r.returns,True

    def run(self):
        r,s=self.r,self.s
        r.stats={};r.returns={}
        yield r.step('study','核对价格、量能和相关消息。','start')
        yield from r.batch({'signal':('按每个收盘日滚动排名。',self.signals),'breadth':('并行比较各标的区间收益。',self.breadth)})
        yield r.step('match','按交易日合并多个标的，匹配可核对的日期。','start')
        byday=defaultdict(list)
        for k,stats in r.stats.items():
            for point in stats['days'] if s['start']==s['end'] else stats['hits']:
                byday[point['date']].append(dict(**point,code=k,name=r.quotes[k]['name']))
        for d,signals in sorted(byday.items()):
            ordered=sorted(signals,key=lambda x:(x['rank'] or 999,-abs(x['ret'] or 0)))
            sources=[v for v in r.sources if d in (v.get('date'),v.get('reaction_date'))]
            title=(s['query'] if s['query'] and s['start']==s['end'] else '、'.join(v['name'] for v in ordered)+('异动' if any(v['hit'] for v in ordered) else '行情'))
            summary='；'.join(f"{v['name']} {fmt(v['ret'])}，量比 {fmt(v['volume_ratio'],'.2f',' 倍')}，{v['reason']}" for v in ordered)+'。'
            r.events.append(dict(date=d,title=title,signals=ordered,summary=summary,sources=sources))
        yield r.step('match',f"合并得到 {len(r.events)} 个观察日。",detail=dict(dates=list(byday),matched=sum(bool(x['sources']) for x in r.events)))
        yield r.step('study',f"完成 {len(r.stats)} 组分析。",'done' if r.stats else 'pending')

class ValidationDesk:
    def __init__(self,r):self.r=r;self.s=r.spec

    def history(self):
        r,s=self.r,self.s
        r.tests=parallel(list(r.stats),lambda k:market_lab.backtest(r.quotes[k]['rows'],s['start'],s['end'],s['cutoff'],s['metric']))
        counts={k:t["n"] for k,t in r.tests.items()}
        return "逐标的比较信号后 5 日收益与历史基线。",dict(sample_count=counts),bool(any(counts.values()))

    def audit(self):
        r,s=self.r,self.s
        for code,v in r.stats.items():
            if v['eligible']<v['total']:
                r.gaps.append(f"{r.quotes[code]['name']}有 {v['total']-v['eligible']} 日历史窗口不足，已从信号筛选中排除。")
        return "只用信号日及之前的行情排名。",dict(cutoff=s['end'],eligible={k:v['eligible'] for k,v in r.stats.items()}),True

    def run(self):
        r=self.r;r.tests={}
        yield r.step('check','检验结果是否使用了未来行情。','start')
        yield from r.batch({'history5':('检验过去的同类信号。',self.history),'audit5':('核查有效天数和样本边界。',self.audit)})
        ok=True
        for k,test in r.tests.items():
            if (test['history_end'] and test['history_end']>=self.s['start']) or any(v['end_date']>self.s['end'] for v in test['results']):
                raise ValueError("回测数据超出观察范围，未生成结论。")
            if not test['n']:
                r.gaps.append(f"{r.quotes[k]['name']}没有足够的历史信号用于回测。");ok=False
        yield r.step('check','已核对样本边界与 5 日回测。' if ok and r.tests else '回测样本不足，仅保留已验证部分。','done' if ok and r.tests else 'pending')

def investigate(body,elapsed,hints=None,agent=None):
    scope=discovery_intent.request_scope(body,hints)
    yield from Lead(scope,elapsed).run(agent)

