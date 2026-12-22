"""Connect dated macro disclosures with observable A-share responses.

Calendar selection never sees price changes. Return ranking happens only after
selecting the evidence, aligning dates and enforcing the observation cutoff.
"""

from bisect import bisect_left
import re

from studio_api import calendar
from . import discovery_intent as di, live_search, market_data, finance_tools

PROXY = "000001"
GENERAL = re.compile(
    r"^(?:中国|国内|中国内地|内地|沪深|整个)?(?:大盘(?:指数|股市|行情)?|市场(?:整体)?|股市|股票市场|股票|证券市场|资本市场|两市|A股(?:大盘|市场|指数)?|A股股市|沪深股市|宽基指数|主要股指|股指|指数|全市场|两大指数)$",
    re.I,
)
BROAD = re.compile(
    r"大盘(?!股|成长|价值|蓝筹|ETF)|股市|股票市场|A股(?:市场)?|两市|市场整体|整体市场", re.I
)
# Use public topic names, never a raw user query or portfolio, for an optional news lookup.
TOPICS = {
    "关税": r"关税|贸易摩擦|贸易战|经贸谈判|中美.{0,5}(?:经贸|会谈|磋商)|日内瓦|贸易冲突|贸易政策",
    "美联储": r"美联储|美国降息|联邦基金|FOMC",
    "降准": r"降准|存款准备金",
    "降息": r"降息|政策利率|LPR|利率下调",
    "货币政策": r"货币政策|央行|中国人民银行|降准降息|宽松政策",
    "财政政策": r"财政政策|特别国债|以旧换新|两新",
    "政府工作报告": r"政府工作报告|全国两会|两会",
    "GDP": r"GDP|国内生产总值|国民经济|上半年经济数据",
    "CPI": r"CPI|居民消费价格",
    "PMI": r"PMI|采购经理",
    "政治局会议": r"政治局会议|中央政治局",
    "中央经济工作会议": r"中央经济工作会议",
    "印花税": r"印花税",
    "国九条": r"国九条",
    "反内卷": r"反内卷|无序竞争|统一大市场",
    "汇金": r"汇金|国家队",
    "四中全会": r"四中全会|十五五",
}
EXPLICIT = re.compile(
    r"宏观(?:经济)?(?:大事|事件|消息|新闻|政策|因素|冲击|面|数据|环境|变化|形势)|宏观.{0,6}(?:影响|驱动|扰动)|财经大事|政策事件|大事记"
)
NEWS = re.compile(
    r"大事|重大事件|重要事件|大事件|政策|消息|新闻|重要会议|黑天鹅|哪些事件|哪些.{0,8}事件|什么.{0,6}事件|发生了什么|影响.{0,10}事件|事件.{0,12}影响"
)
ANALYSIS = re.compile(
    r"影响|冲击|反应|效果|表现|涨跌|涨了|跌了|作用|发生|原因|重要|哪些|盘点|复盘|整理|事件|分析|怎么走|怎么样"
)
OTHER = re.compile(
    r"异常事件|异动|异常交易|异常收益|超额收益|市场模型|时间断点|双重差分|双差|工具变量|安慰剂|DID|RDD|RDiT|CAR|次日预测|怎么识别|如何识别|因果效应|因果分析|研究方法|什么是|解释一下什么|定义|写诗|笑话",
    re.I,
)
NARROW = re.compile(
    r"^(?:那|换|改|再|以|能否|请|就|只|比如|例如|比方说|我指|我是说|详细|具体|其中|如果|看|用|比较|对比|哪个|哪次|按|这些|能说明|第|上证|沪深|中证|创业板|聚焦|只说|还有|收窄|继续)|呢$|影响最大|跌得最|涨得最|哪.{0,6}最大"
)
RESET = re.compile(r"新话题|换个话题|新问题|重新开始|新研究|忽略上|不接续")
METRICS = re.compile(
    r"波动率|相关性|相关系数|回撤|夏普|风险|年化|收益率是多少|收盘价|画图|估值|财报|预测|明天|仓位|净利润|涨跌幅|价格|量比|成交量|最近|过去|近\d+日"
)
MAX_EVENTS = 16


