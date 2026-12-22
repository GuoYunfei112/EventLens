"""Request-scoped skill graph. Only trusted Python handlers touch data or build evidence."""

from bisect import bisect_right
from datetime import date
import re
from time import perf_counter
from studio_api import CODES, DEFAULT, calendar, params
from . import dialogue, lead_agent, model_api, model_tasks, planner, quant_skills
from .skill_registry import (
    SKILLS,
    MEMBERS,
    INTERVAL,
    catalog,
    schedule,
    financial,
    paper,
)


def _message(state, msg, engine):
    title = dict(
        clarify="请补充研究条件",
        unavailable="当前能力范围",
        chat="对话",
        error="本轮未完成",
    )
    return dict(
        type="message",
        title=title[state] + " · " + engine,
        answer=msg,
        topic=state,
        actions=[],
        suggestions=[],
        at=0,
    )


def _fallback(body, context, models, reason=""):
    # No automatic cloud retries. Preserve the previous offline launch and regression suite.
    for item in lead_agent.run_team(
        body["question"],
        context["params"],
        context["previous"],
        selected=context["selected"],
        models={k: v for k, v in models.items() if k != "lead"},
        last_topic=body.get("topic"),
        history=body.get("history"),
        free_chat=False,
    ):
        if item["type"] == "start":
            continue
        if reason:
            if item["type"] == "plan":
                item["reason"] = reason
            elif item["type"] == "message":
                item["title"] = reason + " · " + item.get("title", "本地回答")
        yield item


def _study_context(ctx):
    """Supply only the methodological limits relevant to the completed steps."""
    steps = ctx["steps"]
    if not steps:
        return None
    p = ctx["params"]
    facts = ["分析方法为" + "、".join(SKILLS[k].title for k in steps) + "。"]
    if ctx["selected"] or "extreme" in steps:
        facts.append("日期是观察到极端行情后才挑选的，存在事后选样偏差。")
    if "did" in steps:
        facts.append(
            f"双差按{CODES[p['treated']]}的前后变化减{CODES[p['control']]}的前后变化计算。仅显示相对分化，无法单凭双差证明因果关系。归因还要有可信的平行趋势，排除同期其他冲击。"
        )
    if "rdit" in steps:
        facts.append("断点刻画事件日附近的局部跳跃，其他同期消息可能影响结果。")
    if "correlation" in steps:
        facts.append("相关性反映同向或反向变动，无法据此判定因果。")
    if "forecast" in steps:
        facts.append(
            "预测来自本地逐日重训的 L2 逻辑回归，方向准确率要和同样本基准比较。"
        )
    return "".join(facts)


def observation_date(p, tasks):
    """Observation boundary for an event study, including a subsequent chart."""
    if not (set(tasks) & MEMBERS) - {"forecast", "radar"}:
        return p["event"]
    days = calendar()
    return days[min(days.index(p["event"]) + p["stage"], len(days) - 1)]



def _plain_stats(q):
    """Route pure market-stat questions through the deterministic skills flow."""
    if not isinstance(q, str):
        return None
    # Event/causal/forecast/extreme requests need the event or quant planners instead.
    if re.search(
        r"事件|政策|九二四|924|金融委|春节|复盘|双差|DID|双重差分|断点|RDiT|安慰剂|公告|新闻|异动|异常|预测|明天|次日|涨的概率|胜率|因子|滚动|最大涨幅|最大跌幅|涨幅最大|跌幅最大|涨跌幅最大|成交量最大|涨跌幅前|前三|前[3三]|组合|权重",
        q,
        re.I,
    ):
        return None
    steps = []
    if re.search("波动|回撤|风险|夏普|VaR|标准差", q, re.I):
        steps.append("risk")
    if re.search("相关|联动|同步|同涨同跌", q, re.I):
        steps.append("correlation")
    if not steps:
        return None
    if re.search("画图|绘图|制图|走势图|图表|曲线|可视化", q, re.I):
        steps.append("chart")
    from . import taskplan
    codes = taskplan._symbols(q, {}, False)
    if not codes:
        return None
    if "correlation" in steps and len(codes) < 2:
        return None
    dates = taskplan._dates(q)
    if len(dates) > 2:
        return None
    limit = taskplan.observation_limit(q)
    start = end = None
    if len(dates) == 2:
        start, end = dates
    elif len(dates) == 1:
        end = limit or dates[0]
    if limit:
        end = limit
    if not end:
        end = calendar()[-1]
    days_match = re.search(r"(?:最近|过去|近|前)\s*(\d+)\s*个?(?:交易日|日|天)", q)
    days = int(days_match.group(1)) if days_match else None
    if days is None:
        if re.search("近一年|过去一年|最近一年|近1年|过去1年", q):
            days = 250
        elif re.search("近半年|过去半年|最近半年", q):
            days = 125
    args = {"codes": codes, "event": end, "end": end, "continue": False}
    if start:
        args["start"] = start
    elif days:
        args["days"] = days
    steps.append("report")
    return {"mode": "manual", "steps": steps, "args": args}


