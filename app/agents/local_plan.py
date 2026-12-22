"""Local, grammar-constrained semantic routing. No free-form model output is executed."""

import json
import re
from . import dialogue
from .lead_agent import normalize
from .skill_registry import MEMBERS, INTERVAL
from .planner import financial_inputs
from studio_api import INDEX_PATTERN, DATES_PATTERN

LABELS = {
    "收盘价": "prices",
    "最大回撤": "risk",
    "波动率": "risk",
    "相关性": "correlation",
    "同步性": "correlation",
    "涨跌幅": "prices",
    "最大跌幅": "extreme",
    "最大涨幅": "extreme",
    "最大成交量": "extreme",
    "放量": "extreme",
    "画图": "chart",
    "异动筛查": "radar",
    "市场基线": "baseline",
    "收益分化": "did",
    "双差": "did",
    "时间断点": "rdit",
    "安慰剂检验": "placebo",
    "预测涨跌": "forecast",
    "工具变量": "paper",
    "报告": "report",
    "事件复盘": "full",
    "沿用条件": "last",
    "自由对话": "chat",
    "财报": "missing",
    "估值": "missing",
    "个股": "missing",
    "不支持": "missing",
    "无法判断": "clarify",
}
FEW_SHOT = [
    ("哪个波动大，走势一致吗", "波动率、相关性"),
    ("盘点上证综指近一个月下跌最严重的那一天再复盘", "最大跌幅、事件复盘"),
    ("分析金融委会议后的量价差异和稳健性", "双差、安慰剂检验"),
    ("查股票业绩", "财报"),
    ("画图写成简报", "画图、报告"),
    ("改成十日", "沿用条件"),
    ("给我讲个笑话", "自由对话"),
    ("先预测再跑时间断点", "预测涨跌、时间断点"),
]


def infer(question, catalog):
    allowed = {s["name"] for s in catalog} | {
        "last",
        "clarify",
        "chat",
        "missing",
        "full",
    }
    labels = [k for k, v in LABELS.items() if v in allowed]
    grammar = 'root ::= "[" skill ("," skill){0,5} "]"\nskill ::= ' + " | ".join(
        json.dumps('"' + lab + '"', ensure_ascii=False) for lab in labels
    )
    sys = (
        "抽取金融分析请求中的任务列表，按原文顺序输出JSON数组。禁止分析、猜测、补充没有提到的任务。选项："
        + "、".join(labels)
        + "。"
    )
    messages = [{"role": "system", "content": sys}]
    for text, label in FEW_SHOT:
        messages.extend(
            [
                {"role": "user", "content": text},
                {
                    "role": "assistant",
                    "content": json.dumps(
                        label.split("、"), ensure_ascii=False, separators=(",", ":")
                    ),
                },
            ]
        )
    messages.append({"role": "user", "content": re.sub(r"<\|.*?\|>", "", question)})
    return json.loads(dialogue.labels(messages, grammar))


def decide(text, previous):
    keys = ["调整参数", "指定新任务", "缺少参数", "解读结论与因果", "重新开始"]
    grammar = "root ::= " + " | ".join(json.dumps(k, ensure_ascii=False) for k in keys)
    messages = [
        dict(
            role="system",
            content="判断最后一轮用户的意图。仅回答分类名称。调整参数=沿用原任务，只修改期限、指数、指标等。缺少参数=想换但没有说换成什么。指定新任务=要求使用另一种工具或查数据。解读结论与因果=询问词义、解释原因、讨论能否下结论、改写或质疑。重新开始=与前文无关。",
        ),
        dict(role="user", content="前次任务：比较风险。新消息：样本翻一倍，换成半年。"),
        dict(role="assistant", content="调整参数"),
        dict(role="user", content="前次任务：比较风险。新消息：这代表什么？"),
        dict(role="assistant", content="解读结论与因果"),
        dict(role="user", content="前次任务：预测。新消息：换一组指数。"),
        dict(role="assistant", content="缺少参数"),
        dict(role="user", content="前次任务：预测。新消息：算两组收益的相关性"),
        dict(role="assistant", content="指定新任务"),
        dict(role="user", content="前次任务：" + previous + "。新消息：" + text),
    ]
    return dialogue.labels(messages, grammar)


