"""A single bounded research loop shared by the UI and API."""

from bisect import bisect_right
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
import csv
import hmac
import io
import json
import re
import secrets

import pandas as pd

from studio_api import CODES, DEFAULT, calendar
from . import causal_tools, engines, finance_tools, market_data, market_lab, macro
from . import planner, skill_engine, skill_registry, taskplan, team_research
from .reporting import Workflow, finalize
from .limits import validate as validate_limits

TITLES = dict(
    prices="收盘与收益",
    chart="累计收益图",
    risk="区间风险",
    correlation="收益相关性",
    extreme="极值筛选",
    event_study="市场模型与异常收益",
    event_windows="多事件窗口表现",
    portfolio="投资组合与风险贡献",
    rolling="滚动年化波动率",
    factor_regression="市场模型与基准风险",
    scan="交易异动扫描",
    macro="宏观事件检索与行情对照",
    disclosures="核对披露时间与来源",
    did="双重差分",
    radar="事件日雷达",
    rdit="时间断点",
    placebo="安慰剂检验",
    baseline="事件窗口表现",
    forecast="收盘预测检验",
    rd="阈值断点回归",
    iv="工具变量",
    paper="原表复核",
    fundamentals="财务比率",
    valuation="历史估值与换手率",
    statements="已披露的盈利指标",
)
MEASURES = dict(
    coef="估计值",
    se="标准误",
    ci_lo="95% 下限",
    ci_hi="95% 上限",
    p="p 值",
    pretrend_p="事前趋势检验 p 值",
    treated_pre="第一组事前",
    treated_post="第一组事后",
    control_pre="第二组事前",
    control_post="第二组事后",
    close="收盘",
    return_pct="当日涨跌（%）",
    volume_multiple="成交量倍数",
    price_rank="涨跌幅排名",
    volume_rank="成交量排名",
    up_probability="次日上涨概率",
    base_probability="基准概率",
    brier="Brier 分数",
    accuracy="历史方向准确率",
    base_accuracy="基准准确率",
    return_5d_lo_pct="5 日下界（%）",
    return_5d_hi_pct="5 日上界（%）",
    treated_return_pct="第一组累计收益（%）",
    control_return_pct="第二组累计收益（%）",
    treated_ann_vol_pct="第一组年化波动（%）",
    control_ann_vol_pct="第二组年化波动（%）",
    treated_drawdown_pct="第一组回撤（%）",
    control_drawdown_pct="第二组回撤（%）",
)
ASSUMPTIONS = dict(
    did=[
        "若无干预，两组本应保持平行趋势。",
        "需排查同期差异冲击、样本构成变化和提前反应。",
    ],
    rd=["资格线附近的潜在结果连续。", "核对处理规则，排除精确操纵和其他同步门槛。"],
    iv=["工具与内生变量相关。", "需另行论证独立性和排除限制，第一阶段无法验证这两项。"],
    rdit=["若无事件，结果在时间分界处应连续。需排查同期消息和序列相关。"],
)
_SECRET = secrets.token_bytes(32)
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _sign(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return hmac.new(_SECRET, raw, sha256).hexdigest()


def _history(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("signature"), str):
        return {}
    payload = {k: v for k, v in raw.items() if k != "signature"}
    if not re.fullmatch("[a-f0-9]{64}", raw["signature"]) or not hmac.compare_digest(
        _sign(payload), raw["signature"]
    ):
        return {}
    return payload


def _complete_question(q, prev):
    """Only attach an answer consisting of the missing fields, never a whole new question."""
    missing = prev.get("missing")
    if not missing or len(q) > 100:
        return q
    plain = taskplan.di.normalized(q)
    if missing == "symbols":
        plain = taskplan.SYMBOL.sub("", plain)
    elif missing == "date":
        plain = taskplan.di.DAY.sub("", plain)
        for name in taskplan.EVENTS:
            plain = plain.replace(name, "")
    if re.sub(
        r"比如说|比如|例如|选择|选用|就是|事件日|日期|对比|对照|是|和|与|用|及|、|,|比|为|选|吧|看|就",
        "",
        plain,
    ):
        return q
    combined = prev["request"] + "，" + q
    return combined if len(combined) <= 1200 else q


def _legacy_context(q, body):
    """Recover a narrow, non-executable date/topic when the old client lost a clarification."""
    prior = body.get("previousQuestion")
    current = taskplan.di.normalized(q)
    if not isinstance(prior, str) or not 1 <= len(prior) <= 400 or len(q) > 60:
        return {}
    if not taskplan.SYMBOL.search(current) or re.sub(
        r"比如说|比如|例如|比方说|我指的是|我是说|有何表现|表现如何|以|就|改成|换成|那|请|看|用|为例|的|呢|吧|是|和|与|、|,|指数|为准",
        "",
        taskplan.SYMBOL.sub("", current),
    ):
        return {}
    old = taskplan.di.normalized(prior)
    if not macro.requested(old):
        return {}
    try:
        plan = macro.make_plan(old, {}, [], {})
        return taskplan.clean_memory(plan)
    except ValueError:
        return {}


def _frame(text):
    if text in ("", None):
        return None
    if not isinstance(text, str) or len(text.encode()) > 3 * 1024**2 or "\x00" in text:
        raise ValueError("请上传不超过 3 MB 的 UTF-8 CSV。")
    try:
        reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        header = [s.strip() for s in next(reader)]
        if (
            not 1 <= len(header) <= 80
            or any(not k or len(k) > 100 for k in header)
            or len(set(header)) != len(header)
        ):
            raise ValueError("请检查 CSV 列名。最多 80 列，列名不可为空或重复。")
        rows = []
        for i, row in enumerate(reader, 2):
            if not row:
                continue
            if len(row) != len(header) or i > 60001:
                raise ValueError(f"请检查 CSV 第 {i} 行的列数。最多允许 6 万条记录。")
            rows.append(row)
    except (StopIteration, csv.Error):
        raise ValueError("无法读取 CSV，请检查首行标题、逗号和引号。") from None
    if not rows:
        raise ValueError("上传的 CSV 缺少数据。")
    return pd.DataFrame(rows, columns=header).replace(r"^\s*$", float("nan"), regex=True)


def _manual(raw):
    a = raw.get("args")
    steps = raw.get("steps")
    if (
        not isinstance(a, dict)
        or not isinstance(steps, list)
        or not steps
        or not all(isinstance(k, str) and k in taskplan.MARKET for k in steps)
    ):
        raise ValueError("请提供区间分析工具和参数。")
    p = taskplan.clean_memory(a)
    if not p.get("codes") or not set(a) <= set(p):
        raise ValueError("请检查代码、区间和工具参数。")
    if "event_study" in steps and (not p.get("event") or len(steps) != 1):
        raise ValueError("市场模型需要单独指定事件日。")
    for key, options in taskplan.QUANT.items():
        if key not in steps and set(options).intersection(a):
            raise ValueError(f"参数与所选工具不符，请确认是否需要{TITLES[key]}。")
    return dict(p, kind="market", steps=list(dict.fromkeys(steps)), bans=[])


def _step(r, title, detail, state="done"):
    r["plan"].append(dict(title=title, detail=detail, state=state))


def _design(r, method, reason, claim="描述性结果", assumptions=()):
    r["design"] = dict(method=method, reason=reason, claim=claim, assumptions=list(assumptions))
    _step(r, method, reason)


def _add(r, k, card):
    card.setdefault("metrics", {})
    card["key"] = k
    r["cards"].append(card)
    _step(r, card["title"], card["summary"][:180])
    if card.get("partial"):
        r["status"] = "partial"
    r["risks"].extend(card.get("risks", []))
    if not r["headline"]:
        r["headline"] = card["summary"]
    elif card["summary"] != r["headline"] and card["summary"] not in r["paragraphs"]:
        r["paragraphs"].append(card["summary"])


def _missing(r, k, msg):
    r["status"] = "partial" if r["cards"] else "unavailable"
    r["pending"].append(k)
    _step(r, TITLES[k], msg, "pending")
    r["risks"].append(TITLES[k] + "暂未完成。" + msg)


def _source(r, meta):
    r["meta"] = meta
    desc = meta.get("source", "")
    if meta.get("start"):
        desc += f" · {meta['start']} 至 {meta['end']}"
    if meta.get("count"):
        desc += (
            f" · {meta['count']} 条共同交易日记录" if meta.get("codes") else f" · {meta['count']} 条记录"
        )
    _step(r, "数据来源与样本核对", desc)
    for k in ("warnings", "gaps"):
        r["risks"].extend(meta.get(k, []))
    if meta.get("partial"):
        r["status"] = "partial"


def _upload(r, p, frame, options):
    key = p["steps"][0]
    if not isinstance(options, dict):
        raise ValueError("请检查 CSV 的研究设置。")
    if key == "rd":
        options = dict(options)
        for field, label in (
            ("cutoff", "门槛|阈值|资格线|分数线|cutoff"),
            ("bandwidth", "带宽|bandwidth"),
        ):
            match = re.search(
                r"(?:" + label + r")\s*(?:=|为|是|取|设为|改为|改成|[:：])?\s*(-?\d+(?:\.\d+)?)",
                r["question"],
                re.I,
            )
            if match:
                if field in options and options[field] != float(match[1]):
                    raise ValueError("问题和附件设置的参数不一致，请核对阈值与带宽。")
                options[field] = float(match[1])
    reason = {
        "rd": "以评分和资格线检查阈值两侧的局部差异。",
        "iv": "检查外部工具对内生变量的第一阶段，再决定是否估计结构效应。",
        "did": "核对处理组与对照组在干预前后的四个单元，再计算变化之差。",
    }[key]
    _design(r, TITLES[key], reason, "待核对", ASSUMPTIONS[key])
    card = causal_tools.analyze(key, frame, options)
    r["design"]["claim"] = {
        "descriptive": "描述性差异",
        "conditional": "依赖识别假设",
        "insufficient": "证据不足",
    }[card["claim"]]
    _add(r, key, card)
    r["paragraphs"].append(card["note"])


def _paper(r, p):
    mechanism = p["kind"] == "mechanism"
    paper = p.get("topic", "iv")
    if p.get("codes") and not set(p["codes"]) <= {"399006", "000300"}:
        raise ValueError("原表仅含创业板指相对沪深300的研究，不适用于其他标的。")
    if p.get("end") or re.search("只看当天|只看事件日|当日收盘|站在.{0,12}收盘", r["question"]):
        raise ValueError("原表含事后数据，无法按指定截止日截断。请取消截止条件，或使用可截断的事件复盘。")
    if mechanism:
        r["headline"] = "现有证据无法确认放量导致了上涨。"
        r["paragraphs"].append("成交量与收益可能同时受到政策消息影响，也可能存在反向因果。")
        r["status"] = "partial"
    _design(
        r,
        "工具变量识别检查" if paper == "iv" else "研究原表复核",
        "量价关系存在内生性，需要核实工具强度和作用渠道。"
        if paper == "iv"
        else "按案例和指标核对既有研究记录。",
        "证据不足" if paper == "iv" else "历史结果",
        ASSUMPTIONS["iv"] if paper == "iv" else [],
    )
    if not p["steps"]:
        r["risks"].append("缺少可验证的外部工具。请提供具有制度依据的工具、成交量和收益样本。")
        return
    args = dict(DEFAULT, event=p.get("event") or DEFAULT["event"])
    card = skill_registry.paper(args, dict(topic=paper, wide=p.get("wide", False)))
    if paper == "iv":
        metrics = {
            day: team_research.case(day, "volume")["baseline"]["metrics"]
            for day in card["reference"]["days"]
        }
        card["metrics"] = metrics if len(metrics) > 1 else next(iter(metrics.values()))
    _source(
        r,
        dict(
            source="、".join(card["sources"]),
            basis="原研究表，创业板指相对沪深300，含事后窗口",
        ),
    )
    _add(r, "paper", card)
    r["paragraphs"].extend(row[0] for row in card["rows"])
    r["risks"].append(card["note"])


def _scan(r, p, source):
    codes = p.get("codes") or list(market_data.LOCAL)
    p["codes"] = codes
    # Pull a 140-session warm-up, then slice before computing any ranks.
    first = p.get("start")
    count = p.get("days", 20)
    start = (date.fromisoformat(first) - timedelta(days=290)).isoformat() if first else None
    s = market_data.get_market(
        codes, days=min(4000, count + 140), start=start, end=p.get("end"), **source
    )
    if s["meta"]["invalid_returns"]:
        raise ValueError("存在未对齐的交易日，无法可靠计算连续的量比和涨跌幅排名。请先补齐日线。")
    dates = [d for d in s["dates"] if d >= first] if first else s["dates"][-count:]
    if not dates:
        raise ValueError("所选日期内没有可供扫描的交易记录。")
    m = dict(
        s["meta"],
        start=dates[0],
        count=len(dates),
        requested_start=first,
        requested_days=None if first else count,
        warmup_start=s["dates"][0],
        base_date=None,
    )
    sdays = list(s["prices"].index)
    m["return_count"] = sum(d not in m["invalid_returns"] and d != sdays[0] for d in dates)
    _source(r, m)
    _design(
        r,
        "滚动异动扫描",
        "逐日使用截至当日的价格和成交量，取近 121 日排名前 6 的信号。",
    )
    series, events, rows = [], {}, []
    for code in codes:
        raw = [
            dict(date=d, close=s["prices"].at[d, code], volume=s["volumes"].at[d, code]) for d in sdays
        ]
        a = market_lab.screen(raw, dates[0], dates[-1])
        eligible = a["eligible"]
        if eligible < len(dates):
            r["status"] = "partial"
            r["risks"].append(f"{s['names'][code]} 仅 {eligible} 日满足回看要求，需补充更早的量价历史。")
        series.append(dict(code=code, total=a["total"], eligible=eligible, count=len(a["hits"])))
        for v in a["hits"]:
            events.setdefault(v["date"], []).append(code)
            rows.append(
                [
                    v["date"],
                    s["names"][code],
                    f"{v['ret']:+.2f}%",
                    f"{v['volume_ratio']:.2f}",
                    v["reason"],
                ]
            )
    if not any(v["eligible"] for v in series):
        raise ValueError("历史量价记录不足，无法计算排名。请至少补齐筛选期前 140 个交易日。")
    r["desk"] = dict(codes=codes, series=series, events=sorted(events))
    _add(
        r,
        "scan",
        dict(
            title="异常交易日",
            columns=["日期", "标的", "涨跌", "量比", "触发条件"],
            rows=sorted(rows),
            summary=f"在 {len(codes)} 个标的、{len(dates)} 个交易日中，发现 {len(events)} 个异动日，共 {len(rows)} 条信号。",
            metrics=r["desk"],
            note=a["method"],
        ),
    )
    r["paragraphs"].extend(
        f"{s['names'][v['code']]} 在 {v['eligible']} 个可评估日中触发 {v['count']} 次。" for v in series
    )
    r["risks"].append("行情异常仅用于筛查，未核实对应新闻或因果关系。")
    if re.search("新闻|什么事|发生了什么|大事|公告|原因", r["question"]):
        r["status"] = "partial"
        r["risks"].append("尚未匹配新闻或公告，可在经典工作台的事件研究中进一步核对。")


def _event_card(k, v):
    e = v["evidence"]
    metrics = e["metrics"]
    rows = [
        [MEASURES[field], f"{value:.6g}"]
        for field, value in metrics.items()
        if field in MEASURES and type(value) in (float, int)
    ]
    if not rows:
        rows = [["结果", v.get("summary", e["conclusion"])]]
    scope = "、".join(CODES.get(code, code) for code in e["universe"])
    note = f"{scope} · 截至 {e['as_of']}。"
    if k in ("did", "rdit", "placebo"):
        note += (
            "估计单位为"
            + ("对数成交量点" if e["params"].get("outcome") == "volume" else "对数收益率点")
            + "。"
        )
    return dict(
        **e,
        title=TITLES[k],
        summary=e["conclusion"],
        columns=["指标", "结果"],
        rows=rows,
        note=note + " ".join(e.get("risk", [])),
    )


def _event(r, p, source):
    day = p.get("event") or calendar()[-1]
    steps = p["steps"]
    codes = p["codes"]
    from . import event_adapter

    if event_adapter.needs_data(p, source):
        workflow = r.get("_workflow")
        row = (
            workflow.begin("market", "构造事件样本", "核对日线、共同交易日和事件窗口。", p)
            if workflow
            else None
        )
        result = event_adapter.run(p, source)
        _source(r, result["meta"])
        if workflow:
            workflow.finish(row, r["plan"][-1]["detail"])
        r["design"] = result["design"]
        if not r.get("headline"):
            r["headline"] = result["headline"]
        r["paragraphs"].extend(result.get("paragraphs", []))
        r["risks"].extend(result["risks"])
        r["pending"].extend(result.get("pending", []))
        r["plan"].extend(step for step in result["plan"] if step["state"] == "pending")
        if result["status"] != "complete":
            r["status"] = "partial"
        for card in result["cards"]:
            key = card["key"]
            if workflow:
                row = workflow.begin(key, TITLES[key], "根据本次事件样本重算并核对统计量。", p)
                workflow.finish(row, card["summary"])
            _add(r, key, card)
        return
    if source["frame"] is not None or source["provider"] not in ("auto", "local"):
        raise ValueError("指数事件复盘使用内置日线。请取消上传、选择本地数据，或上传分组表直接估计 DID。")
    if day not in calendar():
        raise ValueError(
            f"{day} 不在本地交易日中。请核对休市日期及样本范围 {calendar()[0]} 至 {calendar()[-1]}。"
        )
    if not set(codes) <= set(CODES) or len(codes) > 2:
        raise ValueError("这项分析需要内置指数样本。个股可指定事件日做双差、时间断点或安慰剂检验。")
    if not steps:
        raise ValueError("所选步骤均已排除，请指定希望保留的分析。")
    only_prediction = steps == ["forecast"]
    if only_prediction and len(codes) != 1:
        raise ValueError("收盘预测需要指定一个指数。")
    single = len(codes) == 1 and set(steps) <= {"rdit", "radar", "forecast"}
    if len(codes) < 2 and not single:
        if len(codes) == 1 or day not in taskplan.EVENTS.values():
            raise ValueError("请给出两个指数，按研究对象、比较基准的顺序列出。")
        codes = ["399006", "000300"]
        r["risks"].append("未指定比较对象，按内置案例采用创业板指相对沪深300。")
    control = codes[-1]
    treated = codes[0] if not single else ("000300" if control != "000300" else "399006")
    p.update(codes=codes, event=day)
    days = calendar()
    i = days.index(day)
    post = p.get("post", 5)
    width = p.get("bandwidth", 15)
    stage = p.get("stage", width - 1)
    if p.get("end"):
        stage = min(stage, bisect_right(days, p["end"]) - 1 - i)
    if not 0 <= stage <= 19:
        raise ValueError("事件研究的观察日须介于事件日起第 1 至第 20 个交易日。")
    if not set(steps) & {"baseline", "rdit", "chart"}:
        farthest = max(p.get("posts") or [post])
        stage = min(stage, farthest - 1 if "did" in steps else 0)
    args = dict(
        event=day,
        control=control,
        treated=treated,
        post=post,
        bandwidth=width,
        stage=stage,
        outcome=p.get("outcome", "volume"),
        posts=p.get("posts") or [post],
    )
    if p.get("intent"):
        args["intent"] = p["intent"]
    boundary = days[min(i + stage, len(days) - 1)]
    start = days[max(i - 20, 0)] if not only_prediction else day
    if p["kind"] == "market":
        _step(r, "复盘筛选日", f"复盘 {day}，观察上限为 {boundary}。")
    else:
        _source(
            r,
            dict(
                source="内置行情 · data/index_daily.csv",
                codes=codes,
                start=start,
                end=boundary,
                event=day,
                as_of=boundary,
                count=days.index(boundary) - days.index(start) + 1,
                basis="日线收盘预测检验"
                if only_prediction
                else (CODES[control] if single else f"{CODES[treated]} 相对 {CODES[control]}")
                + " · "
                + ("对数成交量点" if args["outcome"] == "volume" else "对数收益率点"),
            ),
        )
    if p["kind"] != "causal":
        reason = (
            "仅使用预测当时已收盘的数据，核对历史表现。"
            if only_prediction
            else (
                f"以 {day} 为第一个事后交易日。"
                + ("" if single else f"比较{CODES[treated]}与{CODES[control]}。")
                + ("双差比较事前 20 日与事后 " + str(post) + " 日的均值变化。" if "did" in steps else "")
                + (
                    (
                        f"时间断点检查组差（{CODES[treated]}减{CODES[control]}）在分界处的跳跃，不等同于评分阈值设计。"
                        if p.get("intent") == "gap"
                        else f"时间断点检查{CODES[control]}在分界处的跳跃，不等同于评分阈值设计。"
                    )
                    if "rdit" in steps
                    else ""
                )
            )
        )
        _design(
            r,
            "、".join(TITLES[k] for k in steps),
            reason,
            "历史模型估计" if only_prediction else "描述性结果",
            [a for key in ("did", "rdit") if key in steps for a in ASSUMPTIONS[key]],
        )
    calculation = [k for k in steps if k in taskplan.MEMBERS]
    workflow = r.get("_workflow")
    if calculation:
        stream = skill_engine.stream(
            dict(
                question=r["question"],
                params=DEFAULT,
                skills=dict(mode="manual", steps=calculation, args=args),
            ),
            {},
        )
        completed, running = [], {}
        for v in stream:
            if v["type"] == "message":
                raise ValueError(v["answer"])
            if workflow and v["type"] == "step":
                key = v["key"]
                if v["state"] == "start":
                    running[key] = workflow.begin(
                        key,
                        TITLES.get(key, "事件研究"),
                        "按事件观察截止日检查可用数据。",
                        dict(args, codes=codes, end=boundary),
                    )
                elif key in running and v["state"] in ("done", "pending"):
                    ok = v["state"] == "done" and v["evidence"]["as_of"] <= boundary
                    workflow.finish(
                        running.pop(key),
                        v["summary"] if ok else "观察条件不足，未保留本项结果。",
                        "done" if ok else "failed",
                    )
            if v["type"] == "step" and v["state"] == "done":
                if v["evidence"]["as_of"] > boundary:
                    raise ValueError("工具越过观察截止日，已停止展示。")
                card = _event_card(v["key"], v)
                if p.get("intent") == "gap" and v["key"] == "rdit":
                    card["title"] = "组差断点"
                completed.append((v["key"], card))
            if v["type"] == "step" and v["state"] == "pending":
                _missing(r, v["key"], v["summary"])
            if v["type"] == "answer":
                if r["headline"]:
                    r["paragraphs"].append(v["headline"])
                else:
                    r["headline"] = v["headline"]
                r["paragraphs"].extend(v["paragraphs"])
                r["risks"].extend(v["risks"])
                if v.get("status") == "partial" or r["pending"]:
                    r["status"] = "partial"
        for k, card in sorted(
            completed,
            key=lambda entry: steps.index(entry[0]) if entry[0] in steps else 99,
        ):
            _add(r, k, card)
        if "did" in steps:
            r["risks"].append(
                "两个指数可能同时受冲击，双差不足以识别政策净因果效应。事前检验也无法证明平行趋势。"
            )
    if "chart" in steps:
        if workflow:
            row = workflow.begin(
                "chart",
                TITLES["chart"],
                "绘制事件观察区间的累计收益。",
                dict(codes=codes, start=start, end=boundary),
            )
        s = market_data.get_market(codes, start=start, end=boundary, provider="local")
        chart = finance_tools.run("chart", s)
        _add(r, "chart", chart)
        if workflow:
            workflow.finish(row, chart["summary"])
    r["suggestions"] = (
        ["继续到第5个交易日", "继续到第15个交易日"]
        if r["pending"]
        else ["对调比较顺序再做双差", "换成收益率做双差", "再做安慰剂检验"]
        if not single
        else []
    )


def _market(r, p, source):
    if not p["codes"]:
        raise ValueError("请提供要分析的证券简称或代码。")
    params = {k: p[k] for k in ("days", "start", "end", "post") if p.get(k) is not None}
    car = "event_study" in p["steps"]
    if car:
        params["event"] = p.get("event")
    elif p.get("event") and not p.get("start") and not p.get("end"):
        # A single-day market question must not silently fall back to the latest session.
        params["end"] = p["event"]
    base_first = "首日收盘" in r.get("question", "")
    workflow = r["_workflow"]
    requested = dict(
        params,
        codes=p["codes"],
        provider="upload" if source["frame"] is not None else source["provider"],
    )
    if requested.get("start") or car:
        requested.pop("days", None)
    row = workflow.begin("market", "获取并清洗行情", "按共同交易日对齐收盘价和成交量。", requested)
    s = market_data.get_market(p["codes"], **params, **source)
    meta = s["meta"]
    workflow.finish(row, f"{meta['start']} 至 {meta['end']}，共 {meta['count']} 个共同交易日。")
    _source(r, s["meta"])
    if car:
        _design(
            r,
            "市场模型事件研究",
            "以 T−120 至 T−21 的 100 日收益估计正常关系，隔开 20 个交易日，再累计事件窗口内的异常收益。",
        )
        r["risks"].append("异常收益依赖基准和估计窗口，不能直接归因于事件。")
    else:
        _design(
            r,
            "、".join(TITLES[k] for k in p["steps"]),
            "按共同交易日对齐同一批日线，不跨缺失日期填充收益。",
        )
        if "correlation" in p["steps"]:
            r["risks"].append("同期收益相关性描述联动，不能确认谁驱动谁。")
    for key in p["steps"]:
        row = workflow.begin(
            key,
            TITLES[key],
            "核对样本并计算所选指标。",
            dict(p, start=meta["start"], end=meta["end"], days=meta["count"]),
        )
        try:
            if key in taskplan.QUANT or key == "event_windows":
                from . import quant_research

                options = {
                    name: p[name]
                    for name in taskplan.QUANT.get(key, ("events", "horizons", "before"))
                    if name in p
                }
                if key == "event_windows":
                    _design(
                        r,
                        "多事件窗口对照",
                        "按用户指定日期起算，休市顺延至下一个共同交易日。各窗口含首个交易日，以此前一个有效收盘价为基准。",
                    )
                    r["risks"].append(
                        "U 编号代表用户指定的观察日，未核验当日新闻或具体披露时间。窗口收益仅描述市场表现。"
                    )
                card = quant_research.run(key, s, **options)
            else:
                card = finance_tools.run(
                    key,
                    s,
                    event=p.get("event"),
                    post=p.get("post", 5),
                    metric=p.get("metric", "down"),
                    base_first=base_first,
                )
            _add(r, key, card)
            workflow.finish(row, card["summary"])
        except ValueError as exc:
            workflow.finish(row, str(exc), "failed")
            _missing(r, key, str(exc))
    if p.get("inspect") and r["cards"]:
        day = r["cards"][0]["event"]
        code = p["codes"][0]
        compare = "000300" if code != "000300" else "399006"
        if "did" not in p["bans"] and s["meta"]["provider"] == "local":
            r["risks"].append(
                "极值日为事后筛选，补充复盘仅供探索。比较基准默认采用" + CODES[compare] + "。"
            )
            try:
                _event(
                    r,
                    dict(
                        p,
                        codes=[code, compare],
                        event=day,
                        end=s["meta"]["end"],
                        steps=["did"] + ([] if "placebo" in p["bans"] else ["placebo"]),
                    ),
                    source,
                )
            except ValueError as exc:
                _missing(r, "did", str(exc))
        else:
            r["status"] = "partial"
            r["risks"].append("本轮仅筛选极值日。补充双差需要启用该方法并使用本地指数数据。")
    if r["cards"] and r["pending"]:
        r["status"] = "partial"
    if not r["cards"] and r["pending"]:
        r["headline"] = r["risks"][-1]
    if "risk" in p["steps"]:
        _interpret_risk(r, s)
    if not car and not p.get("start"):
        r["suggestions"] = ["改成90个交易日", "再加上走势图"]


def _interpret_risk(r, s):
    cards = {c["key"]: c for c in r["cards"]}
    if "risk" not in cards:
        return
    risk = cards["risk"]["metrics"]
    # Replace a repeated chart caption with an actual comparison in the headline.
    for k in ("prices", "chart"):
        if k in cards and cards[k]["summary"] in r["paragraphs"]:
            r["paragraphs"].remove(cards[k]["summary"])
    if len(risk) == 2 and all(x["ann_vol"] is not None for x in risk.values()):
        high, low = sorted(risk, key=lambda c: risk[c]["ann_vol"], reverse=True)
        delta = (risk[high]["ann_vol"] - risk[low]["ann_vol"]) * 100
        if delta >= 0.01:
            m = s["meta"]
            r["headline"] = (
                f"截至 {m['end']} 的 {m['count']} 个共同交易日里，{s['names'][high]}的年化波动率"
                f"比{s['names'][low]}高 {delta:.2f} 个百分点。"
            )
            r["paragraphs"].insert(0, cards["risk"]["summary"])
    if "年化收益" in r["question"] and all(x.get("ann_return") is not None for x in risk.values()):
        r["headline"] = (
            "，".join(
                f"{s['names'][code]}的区间年化收益率为 {v['ann_return']:.2%}" for code, v in risk.items()
            )
            + "。"
        )
    if re.search(r"VaR|在险价值", r["question"], re.I) and any(
        x.get("var95") is None for x in risk.values()
    ):
        r["status"] = "partial"
        r["risks"].append("有效日收益不足 20 条，未报告所请求的 VaR。")


def _execute(r, p, source, options, previous):
    kind = p["kind"]
    if kind == "repeat":
        r.update(
            status="explain",
            headline=previous["headline"],
            paragraphs=previous["summary"],
            risks=r["risks"] + previous["limits"],
            design=previous["design"],
        )
    elif "text" in p:
        r.update(status="explain" if kind == "help" else kind, headline=p["text"])
        r["suggestions"] = taskplan.EXAMPLES
    elif kind == "market":
        if (
            p.get("codes") == [macro.PROXY]
            and macro.BROAD.search(r["question"])
            and not taskplan.SYMBOL.search(r["question"])
        ):
            _step(r, "市场口径", "本轮用上证综指代表大盘，可指定其他指数。")
            r["risks"].append("大盘按上证综指计算，仅反映沪市样本。")
        _market(r, p, source)
    elif kind == "macro":
        label = p.get("topic") or "代表性宏观事件"
        _step(
            r,
            "核对研究范围",
            f"{p['start']} 至 {p['end']} · {label}。"
            + ("未指定指数，用上证综指代表大盘。" if p["proxy"] else "沿用或采用指定的研究标的。"),
        )
        research = macro.study(p, source)
        _source(r, research["meta"])
        _design(
            r,
            "公告时间与交易日对照",
            ("大盘默认以上证综指衡量。" if p["proxy"] else "")
            + "先按公开资料确定事件，再对齐可交易日。收盘后披露和休市期间的消息从下一交易日开始观察。",
            "同期市场表现",
        )
        r["headline"] = research["headline"]
        r["paragraphs"].extend(research["paragraphs"])
        r["risks"].extend(research["risks"])
        for card in research["cards"]:
            _add(r, card["key"], card)
            if card["summary"] in r["paragraphs"]:
                r["paragraphs"].remove(card["summary"])
        target = "沪深300" if p["codes"] != ["000300"] else "上证指数"
        r["suggestions"] = [
            f"换成{target}呢？",
            "改看10个交易日的表现",
            "哪次跌幅最大？",
        ]
    elif kind == "scan":
        _scan(r, p, source)
    elif kind == "upload":
        _upload(r, p, source["frame"], options)
    elif kind == "event":
        _event(r, p, source)
    elif kind == "company":
        from .company_research import run

        if not source["online"] or source["provider"] not in ("auto", "baostock"):
            raise ValueError("估值与已披露财报需要 BaoStock，请开启联网并选择自动或 BaoStock。")
        code = p["codes"][0]
        _design(
            r,
            "个股历史估值与已披露盈利",
            "估值按交易日筛选，财报按实际公告日筛选，排除观察截止日后的记录。",
        )
        r["meta"] = dict(
            source="BaoStock",
            codes=[code],
            requested_start=p["start"],
            requested_end=p["end"],
            basis="按交易日或财报公告日筛选",
        )
        for name in p["steps"]:
            params = dict(code=code, start=p["start"], end=p["end"])
            job = r["_workflow"].begin(name, TITLES[name], "核对证券代码、观察范围与发布日期。", params)
            try:
                card = run(name, **params)
                _add(r, name, card)
                r["_workflow"].finish(job, card["summary"])
            except ValueError as exc:
                r["_workflow"].finish(job, str(exc), "failed")
                _missing(r, name, str(exc))
        if r["pending"]:
            r["status"] = "partial" if r["cards"] else "unavailable"
            if not r["cards"]:
                r["headline"] = r["risks"][-1]
    elif kind == "fundamentals":
        card = skill_registry.financial(planner.financial_inputs(r["question"]))
        _source(r, dict(source="本轮提供的金额", basis="同一期间、同单位"))
        _design(r, "财务比率", "按本轮金额核对分子、分母和单位。")
        _add(r, "fundamentals", card)
    elif kind in ("paper", "mechanism"):
        _paper(r, p)
    elif kind == "causal":
        _design(
            r,
            "政策影响识别检查",
            "检查是否有未受冲击、具备可比趋势的对照组。",
            "证据不足",
            ASSUMPTIONS["did"],
        )
        r.update(status="partial", headline="仅凭行情无法确认政策的净因果效应。")
        r["paragraphs"].append(
            "请补充处理暴露差异、可比对照、政策生效日和结果变量。共同冲击可能同时影响两组。"
        )
        if p["steps"] and "did" not in p["bans"]:
            _event(r, p, source)
    else:
        raise ValueError("请明确金融分析任务。")


def _index_experiment(question, plan, source=None):
    result = dict(
        status="complete",
        question=question,
        plan=[],
        cards=[],
        risks=[],
        paragraphs=[],
        pending=[],
        meta={},
        design={},
        headline="",
    )
    _event(result, plan, source or dict(frame=None, provider="local", online=False))
    return result


def _general_chat(report, body, question, engine):
    """Answer a finance-out-of-scope question with the user's configured model."""
    if engine == "rules" or not isinstance(report, dict) or report.get("status") != "unrelated":
        return None
    if not isinstance(question, str) or not question.strip():
        return None
    try:
        from . import dialogue, model_api

        if engine == "qoder":
            config = {"provider": "qoder"}
        else:
            config = {
                "provider": engine,
                "model": body.get("model", ""),
                "key": body.get("key", ""),
            }
        lead = model_api.resolve({"lead": config})["lead"]
        answer = dialogue.chat(question.strip(), [], lead)
    except Exception:
        return None
    if not isinstance(answer, dict) or answer.get("topic") != "chat":
        return None
    text = str(answer.get("answer") or "").strip()
    if not text:
        return None
    parts = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()] or [text]
    notices = list(report.get("notices") or [])
    notice = "该问题不属于金融研究范围，已使用你配置的模型作通用对话；通用对话不联网，实时数据需另行接入。"
    if notice not in notices:
        notices.append(notice)
    report.update(
        status="chat",
        headline=parts[0],
        paragraphs=parts[1:],
        risks=[],
        suggestions=list(answer.get("suggestions") or []),
        plan=[],
        pending=[],
        incomplete=[],
        cards=[],
        meta={},
        design={},
        memory={},
        study=None,
        desk={},
        trace=[],
        workflow=[],
        markdown="",
        notices=notices,
        engine=engine,
        model_label=getattr(lead, "label", "") or engine,
    )
    report.pop("project_evidence", None)
    return report