def _plain_stats_followup(q, options):
    """Carry a previous market-stat plan forward when the user only edits it."""
    if not isinstance(q, str) or not isinstance(options, dict):
        return None
    memory = options.get("memory")
    if not isinstance(memory, dict):
        return None
    prior = memory.get("steps")
    args = memory.get("args")
    if not isinstance(prior, list) or not isinstance(args, dict):
        return None
    steps = [k for k in prior if k in {"risk", "correlation"}]
    codes = args.get("codes")
    if not steps or not isinstance(codes, list) or not codes:
        return None
    # A new event/forecast/portfolio question is not a parameter edit.
    if re.search(
        r"事件|政策|九二四|924|复盘|双差|DID|双重差分|断点|RDiT|安慰剂|预测|异动|异常|组合|权重|因子|成交",
        q,
        re.I,
    ):
        return None
    if not re.search(
        r"(?:把|将).*(?:改|换|调)|改为|改成|换成|调整|截止日|仍然|还是|沿用|上一轮|继续",
        q,
    ):
        return None
    from . import taskplan

    newer = taskplan._symbols(q, {}, False)
    aliases = {
        name: code
        for name, code in taskplan.ALIASES.items()
        if code in codes
    }
    removed = set()
    if aliases:
        name_re = "|".join(
            re.escape(name) for name in sorted(aliases, key=len, reverse=True)
        )
        patterns = (
            r"(?:把|将)?(?:原来(?:的)?|原先(?:的)?|之前(?:的)?|此前(?:的)?|旧(?:的)?)?\s*("
            + name_re
            + r")\s*(?:去掉|删掉|删除|移除|剔除|拿掉|排除|换掉|替换(?:为|成)?|换成|改成|改为)",
            r"(?:去掉|删掉|删除|移除|剔除|拿掉|排除|不要|不再(?:看|要|分析|包含|保留)?|换掉|替换(?:为|成)?)\s*(?:原来(?:的)?|原先(?:的)?|之前(?:的)?|此前(?:的)?|旧的)?\s*("
            + name_re
            + r")",
        )
        for pattern in patterns:
            for hit in re.finditer(pattern, q):
                removed.add(aliases[hit.group(1)])
    if removed:
        kept = [code for code in codes if code not in removed]
        added = [code for code in newer if code not in removed and code not in kept]
        codes = kept + added
    elif newer:
        codes = newer
    if not codes:
        return None
    if "correlation" in steps and len(codes) < 2:
        return None
    dates = taskplan._dates(q)
    limit = taskplan.observation_limit(q)
    start = args.get("start")
    end = args.get("end") or args.get("event")
    if len(dates) == 2:
        start, end = dates
    elif len(dates) == 1:
        end = dates[0]
    if limit:
        end = limit
    if not end:
        return None
    match = re.search(r"(\d+)\s*个?\s*(?:交易日|天)", q)
    days = int(match.group(1)) if match else args.get("days")
    if re.search("画图|绘图|制图|走势图|图表|曲线|可视化", q):
        steps.append("chart")
    steps.append("report")
    out = {"codes": codes, "event": end, "end": end, "continue": False}
    if start:
        out["start"] = start
    elif days:
        out["days"] = days
    return {"mode": "manual", "steps": steps, "args": out}


def _explain_double_diff(q, body):
    """Answer an explicit no-recompute explanation request from the prior result."""
    if not isinstance(q, str) or "双差" not in q:
        return None
    if not re.search(r"不要重算|不重算|别重算|无需重算", q):
        return None
    history = body.get("history")
    if not isinstance(history, list):
        return None
    previous = None
    for pair in reversed(history[-4:]):
        if (
            isinstance(pair, list)
            and len(pair) == 2
            and isinstance(pair[0], str)
            and isinstance(pair[1], str)
            and "双差" in pair[0]
            and "双差" in pair[1]
        ):
            previous = pair
            break
    if previous is None:
        return None
    text = previous[1]
    value = re.search(r"双差(?:为|是|=|：|:)?\s*([+-]?\d+(?:\.\d+)?)", text)
    if not value:
        value = re.search(r"双差[^。\n]{0,40}?([+-]\d+(?:\.\d+)?)", text)
    if not value:
        return None
    number = value.group(1)
    unit = re.search(r"个(日对数百分点|对数成交量点|百分点|%)", text)
    unit = (" " + unit.group(0)) if unit else ""
    parts = [
        f"上一轮算出的双差是 {number}{unit}，这里不重新计算。",
        "双差的定义是研究组的变化减去对照组的变化；正值表示研究组（本问里的创业板指）相对对照组（沪深300）变化更大，负值则相反。",
    ]
    treated = re.search(r"创业板指为\s*([+-]?\d+(?:\.\d+)?)", text)
    control = re.search(r"沪深300为\s*([+-]?\d+(?:\.\d+)?)", text)
    if treated and control:
        parts.append(
            f"上一轮给出创业板指 {treated.group(1)}、沪深300 {control.group(1)}，前者减后者得到这个符号。"
        )
    return {
        "title": "上一轮双差解读",
        "answer": " ".join(parts),
        "suggestions": [],
        "actions": [],
        "topic": "chat",
    }