def interval_goal(text):
    """Resolve a conflict between a rolling window and an event-only proposal."""
    options = ["画走势对比图", "比较区间表现", "需要事件日期", "需要补充条件"]
    grammar = "root ::= " + " | ".join(
        json.dumps(k, ensure_ascii=False) for k in options
    )
    turns = [
        dict(
            role="system",
            content="用户提供了指数和一段时间，未指定事件日。选择最贴切的一项。想看曲线选画走势对比图，想知道期间收益或涨跌高低选比较区间表现，要求检验影响选需要事件日期，否则选需要补充条件。",
        )
    ]
    for q, label in [
        ("对照两组走势", options[0]),
        ("比较相对涨幅", options[1]),
        ("做安慰剂检验", options[2]),
        ("这两组研究一下", options[3]),
    ]:
        turns.extend(
            [dict(role="user", content=q), dict(role="assistant", content=label)]
        )
    turns.append(dict(role="user", content=text))
    return dialogue.labels(turns, grammar)


def plan(question, ctx, catalog):
    q = (ctx["pending"] + " " + question).strip()
    labels = infer(q, catalog)
    keys = {LABELS[lab] for lab in labels}
    t = normalize(q)

    def has(pattern):
        return bool(re.search(pattern, t, re.I))

    args = {}
    prior = ctx["steps"]
    selected = INDEX_PATTERN.findall(t)
    incomplete = bool(ctx["pending"])
    # Fail closed for out-of-universe instruments. A small model often maps these to a known index.
    missing = has(
        r"年报|季报|基本面|财报|市盈率|市净率|营收|估值|新闻|实时|分钟线|个股|北向资金|换手率|ROE|K线|分红|净利润"
    )
    other = has(
        r"黄金|纳斯达克|纳指|美股|个股|茅台|比特币|腾讯|宁德时代|中国平安|港股|恒生|国债|科创|上证50|深证|道琼斯|基金|股票|ETF"
    )
    gap = "日线只覆盖沪深300、创业板指、中证500和上证综指。没有实时、财报、估值或新闻库。计算财务比率可在「金融 Skill」填入数据。"
    if has(r"投资建议|买入|卖出|目标价|买哪|加仓|减仓|荐股"):
        return dict(
            status="unavailable", message="这里只做历史研究，不能提供交易决策。"
        )
    amounts = financial_inputs(question)
    direct_ratio = "profit" in amounts and bool(amounts.keys() & {"equity", "revenue"})
    if direct_ratio and not selected:
        return dict(status="execute", steps=["fundamentals"], args=amounts)
    if (missing or other) and not selected:
        return dict(status="unavailable", message=gap)
    if has(r"工具变量|量价传导|原表|原报告|小组研究|论文") and not missing:
        topic = (
            "iv" if has("工具变量|量价传导") else "check" if has("稳健") else "compare"
        )
        return dict(
            status="execute",
            steps=["paper"],
            args={
                "topic": topic,
                "wide": has("三次|三个|所有|全部")
                or topic == "iv"
                and not has("春节|九二四|金融委"),
            },
        )
    # No grounded task or financial object: give open-ended questions to dialogue.
    # Avoid running a fabricated task based solely on the small model's first guess.
    grounded = bool(
        selected
        or prior
        or incomplete
        or ctx["fromPanel"]
        or ctx["selected"]
        or DATES_PATTERN.search(t)
        or has(r"\d+个?[天日]")
        or has("九二四|金融委|春节|指数|大盘|日期|哪天|交易日")
        or any(s["title"] in t for s in catalog)
        or any(label in t for label in LABELS if LABELS[label] in MEMBERS | INTERVAL)
    )
    if not grounded:
        return {"status": "explain"}
    if (not selected and has("功能|你是谁|介绍你|怎么用|分工|你好")) or (
        "chat" in keys and not selected and not prior
    ):
        return {"status": "fallback"}
    if (
        ctx["free"]
        and not selected
        and not incomplete
        and not has(
            r"帮我算|计算|复盘|预测|检验|画图|回撤|波动率|相关系数|查行情|交易日|换成|改成"
        )
    ):
        return {"status": "fallback"}
    if has(
        r"去年|上个月|上周|国庆后|春节前|今年|同期|冬天"
    ) and not DATES_PATTERN.search(t):
        return dict(status="clarify", message="希望分析哪段日期？请补充起止年月日。")
    # Resolve short follow-ups with the active skill names; do not append raw prior prompts.
    change = ""
    if prior:
        previous = "、".join(d["title"] for d in catalog if d["name"] in prior)
        change = decide(re.sub(r"<\|.*?\|>", "", q), previous)
        if has("对照|基准指数") and not selected and has("改|换|更换|调整"):
            return dict(
                status="clarify",
                message="想把对照指数换成哪一个？请指定一个与比较指数不同的指数，例如上证综指。",
            )
        if (
            change == "解读结论与因果"
            and not selected
            and "chart" not in keys
            and not has("画图|画一|绘图|检验一下|重算")
            and not DATES_PATTERN.search(t)
            and not ("forecast" in prior and has("准不准|准确率|盲测"))
        ):
            return {"status": "explain"}
    requested = keys & (MEMBERS | INTERVAL | {"report", "paper", "full"})
    if ctx["pending"] and selected and has("风险|波动|回撤"):
        requested = {"risk"}
    if "paper" in requested:
        requested.discard("paper")
    # A follow-up can reuse the chosen day without repeating the analysis used to find it.
    explicit_method = has("双差|双重差分|DID|断点|RDiT|安慰剂|预测|异动筛查|市场基线")
    if (
        prior
        and not explicit_method
        and (
            "last" in keys
            or (
                change == "调整参数"
                and not has("只看.*(相关|波动|收益|回撤|双差|预测)")
            )
            or has(r"^(那|改|换|沿用|还是|同样|再用|仅把|把区间)")
            and not has(r"画|算|筛|查|检验|复盘|预测|回撤|波动|相关")
        )
    ):
        requested = set(prior)
        args = {**ctx["args"]}
        if has(r"近|改成|换成|拉到"):
            args.pop("start", None)
        if not (ctx["selected"] and "extreme" in prior):
            args.pop("event", None)
        if (
            "extreme" in prior
            and set(prior) & MEMBERS
            and not has("交易日数|最近|重新筛|近一")
        ):
            requested.discard("extreme")
            args = {
                k: v for k, v in args.items() if k not in {"metric", "days", "start"}
            }
    # Numeric and instrument constraints are grounded by code, including unsupported windows.
    if prior and has("窗口") and "did" in prior and not has("带宽"):
        requested = set(prior) - {"extreme"}
    if has("完整复盘|综合复盘|全面复盘|全流程"):
        requested = {"full"} | (requested & {"chart", "report"})
    if has("风险|波动|扛跌|抗跌|回撤") and not has("波动最大的一天"):
        requested.add("risk")
    if has("相关系数|相关性|联动|同步|同涨同跌"):
        requested.add("correlation")
    if has("画|绘|走势对比图|走势图|趋势图"):
        requested.add("chart")
    if explicit_method and not has("复盘|完整|全部|沿用|追加"):
        requested -= MEMBERS | {"full"}
        if has("异动筛查"):
            requested.add("radar")
        if has("市场基线"):
            requested.add("baseline")
    if has("双差|双重差分|DID|收益分化"):
        requested.add("did")
    if has("断点|RDiT"):
        requested.add("rdit")
    if has("稳健|安慰剂|伪事件"):
        requested.add("placebo")
    if has("预测|次日涨跌|准确率") or ("forecast" in prior and has("准不准|盲测")):
        requested.add("forecast")
        if has("准不准|准确率|盲测"):
            args["focus"] = "accuracy"
            if "forecast" in prior and not explicit_method:
                requested = {"forecast"}
    metric = next(
        (
            v
            for pat, v in (
                ("涨幅最大|最大涨幅|涨得最多", "up"),
                ("跌幅最大|最大跌幅|跌得最多", "down"),
                ("放量最大|放量最|放量倍数最", "multiple"),
                ("成交量最|最大成交量", "volume"),
                ("绝对涨跌|波动最大的一天", "abs"),
            )
            if has(pat)
        ),
        None,
    )
    # The sorting criterion is separate from the outcome of the subsequent study.
    if metric or "extreme" in requested and has("哪天|哪一天|最|极值"):
        if not explicit_method and not has("事件|复盘|分析|稳健|检验|异动|断点|基线"):
            requested -= MEMBERS | {"full"}
        requested.add("extreme")
        args["metric"] = metric or next(
            (
                m
                for tag, m in [
                    ("最大跌幅", "down"),
                    ("最大涨幅", "up"),
                    ("最大成交量", "volume"),
                    ("放量", "multiple"),
                ]
                if tag in labels
            ),
            "down",
        )
        if has("复盘|并分析|事件研究") and not requested & {"did", "rdit", "placebo"}:
            requested.add("full")
    elif not ("extreme" in prior and set(prior) == requested):
        requested.discard("extreme")
    if (
        "prices" in requested
        and len(requested - {"report"}) > 1
        and not has("收盘价|累计|区间涨跌")
    ):
        requested.discard("prices")
    if requested & {"risk", "correlation", "chart"} and not has(
        "事件|九二四|金融委|春节|断点|双差|安慰剂|异动|双重差分|极值|预测"
    ):
        requested -= MEMBERS | {"full"}
    if not requested - {"report"} and requested != {"report"}:
        if prior and (has("改|换|沿用|同样") or selected):
            requested = set(prior)
        elif missing or other or "missing" in keys:
            return dict(status="unavailable", message=gap)
        elif not incomplete:
            return {"status": "fallback"}
    # Recheck ambiguous event proposals against the actual number of dates and series.
    dates = len(DATES_PATTERN.findall(t))
    if (
        ((len(set(selected)) >= 2 and not dates and not prior) or (selected and dates == 2))
        and not explicit_method
        and not ctx["selected"]
        and not has("九二四|金融委|春节|当天|当日|首日|复盘")
        and requested & (MEMBERS | {"full"})
        and not requested & (INTERVAL - {"prices"})
    ):
        choice = interval_goal(re.sub(r"<\|.*?\|>", "", q))
        if choice == "画走势对比图":
            requested = {"chart"}
        elif choice == "比较区间表现":
            requested = {"prices"}
        elif choice == "需要补充条件":
            return dict(
                status="clarify",
                message="想看区间涨跌、画走势图，还是分析某个事件的影响？",
            )

    if (
        requested & INTERVAL
        and not selected
        and not prior
        and not ctx["selected"]
        and not ctx["fromPanel"]
        and not has("四个|全部指数|大盘")
    ):
        return dict(
            status="clarify",
            message="想分析哪个指数？可选沪深300、创业板指、中证500、上证综指。",
        )
    if (
        requested & (MEMBERS | {"full"})
        and not prior
        and not ctx["selected"]
        and not has("九二四|金融委|春节|最新|复市|当天|当日|这天|首日|今天|当前")
        and not (
            "forecast" in requested and selected and has("下一交易日|明天|下一个交易日")
        )
        and not DATES_PATTERN.search(t)
        and "extreme" not in requested
    ):
        return dict(
            status="clarify", message="希望把哪一天作为事件日？请给出交易日期或案例名。"
        )
    if has("四个指数|全部指数") and not selected:
        args["codes"] = ["000300", "399006", "000905", "000001"]
    if (
        "forecast" in requested
        and not prior
        and not DATES_PATTERN.search(t)
        and not has("九二四|金融委|春节|复市")
    ):
        from studio_api import calendar

        args["event"] = calendar()[-1]
    if direct_ratio and requested & INTERVAL:
        requested &= INTERVAL
        requested.add("fundamentals")
        args.update(amounts)
        return dict(status="execute", steps=sorted(requested), args=args)
    if missing or other:
        requested &= INTERVAL
        if not requested:
            return dict(status="unavailable", message=gap)
    return dict(
        status="partial" if missing or other else "execute",
        steps=sorted(requested),
        args=args,
        message=gap if missing or other else "",
    )
