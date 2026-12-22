"""Deterministic date-range statistics for the local index cache.

Two narrow questions are answered here instead of being handed to a model:
an absolute daily-return leaderboard inside a date range, and a rolling
correlation between two indexes inside a date range.
"""

from __future__ import annotations

import re
from datetime import date

from . import finance_tools, market_data, reporting, taskplan


_TOP = re.compile(
    r"(?:单日|区间内)?(?:绝对)?涨跌幅(?:绝对)?(?:最大|最高)(?:的)?(\d+)(?:天|日|个交易日)"
)
_TOP_ALT = re.compile(
    r"(?:单日|区间内)?(?:绝对)?涨跌幅(?:绝对)?前(\d+)(?:名|天|日|个交易日)"
)
_ROLL = re.compile(
    r"(?:(\d+)\s*日?滚动(?:相关性|相关)?|滚动\s*(\d+)\s*日(?:相关性|相关)?)"
)
_SHORT_DATE = re.compile(r"(?<!\d)(\d{1,2})月(\d{1,2})[日号]")


def _top(q):
    text = taskplan.di.normalized(q)
    match = _TOP.search(text) or _TOP_ALT.search(text)
    return (match, text) if match else (None, text)


def _roll(q):
    text = taskplan.di.normalized(q)
    match = _ROLL.search(text)
    if not match or "相关" not in text:
        return None, text
    value = match.group(1) or match.group(2)
    return int(value), text


def _range(q):
    """Read two dates, accepting a missing year on the second date.

    The shared date parser intentionally handles only complete dates.  A
    visible question like 2024年9月2日至10月31日 otherwise loses its end date.
    """
    text = taskplan.di.normalized(q)
    full = list(taskplan.di.DAY.finditer(text))
    items = []
    for match in full:
        value = date.fromisoformat(match.group(4)) if match.group(4) else date(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        )
        items.append((match.start(), match.end(), value.isoformat()))

    spans = [(start, end) for start, end, _ in items]
    for match in _SHORT_DATE.finditer(text):
        if any(start < match.end() and match.start() < end for start, end in spans):
            continue
        year = None
        for start, _, value in items:
            if start < match.start():
                year = int(value[:4])
        if year is None:
            continue
        try:
            value = date(year, int(match.group(1)), int(match.group(2)))
        except ValueError:
            raise ValueError("请核对起止日期。") from None
        items.append((match.start(), match.end(), value.isoformat()))

    dates = sorted({value for _, _, value in items})
    if len(dates) != 2 or dates[0] >= dates[1]:
        raise ValueError("请给出完整的起止日期，例如“2024年9月2日至10月31日”。")
    return dates[0], dates[1]


def _matches(q, family):
    if not isinstance(q, str):
        return False
    text = taskplan.di.normalized(q)
    if "个股" in text or "股票" in text:
        return False
    if family == "top":
        top, _ = _top(q)
        if not top:
            return False
        if "滚动" in text or "相关" in text:
            return False
        try:
            if len(taskplan._symbols(text, {}, False)) != 1:
                return False
            _range(q)
        except (ValueError, KeyError):
            return False
        return True
    roll, _ = _roll(q)
    if not roll or "滚动" not in text:
        return False
    try:
        if len(taskplan._symbols(text, {}, False)) != 2:
            return False
        _range(q)
    except (ValueError, KeyError):
        return False
    return True


def matches(q):
    return _matches(q, "top") or _matches(q, "roll")


def _validate_body(body, q):
    if not isinstance(q, str) or not 1 <= len(q.strip()) <= 1200:
        raise ValueError("请输入 1 至 1200 字的问题。")
    if (
        taskplan.di.SENSITIVE.search(q)
        or re.search(r"sk-[a-z0-9_-]{7,}", q, re.I)
        or not isinstance(body.get("key", ""), str)
        or (body.get("key") and body["key"] in q)
    ):
        raise ValueError("请移除敏感内容后再提问。")
    if body.get("csv"):
        raise ValueError("此统计只使用本地指数日线，请先移除附件。")
    if body.get("manual") or body.get("mode") == "explain":
        raise ValueError("请使用“金融 Skill”的自动规划或离线规则运行此统计。")