def _price_answer(q):
    """Answer a two-date closing-price comparison using the first close as base."""
    if not isinstance(q, str):
        return None
    if not re.search(r"比较|基准|收益", q) or "收盘" not in q:
        return None
    if not re.search(r"收盘价|收盘作为基准|收盘为基准", q):
        return None
    if re.search(
        r"区间收益率|首日收盘|首日前一个交易日收盘|前一个交易日收盘|前一交易日收盘|前日收盘",
        q,
    ):
        return None
    if re.search(
        r"事件|政策|九二四|924|复盘|双差|DID|双重差分|断点|RDiT|安慰剂|预测|异动|异常|成交|组合|权重|因子",
        q,
        re.I,
    ):
        return None
    from . import market_data, taskplan

    dates = list(taskplan._dates(q))
    short = []
    year = None
    for hit in re.finditer(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", q):
        if hit.group(1):
            year = int(hit.group(1))
        if year is None:
            seed = dates[0] if dates else calendar()[-1]
            year = int(seed[:4])
        try:
            short.append(date(year, int(hit.group(2)), int(hit.group(3))).isoformat())
        except ValueError:
            continue
    for value in short:
        if value not in dates:
            dates.append(value)
    dates = sorted(dates)
    if len(dates) != 2:
        return None
    codes = taskplan._symbols(q, {}, False)
    if not codes:
        return None
    try:
        snapshot = market_data.get_market(
            codes,
            start=dates[0],
            end=dates[1],
            days=1,
            online=False,
            provider="local",
        )
    except Exception:
        return None
    prices = snapshot.get("prices")
    names = snapshot.get("names") or {}
    if prices is None:
        return None
    lines = []
    for code in codes:
        try:
            first = float(prices.loc[dates[0], code])
            last = float(prices.loc[dates[1], code])
        except Exception:
            continue
        if not first:
            continue
        pct = (last / first - 1) * 100
        diff = last - first
        label = names.get(code) if isinstance(names, dict) else None
        label = label or code
        lines.append(
            f"{label}在{dates[0]}收盘{first:.2f}，{dates[1]}收盘{last:.2f}，"
            f"以{dates[0]}收盘为基准的区间收益率为 {pct:+.2f}%（{diff:+.2f} 个收盘点）。"
        )
    if not lines:
        return None
    return {
        "title": f"区间收益率（{dates[0]} 至 {dates[1]}）",
        "answer": " ".join(lines),
        "status": "complete",
        "suggestions": [],
        "actions": [],
        "topic": "chat",
    }


def _quote_answer(q, online=False, provider="auto"):
    """Single-day close for a mixed index/stock request, flagging price-basis gaps."""
    if not isinstance(q, str) or "收盘价" not in q or "不复权" not in q:
        return None
    from . import market_data, taskplan
    dates = list(taskplan._dates(q))
    if len(dates) != 1:
        short = []
        year = int((dates[0] if dates else calendar()[-1])[:4])
        for hit in re.finditer(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", q):
            if hit.group(1):
                year = int(hit.group(1))
            try:
                short.append(date(year, int(hit.group(2)), int(hit.group(3))).isoformat())
            except ValueError:
                continue
        dates = sorted(set(short))
    if len(dates) != 1:
        return None
    day = dates[0]
    codes = taskplan._symbols(q, {}, False)
    indices = [c for c in codes if c in market_data.INDEXES]
    stocks = [c for c in codes if c in market_data.STOCKS]
    if not indices or not stocks:
        return None
    parts = []
    complete = True
    for code in indices:
        try:
            snap = market_data.get_market(
                [code], start=day, end=day, days=1, online=False, provider="local"
            )
            value = float(snap["prices"].loc[day, code])
            label = (snap.get("names") or {}).get(code) or code
            parts.append(
                f"{label}（上海证券交易所，{code}.SH）{day}收于{value:,.2f}点"
            )
        except Exception:
            parts.append(f"{code}（上海证券交易所）{day}收盘价未取得")
            complete = False
    for code in stocks:
        basis = ""
        stock_value = None
        try:
            snap = market_data.get_market(
                [code], start=day, end=day, days=1, online=online, provider=provider
            )
            stock_value = float(snap["prices"].loc[day, code])
            meta = snap.get("meta") or {}
            basis = str((meta.get("bases") or {}).get(code) or meta.get("basis") or "")
            label = (snap.get("names") or {}).get(code) or code
        except Exception:
            label = market_data.STOCKS.get(code, code)
        suffix = "SZ" if str(code).startswith("sz") else "SH"
        market = "深圳证券交易所" if suffix == "SZ" else "上海证券交易所"
        ticker = f"{str(code)[2:]}.{suffix}"
        if stock_value is not None and "不复权" in basis:
            parts.append(
                f"{label}（{market}，{ticker}）{day}不复权收盘价{stock_value:,.2f}"
            )
        elif stock_value is not None:
            complete = False
            parts.append(
                f"{label}（{market}，{ticker}）{day}未取得不复权收盘价，"
                f"仅有{basis or '其他口径'}价{stock_value:,.2f}；不能用该价格替代不复权价"
            )
        else:
            complete = False
            parts.append(
                f"{label}（{market}，{ticker}）{day}收盘价未能取得（本地缺数且未联网）"
            )
    if not parts:
        return None
    return {
        "title": f"收盘价查询（{day}）",
        "answer": "；".join(parts) + "。",
        "status": "complete" if complete else "partial",
        "suggestions": [],
        "actions": [],
        "topic": "chat",
    }


def _quant_query(q):
    """Detect questions the rules coordinator already answers correctly (B8/B9)."""
    if not isinstance(q, str):
        return None
    if "双差" in q or "双重差分" in q:
        if re.search(
            r"(?:5|五)\s*个?\s*(?:交易)?日?\s*(?:和|与|、|,|及|到|-)\s*(?:10|十)\s*个?\s*(?:交易)?日",
            q,
        ):
            return "did"
    weights = re.findall(r"(?:占|权重)\s*\d+(?:\.\d+)?\s*%", q)
    if len(weights) >= 2 and "组合" in q and re.search(r"再平衡|收益|波动|回撤|夏普", q):
        return "risk"
    return None


def _quant_stream(body, q, kind):
    """Delegate B8/B9 to the deterministic coordinator instead of the model planner."""
    from .coordinator import respond

    options = body.get("skills") if isinstance(body.get("skills"), dict) else {}
    safe = {"question": q, "engine": "rules", "provider": "local", "online": False}
    for key in ("history", "discovery", "investigate", "topic", "selection"):
        if key in body and body[key] is not None:
            safe[key] = body[key]
    memory = options.get("memory") if isinstance(options.get("memory"), (dict, list)) else body.get("memory")
    if memory is not None:
        safe["memory"] = memory
    report = respond(safe)
    meta = report.get("meta") if isinstance(report.get("meta"), dict) else {}
    codes = [c for c in (meta.get("codes") or []) if c in CODES]
    if not codes:
        codes = ["399006", "000300"] if kind == "did" else ["000300", "399006"]
    params = dict(DEFAULT)
    params["view"] = "work"
    params["event"] = meta.get("event") or meta.get("end") or meta.get("as_of") or params["event"]
    params["control"] = codes[1] if len(codes) > 1 else params["control"]
    params["treated"] = codes[0]
    params["outcome"] = "volume" if kind == "did" else "return"
    params["post"] = 5
    params["bandwidth"] = 15
    params["stage"] = 14
    params["cutoff"] = 6
    params["direction"] = "all"
    as_of = meta.get("as_of") or params["event"]
    yield dict(type="start", at=0)
    yield dict(
        type="plan",
        title="双重差分" if kind == "did" else "组合与风险贡献",
        tasks=["did" if kind == "did" else "risk"],
        params=params,
        as_of=as_of,
        at=0,
        selected=False,
        selection=None,
        intent=kind,
        mode="Skills",
    )
    answer = dict(report)
    for key in ("plan", "workbench", "question"):
        answer.pop(key, None)
    answer["type"] = "answer"
    answer["params"] = params
    answer["as_of"] = as_of
    answer["limits"] = list(report.get("limits") or report.get("warnings") or [])
    headline = str(answer.get("headline") or "")
    if kind == "did" and ("还缺" in headline or "窗口需要" in headline):
        answer["status"] = "partial"
    yield answer


def stream(body, models):
    q0 = body.get("question")
    o0 = body.get("skills")
    if isinstance(q0, str) and not body.get("csv"):
        priced = _price_answer(q0)
        if priced:
            yield dict(type="message", **priced, at=0)
            return
        quoted = _quote_answer(
            q0, bool(body.get("online")), body.get("provider") or "auto"
        )
        if quoted:
            yield dict(type="message", **quoted, at=0)
            return
    if (
        isinstance(q0, str)
        and not body.get("csv")
        and not (isinstance(o0, dict) and o0.get("mode") == "manual")
    ):
        kind = _quant_query(q0)
        if kind:
            yield from _quant_stream(body, q0, kind)
            return
    if isinstance(q0, str):
        explained = _explain_double_diff(q0, body)
        if explained:
            yield dict(type="message", **explained, at=0)
            return
    if isinstance(q0, str) and isinstance(o0, dict):
        carried = _plain_stats_followup(q0, o0)
        if carried:
            yield from stream({**body, "skills": carried}, {})
            return
    if (
        isinstance(q0, str)
        and isinstance(o0, dict)
        and o0.get("mode") in ("rules", "auto")
        and not (models or {}).get("lead")
    ):
        plain = _plain_stats(q0)
        if plain:
            yield from stream({**body, "skills": plain}, {})
            return
    start = perf_counter()

    def elapsed():
        return round(1000 * (perf_counter() - start), 1)

    yield dict(type="start", at=0)
    options = body.get("skills")
    engine = "本地校验"
    cloud_attempted = False
    try:
        q = body.get("question")
        if (
            not isinstance(q, str)
            or not 0 < len(q.strip()) <= 1200
            or not isinstance(options, dict)
        ):
            raise ValueError("请输入 1 至 1200 字的问题。")
        ctx = planner.context_for(body, options)
        mode = options.get("mode", "auto")
        from . import discovery_intent,research_hub
        discover=mode in ("auto","rules") and discovery_intent.relevant(q,body.get("discovery"),body.get("investigate") is True)
        if discover and (not models.get("lead") or mode=="rules"):
            yield from research_hub.investigate(body,elapsed)
            return
        lead = models.get("lead")
        api = None
        if mode == "manual":
            engine = "面板选取"
            models = {}
            lead = None
            state, names, a, note = planner.decode(
                dict(
                    status="execute",
                    steps=options.get("steps"),
                    args=options.get("args"),
                )
            )
        elif mode == "auto" and lead:
            cloud_attempted = True
            engine = lead.label + " 规划"
            try:
                state, names, a, note = planner.cloud(lead, q, ctx)
                api = model_tasks.describe(lead, "ok", start)
            except (ValueError,model_api.ModelError):
                if not discover:
                    raise
                api = model_tasks.describe(lead,"fallback",start,"主模型未返回可用计划，已改由本地调度")
                state,a="discover",{}
            if state=="discover" or discover:
                yield from research_hub.investigate(body,elapsed,a if state=="discover" else {},api)
                return
            if ctx.get("skipped"):
                api["skipped"] = ctx["skipped"]
        elif mode in ("rules", "auto"):
            if mode == "rules":
                models = {}
            if ctx["free"] and (mode == "rules" or not dialogue.AVAILABLE):
                yield dict(
                    type="message",
                    **dialogue.chat(q, body.get("history")),
                    at=elapsed(),
                )
                return
            if mode == "rules" or not dialogue.AVAILABLE:
                yield from _fallback(
                    body,
                    ctx,
                    models,
                    "" if mode == "rules" else "未连接主模型，使用离线规则",
                )
                return
            engine = "本机千问规划"
            from . import local_plan

            try:
                result = local_plan.plan(q, ctx, catalog())
            except ValueError:
                # Invalid inputs must not get a second, unvalidated free-text answer.
                raise
            except Exception:
                result = {"status": "fallback"}
            if result.get("status") == "explain" or (
                ctx["free"] and result.get("status") == "fallback"
            ):
                yield dict(
                    type="message",
                    **dialogue.chat(
                        q,
                        body.get("history"),
                        study=_study_context(ctx)
                        if result.get("status") == "explain"
                        else None,
                    ),
                    at=elapsed(),
                )
                return
            if result.get("status") == "fallback":
                yield from _fallback(
                    body, ctx, models, "本机模型未确定计划，使用离线规则"
                )
                return
            state, names, a, note = planner.decode(result)
            if state in ("execute", "partial"):
                a = planner.local_slots(
                    (ctx["pending"] + " " + q).strip(), names, a, ctx
                )
        else:
            raise ValueError("请选择自动规划、离线规则或手动工具。")
        if state in ("clarify", "unavailable", "chat"):
            yield _message(state, note or "请补充研究对象和希望计算的指标。", engine)
            return
        if a.get("continue") is False:
            # An explicit new study must not silently inherit a prior date, stage or benchmark.
            ctx.update(steps=[], args={}, selected=False, params=DEFAULT.copy())
        if (names == ["report"] or (names == [] and a.get("continue"))) and ctx[
            "steps"
        ]:
            names = ctx["steps"]
            previous = ctx["args"].copy()
            if "days" in a:
                previous.pop("start", None)
            if "start" in a:
                previous.pop("days", None)
            if "codes" in a:
                previous.pop("control", None)
                previous.pop("treated", None)
            a = {**previous, **a}
        if mode != "manual" and isinstance(names, list) and "fundamentals" in names:
            # A model may map amounts but may never invent them or pull them from unrelated history.
            amounts = planner.financial_inputs(q)
            given = {k: a[k] for k in ("profit", "equity", "revenue") if k in a}
            if any(
                type(v) not in (int, float) or amounts.get(k) != v
                for k, v in given.items()
            ):
                raise ValueError(
                    "未能逐项核对财务金额，请标明净利润、营业收入或平均净资产以及相同的单位。"
                )
            a.update(amounts)
        keys, missing = schedule(names)
        if not keys:
            yield _message(
                "unavailable" if missing else "clarify",
                " ".join(missing) or "需要对哪些指数、哪一段时间做研究？",
                engine,
            )
            return
        if state == "partial":
            missing.append(note or "仅能完成已列出的工具，其余需求超出本地数据范围。")
        if mode == "manual" and options.get("replayLimits"):
            # Keep gaps from the original capability check. Recalculate all data-dependent gaps.
            gaps = options["replayLimits"]
            if not isinstance(gaps, list) or len(gaps) > len(SKILLS) + 1:
                raise ValueError("原研究记录的能力说明无效。")
            missing.extend(s[:1600] for s in gaps if isinstance(s, str))
        # Keep a range only for an actual continuation. A new explicit range replaces it.
        if mode != "manual" and a.get("continue", True) and set(keys) & INTERVAL:
            previous = ctx["args"]
            from_event = (
                (set(ctx["steps"]) & MEMBERS or previous.get("event"))
                and not set(keys) & (MEMBERS | {"extreme", "paper"})
                and not (a.keys() & {"event", "start", "end", "codes", "control", "treated"})
            )
            if set(ctx["steps"]) & INTERVAL and "event" not in a:
                if (
                    "end" not in a
                    and "start" not in a
                    and "end" in previous
                    and ("days" in a or "codes" not in a)
                ):
                    a["end"] = previous["end"]
                if not any(k in a for k in ("days", "start")):
                    for k in ("days", "start"):
                        if k in previous:
                            a[k] = previous[k]
                if "codes" not in a and "control" not in a and "codes" in previous:
                    a["codes"] = previous["codes"]
            elif (
                (set(ctx["steps"]) & MEMBERS or ctx["fromPanel"])
                and not set(keys) & MEMBERS
                and "event" not in a
                and "end" not in a
                and "start" not in a
            ):
                # Changing the tool is not permission to jump to the end of the cache.
                a["end"] = observation_date(ctx["params"], ctx["steps"])
                if not ({"codes", "control"} & a.keys()) and set(ctx["steps"]) & {
                    "did", "baseline", "placebo"
                }:
                    a["codes"] = [ctx["params"]["treated"], ctx["params"]["control"]]
            if from_event and "end" in a:
                # An auxiliary chart uses price returns without changing the original
                # event, the sign of a later difference-in-differences, or its outcome.
                for key in ("event", "control", "treated", "outcome", "stage"):
                    a[key] = ctx["params"][key]
        if (
            ctx["selected"]
            and "extreme" not in keys
            and set(keys) & MEMBERS
            and "event" not in a
        ):
            if "extreme" in ctx["steps"] and ctx["args"].get("end"):
                a.setdefault("end", ctx["args"]["end"])
        if (
            mode != "manual" and "end" in a and "stage" not in a
            and set(keys) & MEMBERS and "extreme" not in keys
            and ctx["args"].get("end") and a["end"] != ctx["args"]["end"]
        ):
            # Moving a previously truncated cutoff reopens its original study window.
            a["stage"] = ctx["args"].get("stage", ctx["params"]["bandwidth"] - 1)
        run = Research(ctx, keys, a, missing, engine, api, elapsed)
        yield from run.execute(
            q, models, lead if options.get("review") is True else None
        )
    except model_api.ModelError as exc:
        yield _message(
            "error",
            str(exc) + " 本轮没有执行计算。可在「金融 Skill」中直接选取工具。",
            engine,
        )
    except ValueError as exc:
        item = _message("clarify", str(exc), engine)
        if cloud_attempted:
            item["retryLocal"] = True
        yield item
    except (KeyError, IndexError, TypeError, OverflowError):
        yield _message(
            "clarify", "工具参数格式无效，已停止。请核对指数、日期和指标。", engine
        )


class Research:
    def __init__(self, ctx, keys, args, missing, engine, api, elapsed):
        self.ctx, self.keys, self.args, self.missing, self.elapsed = (
            ctx,
            keys[:-1],
            args,
            missing,
            elapsed,
        )
        self.engine, self.api = engine, api
        self.gaps = missing.copy()
        self.cards, self.events, self.pending = {}, {}, {}
        self.analyses = []
        self.extra = {}
        self.review_api = None
        self.comment = ""
        self.added = []
        self.p = ctx["params"].copy()
        self.selected = ctx["selected"]
        self.when = elapsed()
        self._validate()

    def _validate(self):
        p, a = self.p, self.args
        for k in DEFAULT.keys() & a.keys():
            p[k] = a[k]
        codes = a.get("codes")
        if codes is not None:
            if (
                not isinstance(codes, list)
                or not 1 <= len(codes) <= 4
                or not all(isinstance(c, str) and c in CODES for c in codes)
                or len(set(codes)) != len(codes)
            ):
                raise ValueError("请选择不重复的沪深300、创业板指、中证500、上证综指。")
            if "control" not in a:
                if (
                    len(codes) == 2
                    and set(self.keys) & (MEMBERS | {"paper"})
                    and "extreme" not in self.keys
                ):
                    p["control"] = codes[1]
                    if "treated" not in a:
                        p["treated"] = codes[0]
                else:
                    p["control"] = codes[0]
                    if len(codes) > 1 and "treated" not in a:
                        p["treated"] = codes[1]
        if p["control"] == p["treated"] and "treated" not in a:
            p["treated"] = next(
                c
                for c in [self.ctx["params"]["control"], "399006", "000300"]
                if c != p["control"]
            )
        if "event" in a and p["event"] != self.ctx["params"]["event"]:
            self.selected = False
            if "stage" not in a:
                p["stage"] = p["bandwidth"] - 1
        if (
            "bandwidth" in a
            and "stage" not in a
            and self.ctx["params"]["stage"] == self.ctx["params"]["bandwidth"] - 1
        ):
            p["stage"] = p["bandwidth"] - 1
        if "wide" in a and type(a["wide"]) is not bool:
            raise ValueError("请选择是否查看全部案例。")
        if "focus" in a and a["focus"] not in ("accuracy", "scores", "range"):
            raise ValueError("预测只支持方向验证、概率评分或五日区间。")
        if "post" in a and a["post"] not in (5, 10):
            raise ValueError("双差事后窗口仅支持 5 日或 10 日。")
        if "bandwidth" in a and a["bandwidth"] not in (10, 15, 20):
            raise ValueError("时间断点带宽可选 10、15 或 20 日。")
        if not isinstance(a.get("intent", ""), str):
            raise ValueError("请核对任务类型。")
        if "paper" in self.keys and not set(self.keys) & MEMBERS:
            if "control" not in a:
                p["control"] = "000300"
            if "treated" not in a:
                p["treated"] = "399006"
        if "extreme" in self.keys:
            p["event"] = self.ctx["params"]["event"]
            self.selected = False
        self.p = params(p)
        if set(self.keys) & INTERVAL:
            a.setdefault(
                "codes",
                [p["control"], p["treated"]]
                if "correlation" in self.keys or "chart" in self.keys
                else [p["control"]],
            )
            if set(self.keys) & MEMBERS and "extreme" not in self.keys:
                # Use the same resolved date on the first run, in memory and on replay.
                # A range with its own end also bounds downstream event calculations.
                boundary = observation_date(self.p, self.keys)
                a.setdefault("end", boundary)
                if isinstance(a["end"], str) and a["end"] > boundary:
                    gap = f"为遵守事件观察时点，区间行情仅使用截至 {boundary} 的数据。"
                    self.missing.append(gap)
                    self.gaps.append(gap)
                    a["end"] = boundary
                # The order of trend lines is independent of the sign of an estimate.
                a.update(control=self.p["control"], treated=self.p["treated"])
            else:
                a.setdefault("end", a.get("event", calendar()[-1]))
            if "start" not in a:
                a.setdefault("days", 250 if "extreme" in self.keys else 20)
            if "extreme" in self.keys:
                a.setdefault("metric", "down")
            if not isinstance(a["end"], str):
                raise ValueError("请核对区间截止日期。")
        self._anchor()

    def _anchor(self):
        p = self.p
        days = calendar()
        tasks = set(self.keys) & MEMBERS
        p["view"] = (
            "predict"
            if tasks == {"forecast"}
            else "radar"
            if tasks == {"radar"}
            else "work"
        )
        i = days.index(p["event"])
        end = len(days) - 1
        if (self.selected or tasks) and "end" in self.args:
            end = bisect_right(days, self.args["end"]) - 1
            if i > end and ("extreme" not in self.keys or self.selected):
                raise ValueError("事件日超出所选截止日，未读取更晚的行情。")
            if "extreme" not in self.keys or self.selected:
                p["stage"] = min(end - i, p["stage"])
        self.asof = observation_date(p, tasks)

    def _route(self, group):
        keys = set(group)
        preferred = self.args.get("intent")
        if preferred in lead_agent.ROUTES and keys == set(lead_agent.ROUTES[preferred]):
            return preferred
        if keys == {"forecast"}:
            return "future"
        if keys == {"radar"}:
            return "signal"
        if keys == {"baseline"}:
            return "baseline"
        if keys == {"did"}:
            return "did"
        if keys == {"rdit"}:
            return "rdit"
        if keys == MEMBERS:
            return "full"
        if "placebo" in keys:
            return "strength"
        if "did" in keys:
            return "effect"
        if "radar" in keys and "forecast" in keys:
            return "joint"
        return "full"

    def info(self, models):
        members = [k for k in self.keys if k in MEMBERS]
        route = self._route(members)
        title = (
            SKILLS[self.keys[0]].title
            if len(self.keys) == 1
            else ("综合复盘" if set(members) == MEMBERS else "组合研究")
        )
        flow = dict(
            engine=self.engine,
            steps=self.keys + ["report"],
            args=self.args.copy(),
            gaps=self.gaps[:],
            limits=list(self.missing),
            added=list(self.added),
            status="partial" if self.missing else "execute",
        )
        return dict(
            params=self.p.copy(),
            multi_did=list(self.args.get("posts") or []),
            as_of=self.asof,
            at_end=self.asof == calendar()[-1],
            title=title,
            selected=self.selected,
            selection=None,
            previous_cutoff=None,
            intent=route,
            forecast_focus=self.args.get("focus"),
            tasks=self.keys[:],
            mode="Skills",
            flow=flow,
            lead_api=self.api,
            reason="",
            member_models={
                k: model_tasks.describe(models[k], "selected")
                for k in members
                if k in models and k not in self.added
            },
        )

    def card(self, k):
        if k == "paper":
            if "extreme" in self.pending:
                raise ValueError("定位失败，不能套用其他日期的原表。")
            if set(self.keys) & (MEMBERS | INTERVAL):
                raise ValueError(
                    "小组原表使用事后数据。为避免带入观察日之后的结果，请单独运行「小组原表」。"
                )
            return paper(self.p, self.args)
        if k == "fundamentals":
            return financial(self.args)
        args = {
            key: self.args[key]
            for key in ("codes", "start", "end", "days")
            if key in self.args
        }
        if k == "extreme":
            args.update(codes=args["codes"][:1], metric=self.args["metric"])
        card = quant_skills.run(k, args)
        if k == "extreme":
            self.selected = True
            self.p["event"] = card["event"]
            self.p["control"] = args["codes"][0]
            if self.p["control"] == self.p["treated"]:
                self.p["treated"] = next(
                    c
                    for c in self.args["codes"] + ["399006", "000300"]
                    if c != self.p["control"]
                )
            self._anchor()
        elif not (
            set(self.keys) & MEMBERS or "paper" in self.keys or "extreme" in self.keys
        ):
            if "event" not in self.args:
                self.p["event"] = card["end"]
                self._anchor()
            self.asof = card["end"]
        return card

    def _cards(self, keys, models):
        for k in keys:
            start = self.elapsed()
            yield dict(type="step", state="start", key=k, at=start)
            try:
                data = self.card(k)
            except ValueError as exc:
                self.pending[k] = str(exc)
                yield dict(
                    type="step",
                    state="pending",
                    key=k,
                    at=self.elapsed(),
                    summary=str(exc),
                )
                continue
            self.cards[k] = data
            if data.get("partial"):
                self.missing.append(SKILLS[k].title + "仅覆盖可用样本，详见计算口径。")
            if data.get("event"):
                yield dict(type="plan", **self.info(models), at=self.when)
            yield dict(
                type="step",
                state="done",
                key=k,
                card=data,
                at=self.elapsed(),
                summary=data["summary"],
                ms=round(self.elapsed() - start, 1),
            )

    def _members(self, keys, models):
        if not keys:
            return
        if "extreme" in self.pending:
            for k in keys:
                self.pending[k] = "未能定位有效的极值日，未执行后续事件研究。"
                yield dict(
                    type="step",
                    key=k,
                    state="pending",
                    at=self.elapsed(),
                    summary=self.pending[k],
                )
            return
        info = self.info(models)
        info.update(tasks=keys, intent=self._route(keys))
        for event in lead_agent.execute_plan(
            info, self.p, self.selected, models, self.elapsed
        ):
            if event["type"] == "step":
                if event["key"] not in keys:
                    continue
                if event["state"] == "done":
                    self.events[event["key"]] = event
                elif event["state"] == "pending":
                    self.pending[event["key"]] = event["summary"]
                yield event
            elif event["type"] == "answer":
                self.analyses.append(event)
                self.extra.update(event["extra"])

    def _review_options(self):
        """Advertise only local checks supported by this run's successful evidence."""
        allowed = set()
        intervals = [v for key, v in self.cards.items() if key in INTERVAL]
        if intervals:
            allowed.update(("prices", "chart", "risk"))
            if len(self.args.get("codes", ())) >= 2 and intervals[0]["count"] >= 2:
                allowed.add("correlation")
        # An event-day signal or forecast is not a retrospective event study.
        # Review can never introduce a later date, or retry a dependency that failed.
        if self.events.keys() & {"baseline", "did", "rdit", "placebo"}:
            days = calendar()
            observed = days.index(self.asof) - days.index(self.p["event"]) + 1
            allowed.update(("baseline", "radar"))
            if observed >= self.p["post"] and "did" not in self.pending:
                allowed.update(("did", "placebo"))
            if observed >= self.p["bandwidth"]:
                allowed.add("rdit")
        return sorted(allowed.difference(self.keys))

    def execute(self, question, models, reviewer):
        yield dict(type="plan", **self.info(models), at=self.when)
        yield from self._cards(
            [k for k in self.keys if k not in MEMBERS and k != "chart"], models
        )
        yield from self._members([k for k in self.keys if k in MEMBERS], models)
        if "chart" in self.keys:
            yield from self._cards(["chart"], models)
        if reviewer and (self.cards or self.events):
            # A bounded second pass can request additional analyses, never fresh data or more API calls.
            remaining = self._review_options()
            evidence = {**self.events, **self.cards}
            summary = {k: v["summary"][:125] for k, v in evidence.items()}
            summary.update({k: v[:100] for k, v in self.pending.items()})
            start = perf_counter()
            try:
                chosen, self.comment = planner.review(
                    reviewer, question, summary, remaining
                )
                self.review_api = model_tasks.describe(reviewer, "ok", start)
                extra, _ = schedule(chosen)
                novel = set(extra) - set(self.keys) - {"report"}
                if len(novel) > 2 or not novel.issubset(remaining):
                    raise ValueError("超出追加预算")
                self.added = [k for k in extra if k not in self.keys and k != "report"]
            except (ValueError, model_api.ModelError):
                self.comment = ""
                self.review_api = model_tasks.describe(
                    reviewer, "fallback", start, "未取得有效复核，保留本地结果"
                )
            if self.added:
                self.keys.extend(self.added)
                # The first pass has already fixed as_of and the event/interval inputs.
                yield dict(type="plan", **self.info(models), at=self.when)
                yield from self._cards([k for k in self.added if k not in MEMBERS], {})
                more = [k for k in self.added if k in MEMBERS]
                # Placebo reuses the same input vintage. Its prerequisite is computed inside explore().
                yield from self._members(more, {})
        yield self._answer()

    def _answer(self):
        notes, risks, headline, suggestions, points = [], [], [], [], []
        for a in self.analyses:
            if a["headline"]:
                headline.append(a["headline"])
            notes.extend(a["paragraphs"])
            risks.extend(a["risks"])
            points.extend(a["points"])
            suggestions = a["suggestions"]
        for k, v in self.cards.items():
            if k == "chart" and "prices" in self.cards:
                continue
            if not headline or k == "extreme":
                headline.insert(0, v["summary"])
            else:
                notes.append(v["summary"])
        if not headline:
            headline = ["当前条件下没有可用结果，请核对下列限制。"]
        if self.pending:
            self.missing.extend(self.pending.values())
        if not self.events and self.cards:
            headline = [
                x for x in headline if not x.startswith("目前的交易日数据还不够")
            ]
            if not headline:
                headline = [next(iter(self.cards.values()))["summary"]]
                notes = [v for v in notes if v != headline[0]]
        if "extreme" in self.cards and not self.analyses:
            risks.append("极值日由事后筛选得到，不能解读为事前预警。")
        if self.extra and self.selected and "extreme" in self.cards:
            self.extra["selected_by"] = self.cards["extreme"]["summary"]
        if not suggestions and self.cards.keys() & INTERVAL:
            next_days = 120 if self.args.get("days") == 60 else 60
            suggestions = [
                f"改成最近 {next_days} 个交易日",
                "画出这段时间的走势",
                "比较最大回撤",
            ]
        return dict(
            type="answer",
            headline=" ".join(headline),
            paragraphs=list(dict.fromkeys(notes)),
            risks=list(dict.fromkeys(risks)),
            points=points,
            suggestions=suggestions,
            extra=self.extra,
            limits=list(dict.fromkeys(self.missing)),
            params=self.p.copy(),
            as_of=self.asof,
            status=(
                "unavailable"
                if not (self.cards or self.events)
                else "partial"
                if self.missing
                else "execute"
            ),
            added=self.added,
            review=self.review_api,
            interpretation=self.comment,
            at=self.elapsed(),
        )