def topic(text):
    return next((name for name, pattern in TOPICS.items() if re.search(pattern, text, re.I)), "")


def requested(q, previous=None, hint=None):
    if RESET.search(q):
        previous = {}
    named = topic(q)
    if (
        OTHER.search(q)
        and not EXPLICIT.search(q)
        and not (previous and previous.get("kind") == "macro" and "因果" in q)
    ):
        return False
    if (
        re.search("为什么|为何|原因|什么引起", q)
        and re.search("大跌|大涨|暴涨|暴跌|跳水|猛涨|猛跌", q)
        and (di.DAY.search(q) or di.SHORT_DAY.search(q))
    ):
        return True
    if (
        previous
        and previous.get("kind") == "macro"
        and re.search("因果|证明|能否归因", q)
        and not re.search("设计|怎么做|什么是|如何证明", q)
    ):
        return True
    if EXPLICIT.search(q) and (
        ANALYSIS.search(q) or BROAD.search(q) or di.YEAR.search(q) or di.MONTH.search(q)
    ):
        return True
    if (
        named
        and (ANALYSIS.search(q) or re.search("对股市|对大盘|对上证", q))
        and not re.search("九二四|金融委|春节复市", q)
    ):
        return True
    if (
        (
            NEWS.search(q)
            or re.search("受到.{0,5}影响|有什么影响|受什么影响|哪些因素|什么因素|受到了什么", q)
        )
        and (BROAD.search(q) or di.INDEX.search(q))
        and ANALYSIS.search(q)
    ):
        return not bool(re.search(r"九二四|924政策|金融委|春节(?:后)?复市", q))
    if previous and previous.get("kind") == "macro" and not METRICS.search(q) and len(q) < 100:
        if re.search("天气|菜谱|作文|笑话|旅游|写诗|帮我买|密码|股票代码|怎么做菜", q):
            return False
        return bool(
            named
            or (
                NARROW.search(q)
                or di.YEAR.search(q)
                or di.MONTH.search(q)
                or re.search(r"^(?:[0-9]+个?)?(?:交易日|日|天)|因果|原因|涨.{0,3}最大|跌.{0,3}最大", q)
            )
            and (
                di.INDEX.search(q)
                or di.CODE.search(q)
                or di.YEAR.search(q)
                or di.MONTH.search(q)
                or re.search(
                    r"交易日|天|窗口|事件|第\d+|因果|原因|哪次|哪个|哪条|最大|最小|最强|最多|具体|展开|详[细说]|前后|上半年|下半年|去年|今年|季度|大盘|数据来源|来源|换成|依据",
                    q,
                )
            )
        )
    if hint and hint.get("intent") == "macro" and not METRICS.search(q):
        return bool(re.search("宏观|重大|新闻|政策|大事|影响|驱动|消息|冲击|因素|利好|利空", q))
    return False


def _period(q, prior):
    today = di._today()
    year = prior.get("start", str(today.year))[:4]
    q = re.sub(r"(?<=[0-9])(?=今年|去年|前年)", ",", q)
    if (
        prior
        and not di.YEAR.search(q)
        and not re.search(r"今年|去年|前年|20\d\d[./-]", q)
        and (di.MONTH.search(q) or re.search(r"季度|[Qq][1-4]|上半年|下半年", q))
    ):
        q = year + "年" + q
    if re.search(r"\d+个?(?:月|周|年)前", q):
        raise ValueError("请用具体年份或月份指定事件范围。")
    if (
        di.DAY.search(q)
        or di.MONTH.search(q)
        or di.YEAR.search(q)
        or re.search(r"今年|去年|前年|本月|上月|上个月|上周|上半年|下半年|季度", q)
    ):
        a, b = di.window(q, {})
        if a and b:
            if a > today.isoformat() or b < a:
                raise ValueError("请核对事件区间，不能晚于今天或颠倒起止日期。")
            return a, min(b, today.isoformat()), ""
    recent = di.RECENT.search(q)
    if recent and not prior:
        a, b = di.window(q, {})
        return a, b, "近期按本地可用交易日确定日期。"
    if prior.get("start") and prior.get("end"):
        return prior["start"], prior["end"], ""
    y = today.year - 1
    return f"{y}-01-01", f"{y}-12-31", f"未指定年份，先按最近完整自然年 {y} 年梳理。"