def _make_plan_params(codes, start, end, *, total=None, top=None, window=None):
    # Kept as a local import: studio_api imports agent_api, which imports this module.
    from studio_api import DEFAULT, params

    other = next((code for code in ("000300", "399006") if code != codes[0]), "000300")
    treated = codes[1] if len(codes) > 1 else other
    p = params(
        {
            **DEFAULT,
            "event": end,
            "control": codes[0],
            "treated": treated,
            "outcome": "return",
            "view": "work",
        }
    )
    p.update(codes=list(codes), start=start, end=end)
    if total is not None:
        p["days"] = int(total)
    if top is not None:
        p["limit"] = int(top)
        p["metric"] = "abs"
    if window is not None:
        p["window"] = int(window)
    return p


def _flow(task, codes, start, end, gaps, **extra):
    args = {"codes": list(codes), "start": start, "end": end, **extra}
    return {
        "engine": "本地计算",
        "steps": [task, "report"],
        "args": args,
        "gaps": list(gaps),
        "limits": list(gaps),
        "added": [],
        "status": "execute",
    }


def _plan_event(title, task, p, flow, end, at=0):
    return {
        "type": "plan",
        "title": title,
        "tasks": [task],
        "params": p,
        "as_of": end,
        "at": at,
        "flow": flow,
        "intent": "full",
        "mode": "Skills",
        "selected": False,
        "selection": None,
        "lead_api": None,
        "reason": "",
        "member_models": {},
    }


def _step_event(task, card, summary, at=0):
    return {
        "type": "step",
        "key": task,
        "state": "done",
        "summary": summary,
        "card": card,
        "at": at,
    }