def respond(body, emit=None, cancel=None):
    r = dict(
        status="complete",
        question="",
        engine="rules",
        headline="",
        paragraphs=[],
        risks=[],
        suggestions=[],
        plan=[],
        cards=[],
        meta={},
        design={},
        memory={},
        pending=[],
    )
    workflow = r["_workflow"] = Workflow(r, body, emit)
    p = {}
    try:
        budget = validate_limits(body.get("limits", {}))
        q = body.get("question")
        if not isinstance(q, str) or not 1 <= len(q.strip()) <= 1200:
            raise ValueError("请输入 1 至 1200 个字符的金融问题。")
        if not all(isinstance(body.get(k, ""), str) for k in ("key", "model", "base_url")):
            raise ValueError("模型设置格式不正确。")
        if re.search(
            r"sk-[a-z0-9_-]{7,}|bearer\s+[\w.-]+|(?:api[_-]?key|token|password|密钥)\s*[:=：]\s*\S+",
            q,
            re.I,
        ) or (body.get("key") and body["key"] in q):
            raise ValueError("问题似乎包含密钥，已停止处理。请只在模型设置填写密钥。")
        r["question"] = q = q.strip()
        engine = body.get("engine", "rules")
        provider = body.get("provider", "auto")
        online = body.get("online", engine != "rules")
        if (
            engine not in ("rules", "qoder", *(v["id"] for v in engines.providers()))
            or provider not in market_data.PROVIDERS
            or type(online) != bool
        ):
            raise ValueError("请核对模型和公开行情设置。")
        prev = _history(body.get("memory"))
        context = taskplan.clean_memory(prev)
        if body.get("csv"):
            row = workflow.begin("upload", "核对上传数据", "检查表头、行列数量和输入格式。")
        frame = _frame(body.get("csv"))
        if frame is not None:
            workflow.finish(row, f"已读取 {len(frame)} 行、{len(frame.columns)} 列。")
        if frame is None and not prev:
            context = _legacy_context(q, body)
            if context:
                _step(
                    r,
                    "接着上次的问题",
                    "保留上次的宏观事件研究区间，按本轮指定的指数重新计算。",
                )
        effective = _complete_question(q, prev) if frame is None else q
        if effective != q:
            _step(r, "补全上轮条件", effective)
        if (
            frame is not None
            and "CLOSE" in frame.columns.str.upper()
            and "DATE" in frame.columns.str.upper()
        ):
            frame.columns = frame.columns.str.lower()
            if frame.columns.has_duplicates:
                raise ValueError("行情表列名重复，请检查。")
        if frame is not None and context.get("kind") == "market" and not context.get("fingerprint"):
            context = {}
        if context.get("fingerprint") and (
            frame is None or context["fingerprint"] != sha256(body["csv"].encode()).hexdigest()[:16]
        ):
            if re.search("^改|^继续|^再|沿用|上轮|同样|^只看|^对调|^换成", q):
                raise ValueError("上轮使用了另一份附件，请重新选择原文件，或明确新研究的标的和日期。")
            context = {}
        if (
            not prev
            and not context
            and body.get("memory")
            and re.search("^改|^继续|^再|沿用|上轮|同样|^对调|^换成|这两只|这两个", q)
        ):
            raise ValueError("历史研究条件已失效，请重新发送原问题和附件后再追问。")
        source = dict(
            online=online
            and frame is None
            and not re.search("禁止联网|不能联网|不要联网|仅离线|只用本地|不联网|无需联网", effective),
            provider=provider if frame is None else "auto",
            frame=frame,
        )
        hint = {}
        if engine != "rules" and not body.get("manual"):
            try:
                if frame is None:
                    from .research_loop import Research

                    agent = Research(
                        body,
                        effective,
                        prev or context,
                        r,
                        source,
                        emit,
                        cancel,
                        lambda plan=None: _index_experiment(effective, plan, source)
                        if plan
                        else respond(
                            dict(
                                question=effective,
                                engine="rules",
                                online=source["online"],
                                provider=source["provider"],
                                memory=body.get("memory", {}),
                            )
                        ),
                    )
                    hint = agent.run()
                    hint = _general_chat(hint, body, effective, engine) or hint
                    if "intent" not in hint:
                        if hint.get("memory"):
                            hint["memory"]["signature"] = _sign(hint["memory"])
                        return hint
                else:
                    row = workflow.begin_model("识别金融任务和所需分析步骤。")
                    hint = engines.propose(
                        q,
                        engine,
                        {},
                        body.get("key", ""),
                        body.get("model", ""),
                        base_url=body.get("base_url", ""),
                        **({"limits": budget} if "limits" in body else {}),
                    )
                    workflow.finish(row, "已取得分析方案，交由本地规则核对。")
                r["engine"] = engine
                _step(
                    r,
                    "模型规划",
                    ("Qoder CLI" if engine == "qoder" else workflow.model)
                    + " 提议的步骤将按问题和数据再次核对。",
                )
            except ValueError as exc:
                workflow.fail_open("未取得可用方案，切换到本地规则。")
                r["engine"] = "rules"
                if "密钥" in str(exc):
                    reason = (
                        "模型密钥无效或地域不匹配。" if "密钥无效" in str(exc) else "请检查模型密钥配置。"
                    )
                else:
                    reason = workflow.text(str(exc), "模型暂时不可用。")
                msg = reason + " 已改用本地规则。"
                r["risks"].append(msg)
                _step(r, "模型规划", msg, "skipped")
        # Legacy one-shot clients defaulted to cache-only. New clients supply
        # "online" explicitly and autonomous model requests were handled above.
        if "online" not in body and not (
            hint.get("intent") == "macro" or macro.requested(effective, context, hint)
        ):
            source["online"] = False
        route = workflow.begin("rules", "问题与范围", "核对研究对象、日期、工具和数据要求。")
        if body.get("manual"):
            if not isinstance(body["manual"], dict):
                raise ValueError("请核对手动参数。")
            p = _manual(body["manual"])
        else:
            from .user_windows import plan as window_plan

            window = window_plan(effective, source) if frame is None else None
            p = window or taskplan.prepare(
                effective,
                context,
                hint if effective == q else {},
                frame,
                source["online"] and provider != "local",
            )
        kind = p["kind"]
        workflow.finish(
            route,
            "拟执行" + "、".join(TITLES[k] for k in p["steps"]) + "。"
            if p["steps"]
            else {
                "unrelated": "本轮问题超出金融分析范围。",
                "clarify": "需要补充分析条件。",
                "explain": "本轮提供金融概念说明。",
                "repeat": "沿用上轮已核验的结果。",
            }.get(kind, "已完成研究范围判断。"),
        )
        _step(
            r,
            "问题与范围",
            ("拟执行" + "、".join(TITLES[k] for k in p["steps"]))
            if p["steps"]
            else "本轮先判断研究范围、数据要求和可解释程度。",
        )
        if kind == "upload":
            demo = EXAMPLES / (p["steps"][0] + ".csv")
            simulated = (
                demo.is_file()
                and demo.read_text(encoding="utf-8-sig").strip()
                == body["csv"].lstrip("\ufeff").replace("\r\n", "\n").strip()
            )
            if simulated:
                r["risks"].append("这是内置模拟样本，用于演示计算流程，结果不代表真实企业或市场。")
            _source(
                r,
                dict(
                    source="内置模拟数据 · " + demo.name if simulated else "用户上传 CSV",
                    count=len(frame),
                    basis="按映射列检查原始观测",
                    snapshot_id=sha256(body["csv"].encode()).hexdigest()[:16],
                ),
            )
        if frame is not None and kind in (
            "paper",
            "mechanism",
            "causal",
            "fundamentals",
        ):
            raise ValueError("上传的表与本次任务不匹配。请检查字段，或移除附件后再用内置案例。")
        single = kind in ("macro", "upload", "scan", "fundamentals", "paper", "mechanism") and p["steps"]
        if single:
            key = p["steps"][0]
            options = body.get("options")
            params = (
                {
                    **p,
                    **{k: options[k] for k in ("cutoff", "bandwidth") if k in options},
                }
                if (kind == "upload" and isinstance(options, dict))
                else p
            )
            row = workflow.begin(key, TITLES[key], "执行专项分析并核对数据条件。", params)
        _execute(r, p, source, body.get("options", {}), prev)
        if single:
            workflow.finish(
                row,
                f"取得 {len(r['cards'])} 项分析结果。"
                if kind == "macro"
                else r["cards"][0]["summary"]
                if r["cards"]
                else "未取得可用结果。",
                "done" if r["cards"] else "failed",
            )
        if p.get("missing") and frame is None and len(effective) <= 400:
            mem = dict(request=effective, missing=p["missing"])
            r["memory"] = dict(mem, signature=_sign(mem))
        elif kind == "repeat":
            r["memory"] = body["memory"]
        elif p.get("steps") and r["cards"]:
            mem = taskplan.clean_memory(p)
            if frame is not None:
                mem["fingerprint"] = sha256(body["csv"].encode()).hexdigest()[:16]
            if kind in ("market", "scan") and not p.get("event") and not mem.get("end"):
                mem["end"] = r["meta"].get("end")
            mem.update(
                headline=r["headline"],
                summary=r["paragraphs"][:4],
                limits=r["risks"][:4],
                design=r["design"],
            )
            r["memory"] = dict(mem, signature=_sign(mem))
    except ValueError as exc:
        message = str(exc)
        if re.search("day is out|month must|date format|isoformat", message):
            message = "请核对日期是否有效，建议使用 YYYY-MM-DD。"
        workflow.fail_open(message)
        missing = re.search(
            "缓存|联网|缺少可交易|样本不足|没有共同|非交易日|行情连接|未获得|所选区间无|未收盘|不在本地|数据不足|无法获取|未匹配到",
            message,
        )
        if r["cards"]:
            r["status"] = "partial"
            r["risks"].append(message)
        else:
            r.update(status="unavailable" if missing else "clarify", headline=message)
        _step(r, "核对输入与数据", message, "pending")
    required = p.get("steps", []) if r["status"] in ("complete", "partial") else []
    result = finalize(r, required, p.get("bans", []))
    fallback_engine = body.get("engine", "rules") if isinstance(body, dict) else "rules"
    if (
        result.get("status") == "unrelated"
        and fallback_engine != "rules"
        and isinstance(body, dict)
        and not body.get("manual")
        and not body.get("csv")
    ):
        result = _general_chat(result, body, result.get("question", ""), fallback_engine) or result
    if len(result["cards"]) != len(r["cards"]):
        result["memory"] = {}
    elif result["memory"] and result["cards"]:
        mem = {k: v for k, v in result["memory"].items() if k != "signature"}
        mem.update(
            headline=result["headline"],
            summary=result["paragraphs"][:4],
            limits=result["risks"][:4],
        )
        result["memory"] = dict(mem, signature=_sign(mem))
    return result