def make_plan(q, previous, codes, hint):
    old = previous if previous.get("kind") == "macro" and not RESET.search(q) else {}
    follow = bool(
        old
        and not EXPLICIT.search(q)
        and not (NEWS.search(q) and di.YEAR.search(q) and not NARROW.search(q))
    )
    prior = old if follow else {}
    a, b, assumption = _period(q, prior)
    if not codes and prior:
        codes = prior.get("codes", [])
    if (
        re.search(
            r"恒生|日经|道琼斯|标普|CAC40|德国股市|法国股市|欧股|日股|英股|DAX|富时|韩国股市|英国股市|伦敦股市|印度股市",
            q,
            re.I,
        )
        and not codes
        and not re.search(r"A股|中国股市", q, re.I)
    ):
        raise ValueError("本工具使用中国内地市场行情，请指定要研究的沪深指数或股票。")
    if not codes and re.search("个股|某只股票|这只股票|该股|本公司|公司股价|股票代码", q):
        raise ValueError("想看哪只股票对这些事件的反应？请补充证券简称或代码。")
    if len(codes) > 4:
        raise ValueError("宏观事件对照一次最多比较四个标的，请指定要看的指数或股票。")
    name = topic(q)
    if not name and not re.search("所有|全部|完整|其他事件|各类|不限定|不限", q):
        name = prior.get("topic", "")
    if not name and hint.get("topic") in TOPICS and hint["topic"] in q:
        name = hint["topic"]
    width = re.search(r"(?<!\d)(\d+)个?(?:交易日|日|天)", di.SHORT_DAY.sub("", di.DAY.sub("", q)))
    post = int(width[1]) if width else prior.get("post", 5)
    if re.search("只看当[日天]|只算首日|仅当[日天]", q) or a == b and not width:
        post = 1
    if not 1 <= post <= 60:
        raise ValueError("请指定 1 至 60 个交易日的观察窗口。")
    rank = (
        "up"
        if re.search("最大涨幅|涨得最|涨幅最大|利好最大|涨最多", q)
        else "down"
        if re.search("跌得最|跌幅最大|最大跌幅|利空最大|跌最多", q)
        else "abs"
    )
    index = re.search("第([1-9]\\d?|一|二|三|四|五|六|七|八|九|十)(?:个|条|次|件)", q)
    focus = int(index[1]) if index and index[1].isdigit() else di._number(index[1]) if index else 0
    banned = bool(re.search(r"(不要|不用|别|无需|不需要|不必|不)(?:再)?(?:画|绘|制|提供图|显示图)", q))
    chart = bool(re.search("画图|画一|画出|走势|绘图|曲线|制图|折线|图表|作图", q)) and not banned
    return dict(
        kind="macro",
        codes=codes or [PROXY],
        steps=["macro", "disclosures"] + (["chart"] if chart else []),
        bans=["chart"] if banned else [],
        start=a,
        end=b,
        post=post,
        topic=name,
        rank=rank,
        focus=focus,
        assumption=assumption,
        proxy=not codes,
        domestic=bool(re.search("央行|国内降息|中国降息|人民银行", q)) and "美联储" not in q,
        specific=bool(re.search("最[大小强]|最剧烈|涨得最|跌得最|跌最多|涨最多", q)),
        annual=bool(re.fullmatch(r"\d{4}-01-01", a) and b == a[:4] + "-12-31"),
        ask_cause=bool(re.search("因果|证明|导致|净效应", q)),
    )