def _execute(body, emit=None):
    q = body.get("question")
    r = {
        "status": "clarify",
        "question": "",
        "headline": "",
        "engine": "rules",
        "cards": [],
        "memory": {},
        "paragraphs": [],
        "suggestions": [],
        "plan": [],
        "pending": [],
        "meta": {},
        "design": {},
        "risks": [],
    }
    workflow = reporting.Workflow(r, body, emit)
    context = None
    source_note = []
    if body.get("online") is True or body.get("provider") not in (None, "auto", "local"):
        source_note.append("此统计使用本地指数日线，不调用联网取数。")
    try:
        _validate_body(body, q)
        r["question"] = q
        top, text = _top(q)
        roll, _ = _roll(q)
        choose_roll = _matches(q, "roll")
        if not top and not choose_roll:
            top = None
            if not roll:
                raise ValueError("当前只支持区间涨跌幅排名或区间滚动相关。")
        codes = taskplan._symbols(text, {}, False)
        start, end = _range(q)
        if choose_roll:
            if not roll:
                raise ValueError("请明确滚动窗口的交易日数，例如“20日滚动相关性”。")
            if not 2 <= roll <= 250:
                raise ValueError("滚动窗口需在 2 至 250 个交易日之间。")
            if len(codes) != 2:
                raise ValueError("滚动相关需要恰好两个指数，例如沪深300和创业板指。")
            if not all(code in market_data.LOCAL for code in codes):
                raise ValueError("请选择两个内置指数。")
            family = "roll"
        else:
            if not top:
                raise ValueError("请明确排名的次数，例如“绝对涨跌幅最大的三天”。")
            limit = int(top.group(1))
            if not 1 <= limit <= 20:
                raise ValueError("排名数量需在 1 至 20 之间。")
            if len(codes) != 1:
                raise ValueError("涨跌幅排名只支持一个指数。")
            if codes[0] not in market_data.LOCAL:
                raise ValueError("请选择一个内置指数。")
            family = "top"

        args = dict(codes=codes, start=start, end=end, provider="local")
        row = workflow.begin("market", "读取本地行情", "按指定日期区间取共同交易日及前收盘。", args)
        snapshot = market_data.get_market(**args, online=False)
        r["status"] = "unavailable"
        meta = r["meta"] = snapshot["meta"]
        gaps = list(meta["gaps"])
        workflow.finish(row, f"{meta['start']} 至 {meta['end']} 共 {meta['count']} 个交易日。")
        r["plan"].append(
            {
                "title": "读取本地行情",
                "detail": f"{meta['start']} 至 {meta['end']} 共 {meta['count']} 个交易日。",
                "state": "done",
            }
        )
        daily = finance_tools._daily(snapshot)
        if daily.empty:
            raise ValueError("所选区间没有可计算的日收益。")
        if meta["partial"]:
            gaps.extend(meta["gaps"])

        if family == "top":
            code, label = codes[0], snapshot["names"][codes[0]]
            if code not in daily:
                raise ValueError("该区间没有可计算的日收益。")
            values = daily[code]
            ranked = sorted(values.items(), key=lambda item: (-abs(item[1]), item[0]))
            selected = ranked[:limit]
            count = len(selected)
            if count < limit:
                gaps.append(f"要求前 {limit} 天，区间内有效日收益只有 {len(values)} 条。")
            task = "extreme"
            detail = f"有效日收益 {len(values)} 条，按绝对涨跌幅排序后列出 {count} 天。"
            headline = (
                f"{label}，{meta['start']} 至 {meta['end']} 共 {meta['count']} 个交易日。"
                f"按单日涨跌幅绝对值从大到小，前 {count} 天为："
                + "、".join(f"{day}（{value:+.4%}）" for day, value in selected)
                + "。"
            )
            r.update(
                status="partial" if gaps else "complete",
                headline=headline,
                design={"method": "区间单日涨跌幅排名", "reason": "按日收益绝对值降序，保留原符号。", "claim": "描述性筛查"},
                incomplete=gaps,
                risks=list(meta["warnings"]) + source_note + ["仅按价格表现排序，不能说明异动原因。"],
                paragraphs=[
                    "日涨跌幅为当日收盘价除以前一交易日收盘价减一；只使用所选区间内的日收益。",
                    "同幅度时日期较早者优先；保留原符号，排序依据是绝对值。",
                ],
            )
            card = {
                "key": task,
                "title": f"{label} · 单日绝对涨跌幅前 {count}",
                "summary": detail,
                "note": "区间内日收益按绝对幅度排序，保留原符号；不设涨跌幅门槛。",
                "columns": ["日期", "标的", "日涨跌幅", "名次"],
                "rows": [[day, label, f"{value:+.4%}", i] for i, (day, value) in enumerate(selected, 1)],
                "metrics": {
                    "count": len(values),
                    "limit": limit,
                    "selected": [{"date": day, "value": value} for day, value in selected],
                },
                "snapshot_id": meta["snapshot_id"],
                "source": meta["source"],
                "count": count,
                "start": meta["start"],
                "end": meta["end"],
                "claim": "descriptive",
                "partial": bool(gaps),
            }
            r["cards"].append(card)
            p = _make_plan_params(
                codes, meta["start"], meta["end"], total=len(values), top=limit
            )
            flow = _flow(task, codes, meta["start"], meta["end"], gaps, limit=limit, metric="abs")
            plan = _plan_event("区间绝对涨跌幅排名", task, p, flow, meta["end"])
            step = _step_event(task, card, detail)
            context = {"plan": plan, "step": step, "end": meta["end"], "params": p}

        else:
            window = roll
            if len(daily) < window:
                raise ValueError(f"有效日收益只有 {len(daily)} 对，少于 {window} 日滚动窗口。")
            corr = daily[codes[0]].rolling(window).corr(daily[codes[1]]).dropna()
            if corr.empty:
                raise ValueError("滚动窗口内没有可计算的相关系数。")
            min_day = corr.idxmin()
            max_day = corr.idxmax()
            min_value = float(corr.loc[min_day])
            max_value = float(corr.loc[max_day])
            a, b = snapshot["names"][codes[0]], snapshot["names"][codes[1]]
            task = "correlation"
            detail = f"共 {len(daily)} 对日收益，{window} 日滚动窗口 {len(corr)} 个。"
            headline = (
                f"{a}与{b}，{meta['start']} 至 {meta['end']} 共 {len(daily)} 对共同日收益；"
                f"{window} 日滚动相关系数共 {len(corr)} 个窗口。"
                f"最高 {max_value:+.4f}（{max_day}），最低 {min_value:+.4f}（{min_day}）。"
            )
            if len(corr) < 2:
                gaps.append(f"{window} 日滚动相关系数只有 {len(corr)} 个窗口，不足以比较最高和最低。")
            r.update(
                status="partial" if gaps else "complete",
                headline=headline,
                design={"method": "区间滚动相关", "reason": "按相同区间日收益逐窗计算 Pearson 相关系数。", "claim": "描述性"},
                incomplete=gaps,
                risks=list(meta["warnings"]) + source_note + ["相关性不能证明因果；滚动窗口彼此重叠。"],
                paragraphs=[
                    "相关系数为区间内两个指数日收益的 Pearson 系数；每个窗口包含 20 个共同交易日。",
                    "窗口逐日向前滚动，只用所选区间内的日收益，不引用区间外样本。",
                ],
            )
            card = {
                "key": task,
                "title": f"{a}与{b} · {window}日滚动相关系数",
                "summary": detail,
                "note": "逐窗 Pearson 相关系数；窗口按共同交易日滚动，只使用所选区间内的日收益。",
                "columns": ["窗口结束日", "滚动相关系数", "窗口样本"],
                "rows": [[day, f"{value:+.4f}", window] for day, value in corr.items()],
                "metrics": {
                    "pairs": len(daily),
                    "windows": len(corr),
                    "window": window,
                    "min": {"date": str(min_day), "value": min_value},
                    "max": {"date": str(max_day), "value": max_value},
                },
                "snapshot_id": meta["snapshot_id"],
                "source": meta["source"],
                "count": len(corr),
                "start": meta["start"],
                "end": meta["end"],
                "claim": "descriptive",
                "partial": bool(gaps),
            }
            r["cards"].append(card)
            p = _make_plan_params(
                codes, meta["start"], meta["end"], total=len(daily), window=window
            )
            flow = _flow(task, codes, meta["start"], meta["end"], gaps, window=window)
            plan = _plan_event("区间滚动相关系数", task, p, flow, meta["end"])
            step = _step_event(task, card, detail)
            context = {"plan": plan, "step": step, "end": meta["end"], "params": p}

        r["memory"] = {
            "kind": "market",
            "codes": list(codes),
            "start": meta["start"],
            "end": meta["end"],
        }
        r["suggestions"] = []
    except ValueError as exc:
        workflow.fail_open(str(exc))
        r["headline"] = str(exc)
    result = reporting.finalize(r, ["extreme"] if _matches(q, "top") else ["correlation"], [])
    result["answer_mode"] = "deep" if body.get("mode") == "deep" else "research"
    return result, context


def respond(body, emit=None, cancel=None):
    report, _ = _execute(body, emit=emit)
    return report


def events(body):
    report, context = _execute(body)
    if not context:
        yield {
            "type": "message",
            "topic": "clarify",
            "title": "需要补充条件",
            "answer": report.get("headline") or "请补充日期或标的。",
            "suggestions": [],
        }
        return
    params = context["params"]
    yield {"type": "plan", **context["plan"]}
    yield {"type": "step", **context["step"]}
    yield {
        "type": "answer",
        **report,
        "params": params,
        "as_of": context["end"],
        "limits": report.get("incomplete", []),
        "at": 0,
    }