def _entries(p, online):
    """Discover events before requesting prices. Never substitute a bundled event list."""
    if not online:
        raise ValueError(
            "当前未启用联网，无法检索和核实宏观事件。请启用公开资料检索，"
            "或提供具体交易日和标的，单独分析本地行情。"
        )
    start, end = p["start"], p["end"]
    name = p.get("topic") or "宏观政策"
    known = calendar()
    first = start
    if start == end and known[0] < start <= known[-1]:
        # Include announcements after the previous close and during exchange holidays.
        first = known[bisect_left(known, start) - 1]
    found = live_search.search(name, first, end, limit=MAX_EVENTS)
    notes = list(found.get("notes", []))
    events, seen = [], set()
    for item in found.get("items", []):
        day, session = item.get("date"), item.get("session")
        title, link = item.get("title"), item.get("url")
        if (
            not di.valid_day(day)
            or not first <= day <= end
            or not title
            or not live_search.allowed_article(link)
            or link in seen
        ):
            continue
        # A directory entry without a verifiable date remains visible as a lead only.
        verified = item.get("verified") is True and di.valid_day(session) and session >= day
        if not verified:
            session = day
        if known[0] <= session <= known[-1]:
            session = known[bisect_left(known, session)]
        if day < start and (not verified or session != start):
            continue
        snippet = item.get("snippet") or ""
        if p.get("domestic") and "美联储" in title + snippet:
            continue
        if name == "GDP" and "目标" in title:
            continue
        seen.add(link)
        events.append(
            dict(
                title=title,
                date=day,
                session=session,
                verified=verified,
                detail=(snippet[:300].rstrip() + ("…" if len(snippet) > 300 else "")) or title,
                timing=item.get("timing") or "未能核实披露时间。",
                source=item.get("source") or "公开资料",
                url=link,
            )
        )
    events.sort(key=lambda v: (v["date"], v["session"]))
    if not events:
        reason = " ".join(notes[-2:])
        raise ValueError(
            f"联网检索未找到 {start} 至 {end} 可核对的{name}资料。"
            + reason
            + " 请尝试更具体的主题或调整日期。"
        )
    if p.get("focus"):
        if p["focus"] > len(events):
            raise ValueError(f"本次仅有 {len(events)} 条资料，请核对事件序号。")
        events = [events[p["focus"] - 1]]
    return events, notes


def _fmt(x):
    return "—" if x is None else f"{x:+.2%}"


def _day(d):
    return f"{int(d[5:7])}月{int(d[8:])}日"


def _measure(s, code, day, n):
    labels = list(s["prices"].index)
    j = bisect_left(labels, day)
    if j == 0 or j + n > len(labels) or labels[j] != day:
        return None
    if set(s["meta"]["invalid_returns"]).intersection(labels[j : j + n]):
        return None
    prices = s["prices"][code]
    return float(prices.iloc[j + n - 1] / prices.iloc[j - 1] - 1)


def _describe(p, events, results, s):
    code = p["codes"][0]
    name = s["names"][code] if s else market_data._label(code)
    scope = p["start"][:4] + " 年" if p["annual"] else f"{p['start']} 至 {p['end']} "
    valid = [v for v in results if v["code"] == code and v["day_return"] is not None]
    if not valid:
        if not any(e["verified"] for e in events):
            return f"{scope}找到 {len(events)} 条待核实线索，尚不能计算公告日市场反应。", []
        return f"{scope}找到 {len(events)} 条相关资料，当前缺少可对齐的{name}行情。", []
    direction = p["rank"]
    key = (
        (lambda x: x["day_return"])
        if direction == "up"
        else (lambda x: -x["day_return"])
        if direction == "down"
        else (lambda x: abs(x["day_return"]))
    )
    lead = max(valid, key=key)
    first = lead["day_return"]

    def move(x):
        return "上涨" if x > 0 else "下跌" if x < 0 else "持平"

    label = (
        "涨幅最大"
        if direction == "up" and first > 0
        else "跌幅最大"
        if direction == "down" and first < 0
        else "波动最大"
        if direction == "abs"
        else "涨跌幅最高"
        if direction == "up"
        else "涨跌幅最低"
    )
    intro = (
        f"{scope}选取的 {len(valid)} 个事件中，{name}首日{label}的是{_day(lead['session'])}"
        if len(valid) > 1
        else f"{lead['title']}，{_day(lead['session'])}{name}"
    )
    headline = f"{intro}{'，' if len(valid) > 1 else ''}{move(first)} {abs(first):.2%}。"
    fact = events[lead["index"]]
    start = fact["date"]
    narrative = []
    if len(valid) > 1:
        shifted = f"本次从{_day(lead['session'])}开始观察。" if fact["date"] != lead["session"] else ""
        narrative.append(f"{_day(start)}，{fact['title']}。" + shifted + fact["timing"])
    else:
        narrative.append(fact["detail"] + " " + fact["timing"])
    if p["post"] > 1 and lead["window_return"] is not None:
        w = lead["window_return"]
        rebound = (1 + w) / (1 + first) - 1
        phrase = (
            "与首日持平"
            if abs(rebound) < 0.00005
            else (
                "收复了部分跌幅"
                if first < 0 and w < 0
                else "扭转了首日跌势"
                if first < 0
                else "延续了涨势"
            )
            if rebound > 0
            else (
                "回吐了部分涨幅" if first > 0 and w > 0 else "由涨转跌" if first > 0 else "跌幅进一步扩大"
            )
        )
        narrative.append(
            f"把观察期拉长到 {p['post']} 个交易日，{name}累计{move(w)} {abs(w):.2%}。"
            f"从首日收盘到{_day(lead['window_end'])}收盘，指数{move(rebound)} {abs(rebound):.2%}，{phrase}。"
        )
    if len(p["codes"]) > 1:
        others = [
            f"{s['names'][v['code']]} {_fmt(v['day_return'])}"
            for v in results
            if v["index"] == lead["index"] and v["code"] != code
        ]
        narrative.append("同一交易日，" + "，".join(others) + "。")
    opposite = [v for v in valid if v["day_return"] * first < 0]
    if opposite and not p["specific"]:
        v = max(opposite, key=lambda x: abs(x["day_return"]))
        narrative.append(
            f"另一个值得对照的节点是{v['title']}。{_day(v['session'])}，{name}{move(v['day_return'])} {abs(v['day_return']):.2%}。"
            + events[v["index"]]["timing"]
        )
    if len(valid) > 2 and not p["specific"]:
        dates = {v["session"]: v["day_return"] for v in valid}
        up = sum(x > 0 for x in dates.values())
        down = sum(x < 0 for x in dates.values())
        unchanged = f"、{len(dates) - up - down} 次持平" if up + down < len(dates) else ""
        headline = (
            f"{scope}选取的 {len(dates)} 个事件观察日里，{name} {up} 次上涨、{down} 次下跌{unchanged}。"
            f"波动最大的是{_day(lead['session'])}，当天{move(first)} {abs(first):.2%}。"
        )
        if p["annual"] and not s["meta"]["partial"] and s["meta"]["base_date"]:
            prices = s["prices"][code]
            yearly = float(prices.iloc[-1] / prices.iloc[0] - 1)
            narrative.insert(
                0,
                f"从全年看，{name}累计{move(yearly)} {abs(yearly):.2%}。这个数字覆盖全年所有交易日，不能把它分摊给下列事件。",
            )
    if p["ask_cause"]:
        headline = "单凭这些涨跌无法识别事件的净因果效应。" + headline
    return headline, narrative


def study(p, source):
    events, notes = _entries(p, source["online"])
    # The news calendar remains useful when a symbol has no cached prices.
    try:
        if not any(e["verified"] for e in events):
            raise ValueError("尚无可核实的发布时间或日期，仅列出线索，未计算行情。")
        s = market_data.get_market(p["codes"], start=p["start"], end=p["end"], **source)
        meta = dict(s["meta"])
    except ValueError as exc:
        notes.append(str(exc))
        s = None
        meta = dict(
            source="公开事件资料",
            basis="缺少有效日线",
            requested_start=p["start"],
            requested_end=p["end"],
            partial=True,
        )
    n = p["post"]
    cols = ["事件", "观察日"]
    if len(p["codes"]) > 1:
        cols.append("标的")
    cols.append("首日涨跌")
    if n > 1:
        cols.append(f"{n} 日累计")
    rows, records, details, sources = [], [], [], []
    known = calendar()
    for j, e in enumerate(events):
        d = e["session"]
        if known[0] <= d <= known[-1]:
            d = known[bisect_left(known, d)]
        elif s and s["dates"][0] <= d <= s["dates"][-1]:
            d = s["dates"][bisect_left(s["dates"], d)]
        title = e["title"]
        details.append(
            [str(j + 1), e["date"], e["detail"], e["timing"] if e["verified"] else "时点尚待核实"]
        )
        sources.append(dict(title=f"{j + 1}. {e['source']} · {title}", url=e["url"]))
        for code in p["codes"]:
            can_use = bool(s and e["verified"] and d in s["dates"])
            daily = _measure(s, code, d, 1) if can_use else None
            total = _measure(s, code, d, n) if can_use else None
            end = s["dates"][s["dates"].index(d) + n - 1] if total is not None else None
            records.append(
                dict(
                    index=j,
                    code=code,
                    title=title,
                    date=e["date"],
                    session=d,
                    verified=e["verified"],
                    day_return=daily,
                    window_return=total,
                    window_end=end,
                )
            )
            label = [s["names"][code] if s else market_data._label(code)] if len(p["codes"]) > 1 else []
            rows.append(
                [str(j + 1) + ". " + title, d if e["verified"] else "待核时点", *label, _fmt(daily)]
                + ([_fmt(total)] if n > 1 else [])
            )
    partial = any(v["window_return"] is None for v in records)
    if partial:
        notes.append("“—”表示缺少完整窗口或尚未核实披露时点，不补用区间外的行情。")
    overlap = any(
        a["window_end"] and a["session"] <= b["session"] <= a["window_end"]
        for i, a in enumerate(records)
        for b in records[i + 1 :]
        if b["code"] == a["code"]
    )
    if overlap:
        notes.append("有些事件的观察期重叠，同一段行情可能包含多条消息，各行收益不能相加。")
    headline, paragraphs = _describe(p, events, records, s)
    unit = "、".join(s["names"].values()) if s else "所选标的"
    card = dict(
        key="macro",
        title="事件与市场反应",
        columns=cols,
        rows=rows,
        summary=f"{unit} · 共 {len(events)} 个事件，按披露日期排列。",
        metrics=dict(post=n, events=records),
        partial=partial,
        note="首日涨跌按观察日收盘相对前收盘计算。"
        + (f"{n} 日累计从同一前收盘算起，含首日。" if n > 1 else ""),
    )
    context = dict(
        key="disclosures",
        title="事件背景与来源",
        columns=["序号", "披露日", "官方摘要或目录标题", "时点依据"],
        rows=details,
        summary="表内序号与上面的事件对应。",
        metrics=dict(count=len(events)),
        sources=sources,
        note="以公开披露时间确定观察起点。仅有日期时从下一交易日保守观察。",
    )
    if s:
        card["snapshot_id"] = meta["snapshot_id"]
    if p.get("assumption"):
        notes.insert(0, p["assumption"])
    notes.append(
        "资料选取有公开出处的代表性事件，并非穷尽。指数涨跌还受预期和同期消息影响，不能直接解释为单一事件的因果效应。"
    )
    cards = [card]
    if s and "chart" in p["steps"]:
        try:
            chart = finance_tools.run("chart", s)
            cards.append(dict(chart, key="chart"))
        except ValueError as exc:
            notes.append(str(exc))
    cards.append(context)
    return dict(meta=meta, headline=headline, paragraphs=paragraphs, cards=cards, risks=notes)
